import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { Empty, Panel } from "../components/Panel";
import { LatencyChart } from "../components/LatencyChart";
import { Stat, StatusDot } from "../components/Badges";
import { fmtMs } from "../lib/format";
import { useAuth } from "../stores/auth";
import { useSystem } from "../stores/system";

export function Observatory() {
  const { services, metrics, queues, auditVerify, verifyAudit } = useSystem();
  const can = useAuth((s) => s.can);
  const [ag, setAg] = useState<Record<string, unknown> | null>(null);
  const [mods, setMods] = useState<{ basis: string; items: { model: string; metric: string; value: number; dataset: string }[] } | null>(null);
  useEffect(() => {
    if (!can("system:read")) return;
    api<Record<string, unknown>>("/observatory/agents").then(setAg).catch(() => setAg(null));
    api<{ basis: string; items: { model: string; metric: string; value: number; dataset: string }[] }>("/observatory/models").then(setMods).catch(() => setMods(null));
  }, [can]);
  if (!can("system:read")) return <Panel title="System Observatory"><Empty>Requires the system:read permission (admin role).</Empty></Panel>;

  const qrows: [string, number, boolean][] = queues ? [
    ["Ingestion jobs queued", queues.ingestion_jobs_queued, false], ["Ingestion jobs running", queues.ingestion_jobs_running, false],
    ["Ingestion jobs failed", queues.ingestion_jobs_failed, true], ["Agent tasks awaiting approval", queues.agent_tasks_awaiting_approval, false],
    ["Agent tasks failed", queues.agent_tasks_failed, true], ["Projection outbox backlog", queues.outbox_unprocessed, false]] : [];

  return (
    <div className="grid gap-4 grid-cols-12 auto-rows-min">
      <header className="col-span-12"><h1 className="text-[18px]">System Observatory</h1>
        <p className="text-fg-faint text-[12px]">Backend services, latency, queues and integrity. Agent and model panels show only what has actually been measured.</p></header>

      <Panel title="Backend services" className="col-span-5">
        {!services ? <Empty>Loading…</Empty> : <table className="w-full text-[12px]"><tbody>{services.map((s) => (
          <tr key={s.name} className="border-b border-line/60 last:border-0 align-top">
            <td className="py-1.5 w-5"><StatusDot status={s.status} pulse /></td>
            <td className="py-1.5 capitalize">{s.name}{s.required && <span className="ml-1.5 text-[9px] text-fg-faint border border-line px-1">required</span>}</td>
            <td className="py-1.5 font-mono text-fg-dim text-right">{s.status}</td>
            <td className="py-1.5 font-mono text-fg-faint text-right w-16">{fmtMs(s.latency_ms)}</td>
            <td className="py-1.5 pl-3 text-fg-faint text-[11px] max-w-[220px]">{s.detail}</td>
          </tr>))}</tbody></table>}
      </Panel>

      <Panel title="Request latency by route" className="col-span-7">
        {!metrics ? <Empty>Loading…</Empty> : <LatencyChart data={metrics.histograms} />}
      </Panel>

      <Panel title="Queue depth & failed jobs" className="col-span-5">
        {!queues ? <Empty>Loading…</Empty> : <div className="grid grid-cols-2 gap-y-3 gap-x-4">{qrows.map(([l, v, bad]) => <Stat key={l} label={l} value={v} tone={bad && v > 0 ? "text-anomaly" : ""} />)}</div>}
      </Panel>

      <Panel title="Counters" className="col-span-4">
        {!metrics ? <Empty>Loading…</Empty> : Object.keys(metrics.counters).length === 0 ? <Empty>No counters yet.</Empty> :
          <ul className="font-mono text-[11.5px]">{Object.entries(metrics.counters).sort().map(([k, v]) => <li key={k} className="kv"><span className="text-fg-dim">{k}</span><span>{v}</span></li>)}</ul>}
      </Panel>

      <Panel title="Audit chain integrity" className="col-span-3">
        <p className="text-fg-dim mb-2">Recomputes every hash in the append-only audit log.</p>
        <button className="btn btn-primary" onClick={() => void verifyAudit()}>Verify chain</button>
        {auditVerify && (
          <p role="status" className={`mt-3 font-mono text-[12px] ${auditVerify.ok ? "text-verified" : "text-anomaly"}`}>
            {auditVerify.ok ? `OK — ${auditVerify.entries_checked} entries verified` : `BROKEN at entry ${auditVerify.first_bad_id}: ${auditVerify.reason}`}
          </p>)}
      </Panel>

      <Panel title="Agent behaviour" className="col-span-5">
        {!ag ? <Empty>Loading…</Empty> : <div className="grid grid-cols-2 gap-y-3 gap-x-4">{([["Tool calls", ag.tool_calls], ["Retries", ag.retries], ["Tool denials", ag.tool_denials], ["Claims accepted", ag.claims_accepted], ["Claims rejected by gate", ag.claims_rejected_by_gate], ["Approvals / rejections", `${ag.approvals} / ${ag.rejections}`]] as [string, string | number][]).map(([l, v]) => <Stat key={l} label={l} value={v} />)}</div>}
      </Panel>

      <Panel title="Model evaluations (synthetic ground truth)" className="col-span-7">
        {!mods ? <Empty>Loading…</Empty> : mods.items.length === 0 ? <Empty>No evaluations stored yet. They appear after anomaly detection runs on a synthetic dataset.</Empty> : (<>
          <table className="w-full text-[11.5px]"><tbody>{mods.items.map((m) => <tr key={`${m.model}${m.metric}${m.dataset}`} className="border-b border-line/60"><td className="py-1">{m.model}</td><td>{m.metric}</td><td className="font-mono text-right">{m.value.toFixed(3)}</td></tr>)}</tbody></table>
          <p className="text-fg-faint text-[11px] mt-2">{mods.basis}.</p></>)}
      </Panel>
    </div>
  );
}
