import type { Epistemic, Origin, ServiceStatus } from "../lib/types";

const EPI: Record<Epistemic, { cls: string; hint: string }> = {
  VERIFIED: { cls: "text-verified border-verified/40 bg-verified/10", hint: "Supported by evidence from a sufficiently reliable source or analyst sign-off" },
  INFERRED: { cls: "text-blue-atlas border-blue-atlas/40 bg-blue-atlas/10", hint: "Derived by a documented method from other facts" },
  HYPOTHESIS: { cls: "text-uncertain border-uncertain/40 bg-uncertain/10", hint: "A proposed explanation; not established" },
  UNKNOWN: { cls: "text-fg-dim border-line-strong bg-ink-600", hint: "No determination has been made" },
};

const base = "inline-flex items-center h-[18px] px-1.5 text-[10px] tracking-wider border rounded-sm font-medium";

export function EpistemicBadge({ status }: { status: Epistemic }) {
  return <span className={`${base} ${EPI[status].cls}`} title={EPI[status].hint}>{status}</span>;
}

export function OriginBadge({ origin }: { origin: Origin }) {
  if (origin === "SOURCE") return null;
  const cls = origin === "SIMULATED" ? "text-simulated border-simulated/40 bg-simulated/10" : "text-fg-dim border-line-strong bg-ink-600";
  const hint = origin === "SIMULATED" ? "Produced by a simulation — not a real-world prediction" : "Synthetic data generated for demonstration";
  return <span className={`${base} ${cls}`} title={hint}>{origin}</span>;
}

const DOT: Record<ServiceStatus, string> = { UP: "bg-verified", DOWN: "bg-anomaly", NOT_CONFIGURED: "bg-fg-faint" };

export function StatusDot({ status, pulse = false }: { status: ServiceStatus | "UNKNOWN"; pulse?: boolean }) {
  const c = status === "UNKNOWN" ? "bg-uncertain" : DOT[status];
  return <span role="img" aria-label={status} className={`inline-block h-2 w-2 rounded-full ${c} ${pulse && status === "UP" ? "animate-pulseDot" : ""}`} />;
}

export function Stat({ label, value, tone = "" }: { label: string; value: string | number; tone?: string }) {
  return (
    <div className="flex flex-col">
      <span className="text-[10px] uppercase tracking-[0.14em] text-fg-faint">{label}</span>
      <span className={`font-mono text-[20px] leading-tight ${tone}`}>{value}</span>
    </div>
  );
}
