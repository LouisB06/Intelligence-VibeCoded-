import { Empty, Panel } from "../components/Panel";
import { Stat, StatusDot } from "../components/Badges";
import { fmtMs, fmtTime, relTime } from "../lib/format";
import { useAuth } from "../stores/auth";
import { useSystem } from "../stores/system";

const PENDING: { label: string; phase: number }[] = [
  { label: "Global event feed", phase: 2 },
  { label: "Intelligence alerts", phase: 4 },
  { label: "Active investigations", phase: 5 },
  { label: "Recent discoveries", phase: 4 },
];

export function CommandCentre() {
  const { services, queues, metrics, audit, ontology, lastUpdated } = useSystem();
  const can = useAuth((s) => s.can);
  const c = metrics?.counters ?? {};
  const total = (c["http.status.2xx"] ?? 0) + (c["http.status.3xx"] ?? 0) + (c["http.status.4xx"] ?? 0) + (c["http.status.5xx"] ?? 0);

  return (
    <div className="grid gap-4 grid-cols-12 auto-rows-min">
      <header className="col-span-12 flex items-end justify-between">
        <div><h1 className="text-[18px] tracking-wide">Command Centre</h1>
          <p className="text-fg-faint text-[12px]">Live operational picture. Every figure on this page is read from the ATLAS API.</p></div>
        <span className="text-[11px] text-fg-faint font-mono">{lastUpdated ? `refreshed ${new Date(lastUpdated).toISOString().slice(11, 19)}Z · 5s` : "awaiting first response"}</span>
      </header>

      <Panel title="System health" className="col-span-4">
        {!can("system:read") ? <Empty>Requires the system:read permission.</Empty> : !services ? <Empty>Loading…</Empty> :
          <ul>{services.map((s) => (
            <li key={s.name} className="kv items-center">
              <span className="flex items-center gap-2"><StatusDot status={s.status} pulse /><span className="capitalize">{s.name}</span>{s.required && <span className="text-[9px] text-fg-faint border border-line px-1">required</span>}</span>
              <span className="font-mono text-fg-dim text-[11.5px]" title={s.detail}>{s.status === "UP" ? fmtMs(s.latency_ms) : s.status === "NOT_CONFIGURED" ? "not configured" : "DOWN"}</span>
            </li>))}</ul>}
      </Panel>

      <Panel title="Network activity (API)" className="col-span-4">
        {!can("system:read") ? <Empty>Requires the system:read permission.</Empty> : !metrics ? <Empty>Loading…</Empty> : (
          <div className="grid grid-cols-2 gap-y-3">
            <Stat label="Requests served" value={total} />
            <Stat label="Server errors" value={c["http.status.5xx"] ?? 0} tone={(c["http.status.5xx"] ?? 0) > 0 ? "text-anomaly" : ""} />
            <Stat label="Client errors" value={c["http.status.4xx"] ?? 0} tone={(c["http.status.4xx"] ?? 0) > 0 ? "text-uncertain" : ""} />
            <Stat label="Rate-limited" value={c["http.rate_limited"] ?? 0} />
          </div>)}
        <p className="text-[10.5px] text-fg-faint mt-3">Counters since API process start.</p>
      </Panel>

      <Panel title="Data ingestion & queues" className="col-span-4">
        {!can("system:read") ? <Empty>Requires the system:read permission.</Empty> : !queues ? <Empty>Loading…</Empty> : (
          <>
            <div className="grid grid-cols-3 gap-y-3">
              <Stat label="Queued" value={queues.ingestion_jobs_queued} />
              <Stat label="Running" value={queues.ingestion_jobs_running} />
              <Stat label="Failed" value={queues.ingestion_jobs_failed} tone={queues.ingestion_jobs_failed ? "text-anomaly" : ""} />
            </div>
            <p className="text-[10.5px] text-fg-faint mt-3">Ingestion pipeline arrives in Phase 2; counts are live table reads.</p>
          </>)}
      </Panel>

      <Panel title="Recent platform activity (audit log)" className="col-span-8" bodyClass="p-0 max-h-[340px] overflow-auto">
        {!can("audit:read") ? <div className="p-3"><Empty>Requires the audit:read permission.</Empty></div> : !audit ? <div className="p-3"><Empty>Loading…</Empty></div> :
          audit.length === 0 ? <div className="p-3"><Empty>No audit entries yet.</Empty></div> :
          <table className="w-full text-[12px]"><tbody>{audit.map((a) => (
            <tr key={a.id} className="border-b border-line/60 hover:bg-ink-700/50">
              <td className="pl-3 py-1.5 font-mono text-fg-faint whitespace-nowrap" title={fmtTime(a.ts)}>{relTime(a.ts)}</td>
              <td className="px-3 font-mono text-cyan-atlas/90">{a.action}</td>
              <td className="text-fg-dim">{a.actor ?? "system"}</td>
              <td className="pr-3 text-right font-mono text-fg-faint text-[10.5px]" title={a.hash}>{a.hash.slice(0, 10)}</td>
            </tr>))}</tbody></table>}
      </Panel>

      <Panel title="Ontology" className="col-span-4">
        {!ontology ? <Empty>{can("ontology:read") ? "Loading…" : "Requires ontology:read."}</Empty> : (
          <>
            <div className="kv"><span className="text-fg-dim">Active version</span><span className="font-mono">{ontology.version}</span></div>
            <div className="kv"><span className="text-fg-dim">Entity types</span><span className="font-mono">{ontology.definition.entity_types.length}</span></div>
            <div className="kv"><span className="text-fg-dim">Relationship types</span><span className="font-mono">{ontology.definition.relationship_types.length}</span></div>
            <div className="kv"><span className="text-fg-dim">Content hash</span><span className="font-mono text-[11px]">{ontology.content_hash.slice(0, 12)}</span></div>
          </>)}
      </Panel>

      <Panel title="Intelligence feeds" className="col-span-12">
        <div className="grid grid-cols-4 gap-3">
          {PENDING.map((p) => (
            <div key={p.label} className="border border-dashed border-line-strong rounded-sm p-3">
              <div className="text-fg-dim">{p.label}</div>
              <div className="text-[11px] text-uncertain mt-1">Not implemented — Phase {p.phase}</div>
              <div className="text-[11px] text-fg-faint mt-1">Empty by design: no placeholder data is shown.</div>
            </div>))}
        </div>
      </Panel>
    </div>
  );
}
