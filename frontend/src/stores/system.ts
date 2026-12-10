import { create } from "zustand";
import { api, ApiError } from "../lib/api";
import type { AuditItem, AuditVerify, Metrics, OntologyDoc, Queues, ServiceProbe } from "../lib/types";
import { useAuth } from "./auth";

interface SystemState {
  services: ServiceProbe[] | null;
  metrics: Metrics | null;
  queues: Queues | null;
  audit: AuditItem[] | null;
  auditVerify: AuditVerify | null;
  ontology: OntologyDoc | null;
  apiReachable: boolean | null;
  lastUpdated: number | null;
  error: string | null;
  refresh: () => Promise<void>;
  verifyAudit: () => Promise<void>;
}

/** Everything here is read from the live API; nothing is synthesised client-side. */
export const useSystem = create<SystemState>((set) => ({
  services: null, metrics: null, queues: null, audit: null, auditVerify: null, ontology: null,
  apiReachable: null, lastUpdated: null, error: null,
  refresh: async () => {
    const can = useAuth.getState().can;
    const safe = async <T,>(allowed: boolean, path: string): Promise<T | null> => {
      if (!allowed) return null;
      try { return await api<T>(path); } catch (e) { if (e instanceof ApiError && e.status === 0) throw e; return null; }
    };
    try {
      const [services, metrics, queues, audit, ontology] = await Promise.all([
        safe<ServiceProbe[]>(can("system:read"), "/observatory/services"),
        safe<Metrics>(can("system:read"), "/observatory/metrics"),
        safe<Queues>(can("system:read"), "/observatory/queues"),
        safe<{ items: AuditItem[] }>(can("audit:read"), "/audit?limit=25"),
        safe<OntologyDoc>(can("ontology:read"), "/ontology"),
      ]);
      set({ services, metrics, queues, audit: audit?.items ?? null, ontology, apiReachable: true, lastUpdated: Date.now(), error: null });
    } catch (e) {
      set({ apiReachable: false, error: e instanceof Error ? e.message : String(e) });
    }
  },
  verifyAudit: async () => {
    try { set({ auditVerify: await api<AuditVerify>("/audit/verify") }); } catch { /* surfaced via error state on next refresh */ }
  },
}));
