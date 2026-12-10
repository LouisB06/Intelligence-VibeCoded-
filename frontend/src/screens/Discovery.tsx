import { useCallback, useEffect, useState } from "react";
import { OriginBadge } from "../components/Badges";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { Anomaly, Dataset, DetectorEval } from "../lib/types";
import { useAuth } from "../stores/auth";

const sevCls: Record<string, string> = { CRITICAL: "text-red-400", HIGH: "text-orange-400", MEDIUM: "text-yellow-300", LOW: "text-fg-faint" };
const sel = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px]";
const btn = "h-7 px-2 border border-line-strong rounded-sm text-[12px] hover:bg-ink-700 disabled:opacity-40";

export function Discovery() {
  const can = useAuth((s) => s.can);
  const [items, setItems] = useState<Anomaly[]>([]);
  const [total, setTotal] = useState(0);
  const [methods, setMethods] = useState<string[]>([]);
  const [method, setMethod] = useState("");
  const [status, setStatus] = useState("NEW");
  const [minSev, setMinSev] = useState("LOW");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [ds, setDs] = useState("");
  const [ev, setEv] = useState<DetectorEval[]>([]);
  const [evBasis, setEvBasis] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const fail = (e: unknown) => setErr(e instanceof ApiError ? e.message : "request failed");

  const load = useCallback(() => {
    const p = new URLSearchParams({ min_severity: minSev, limit: "100" });
    if (method) p.set("method", method);
    if (status) p.set("status", status);
    api<{ items: Anomaly[]; total: number; methods: string[] }>(`/anomalies?${p}`).then((r) => { setItems(r.items); setTotal(r.total); setMethods(r.methods); setErr(null); }).catch(fail);
    api<{ basis: string; items: DetectorEval[] }>("/discovery/evaluation").then((r) => { setEv(r.items); setEvBasis(r.basis); }).catch(fail);
  }, [method, status, minSev]);

  useEffect(load, [load]);
  useEffect(() => { api<{ items: Dataset[] }>("/datasets").then((r) => { setDatasets(r.items); setDs((d) => d || r.items[0]?.id || ""); }).catch(fail); }, []);

  const run = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await api<{ created: number; seconds: number }>("/discovery/run", { method: "POST", body: JSON.stringify({ dataset_id: ds }) });
      setMsg(`Detection finished in ${r.seconds}s: ${r.created} new anomalies.`); load();
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const act = async (id: string, action: "INVESTIGATE" | "DISMISS" | "ESCALATE") => {
    try { await api(`/anomalies/${id}/action`, { method: "POST", body: JSON.stringify({ action }) }); load(); } catch (e) { fail(e); }
  };

  return (
    <div className="flex flex-col gap-3 h-full min-h-0">
      <h1 className="text-[18px]">Discovery Centre</h1>
      <p className="text-[12px] text-fg-dim max-w-3xl">
        Statistical and structural outliers in the graph. <b>Unusual is not wrongdoing</b>: every item is a lead for a human to check, not a conclusion.
        Severity is a documented rule of the score; there is no confidence value because none can be calibrated without labelled real data.
      </p>
      {err && <p role="alert" className="text-red-400 text-[12px]">{err}</p>}
      <Panel title="Run detection" right={<span className="text-fg-faint text-[11px]">graph snapshot of one dataset</span>}>
        <div className="flex gap-2 items-center">
          <select aria-label="dataset" className={sel} value={ds} onChange={(e) => setDs(e.target.value)}>
            {datasets.length === 0 && <option value="">no datasets</option>}
            {datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.origin})</option>)}
          </select>
          <button className={btn} disabled={!ds || busy || !can("anomaly:review")} onClick={run}>{busy ? "Running…" : "Run detectors"}</button>
          {msg && <span className="text-[12px] text-fg-dim">{msg}</span>}
        </div>
      </Panel>
      <div className="grid grid-cols-[1fr_320px] gap-3 min-h-0 flex-1">
        <Panel title={`Anomalies (${total})`} className="min-h-0" bodyClass="p-3 overflow-auto"
          right={<span className="flex gap-2">
            <select aria-label="method" className={sel} value={method} onChange={(e) => setMethod(e.target.value)}><option value="">all methods</option>{methods.map((m) => <option key={m}>{m}</option>)}</select>
            <select aria-label="status" className={sel} value={status} onChange={(e) => setStatus(e.target.value)}>{["", "NEW", "INVESTIGATING", "ESCALATED", "DISMISSED"].map((s) => <option key={s} value={s}>{s || "any status"}</option>)}</select>
            <select aria-label="min severity" className={sel} value={minSev} onChange={(e) => setMinSev(e.target.value)}>{["LOW", "MEDIUM", "HIGH", "CRITICAL"].map((s) => <option key={s}>{s}</option>)}</select>
          </span>}>
          {items.length === 0 && <Empty>No anomalies match. Run detection on a dataset, or relax the filters.</Empty>}
          <ul className="flex flex-col gap-2">
            {items.map((a) => (
              <li key={a.id} className="border border-line rounded-sm p-2">
                <div className="flex items-center gap-2 text-[12px]">
                  <span className={`font-semibold ${sevCls[a.severity]}`}>{a.severity}</span>
                  <span className="text-fg-dim">{a.method}</span><OriginBadge origin={a.origin} />
                  <span className="ml-auto text-fg-faint">{a.status}</span>
                </div>
                <p className="text-[12px] mt-1">{a.explanation}</p>
                <p className="text-[11px] text-fg-faint mt-1">Entities: {a.entities.map((e) => e.name).join(", ")}{a.n_entities > a.entities.length ? ` (+${a.n_entities - a.entities.length} more)` : ""}</p>
                <button className="text-[11px] underline text-fg-dim mt-1" onClick={() => setOpen(open === a.id ? null : a.id)}>{open === a.id ? "hide" : "show"} observations</button>
                {open === a.id && <pre className="text-[11px] bg-ink-800 p-2 mt-1 overflow-auto">{JSON.stringify(a.observations, null, 2)}</pre>}
                {can("anomaly:review") && a.status !== "DISMISSED" && (
                  <div className="flex gap-2 mt-2">
                    <button className={btn} onClick={() => act(a.id, "INVESTIGATE")}>Investigate</button>
                    <button className={btn} onClick={() => act(a.id, "DISMISS")}>Dismiss</button>
                    <button className={btn} onClick={() => act(a.id, "ESCALATE")}>Escalate</button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Panel>
        <Panel title="Detector evaluation" bodyClass="p-3 overflow-auto">
          {ev.length === 0 ? <Empty>No evaluation yet. It exists only for synthetic datasets with planted anomalies.</Empty> : (
            <table className="w-full text-[11px]"><thead><tr className="text-fg-faint text-left"><th>planted type</th><th>recall</th><th>flagged</th><th>precision</th></tr></thead>
              <tbody>{ev.map((e) => (
                <tr key={e.metric}><td>{e.metric.replace(":recall", "")}</td><td>{e.found}/{e.planted}</td><td>{e.flagged}</td><td>{(e.precision * 100).toFixed(0)}%</td></tr>
              ))}</tbody></table>
          )}
          {evBasis && <p className="text-[11px] text-fg-faint mt-2">{evBasis}. Precision = flagged items touching a planted anomaly; other flags may be genuine natural outliers.</p>}
        </Panel>
      </div>
    </div>
  );
}
