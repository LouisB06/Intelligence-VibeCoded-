import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import type { Candidate, Dataset, ErRun } from "../lib/types";
import { usePolling } from "../lib/usePolling";
import { useAuth } from "../stores/auth";
import { OriginBadge } from "./Badges";
import { Empty, Panel } from "./Panel";

const btn = "h-7 px-2.5 text-[12px] border border-line-strong rounded-sm hover:bg-ink-700 disabled:opacity-40";
const attrLine = (a: Record<string, unknown>) => Object.entries(a).filter(([, v]) => v != null && v !== "").slice(0, 4).map(([k, v]) => `${k}: ${String(v)}`).join(" · ");

export function ResolutionPanel({ refreshKey = 0 }: { refreshKey?: number }) {
  const can = useAuth((s) => s.can);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [ds, setDs] = useState<string>("");
  const [cands, setCands] = useState<Candidate[] | null>(null);
  const [sel, setSel] = useState<Candidate | null>(null);
  const [run, setRun] = useState<ErRun | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const err = (e: unknown, fallback: string) => setMsg({ ok: false, text: e instanceof ApiError ? e.message : fallback });

  useEffect(() => {
    api<{ items: Dataset[] }>("/datasets").then((r) => { setDatasets(r.items); setDs((d) => d || r.items[0]?.id || ""); }).catch((e) => err(e, "failed to load datasets"));
  }, [refreshKey]);

  // `latest` guards against a slow earlier response overwriting the list for the currently selected dataset
  const latest = useRef(0);
  const loadCands = useCallback(async () => {
    const id = ++latest.current;
    try {
      const r = await api<{ items: Candidate[] }>(`/resolution/candidates?status=PENDING&limit=25&dataset_id=${ds}`);
      if (id === latest.current) setCands(r.items);
    } catch (e) { if (id === latest.current) err(e, "failed to load candidates"); }
  }, [ds]);
  useEffect(() => { setSel(null); if (ds) void loadCands(); else setCands([]); }, [loadCands, refreshKey, ds]);

  const pollRun = useCallback(async () => {
    if (!run || !["QUEUED", "RUNNING"].includes(run.status)) return;
    try { const r = await api<ErRun>(`/resolution/runs/${run.id}`); setRun(r); if (!["QUEUED", "RUNNING"].includes(r.status)) void loadCands(); } catch (e) { err(e, "failed to poll run"); }
  }, [run, loadCands]);
  usePolling(pollRun, 2000);

  const start = async () => {
    setMsg(null);
    try { const r = await api<{ id: string; status: string }>("/resolution/run", { method: "POST", body: JSON.stringify({ dataset_id: ds }) }); setRun(await api<ErRun>(`/resolution/runs/${r.id}`)); }
    catch (e) { err(e, "could not start resolution"); }
  };

  const open = async (c: Candidate) => { try { setSel(await api<Candidate>(`/resolution/candidates/${c.id}`)); } catch (e) { err(e, "failed to load candidate"); } };

  const decide = async (decision: "CONFIRM" | "REJECT" | "DEFER") => {
    if (!sel) return;
    try {
      await api(`/resolution/candidates/${sel.id}/decision`, { method: "POST", body: JSON.stringify({ decision }) });
      setMsg({ ok: true, text: `${decision.toLowerCase()}ed — recorded in the audit log${decision === "CONFIRM" ? "; the merge is reversible" : ""}` });
      setSel(null); void loadCands();
    } catch (e) { err(e, "decision failed"); }
  };

  const fams = run?.summary?.families;
  return (
    <Panel title="Entity resolution — review queue" className="col-span-12" bodyClass="p-0"
      right={<span className="text-[10.5px] text-fg-faint">no record is ever merged automatically</span>}>
      <div className="flex flex-wrap items-center gap-2 p-3 border-b border-line">
        <select aria-label="Dataset" className="h-7 bg-ink-800 border border-line-strong rounded-sm text-[12px] px-1" value={ds} onChange={(e) => setDs(e.target.value)}>
          {datasets.length === 0 && <option value="">no datasets</option>}
          {datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.origin})</option>)}</select>
        {can("entity:resolve") && <button className={btn} disabled={!ds || run?.status === "RUNNING" || run?.status === "QUEUED"} onClick={() => void start()}>Run entity resolution</button>}
        {run && <span className="text-[12px] text-fg-dim" role="status">run {run.status.toLowerCase()}{run.error ? `: ${run.error}` : ""}</span>}
      </div>
      {fams && (
        <div className="px-3 py-2 border-b border-line text-[11.5px] text-fg-dim">
          {Object.entries(fams).map(([f, v]) => {
            const t = v.evaluation_vs_synthetic_truth?.thresholds.find((x) => x.threshold === 0.5);
            return <span key={f} className="mr-5"><b className="text-fg">{f}</b> {v.records.toLocaleString()} records → {v.candidate_pairs.toLocaleString()} candidate pairs → {v.persisted.created} new for review
              {t && <span title="Measured against synthetic ground truth only"> · precision {(t.precision * 100).toFixed(1)}% / recall {(t.recall_vs_all_true_pairs * 100).toFixed(1)}% (synthetic truth)</span>}</span>;
          })}
          {!Object.values(fams).some((v) => v.evaluation_vs_synthetic_truth) && <span className="text-fg-faint">Accuracy cannot be measured on real data: there is no ground truth.</span>}
        </div>)}
      {msg && <div role="status" className={`px-3 py-1.5 text-[12px] ${msg.ok ? "text-verified" : "text-anomaly"}`}>{msg.text}</div>}

      <div className="grid grid-cols-[360px_1fr] min-h-[220px]">
        <ul className="border-r border-line max-h-[460px] overflow-auto">
          {!cands ? <li className="p-3"><Empty>Loading…</Empty></li> : cands.length === 0 ? <li className="p-3"><Empty>No pending candidates. Run resolution on a dataset.</Empty></li> :
            cands.map((c) => (
              <li key={c.id}><button onClick={() => void open(c)} className={`w-full text-left px-3 py-1.5 border-b border-line/60 ${sel?.id === c.id ? "bg-cyan-atlas/10" : "hover:bg-ink-700"}`}>
                <div className="flex justify-between text-[12px]"><span className="truncate">{c.a?.name} <span className="text-fg-faint">≟</span> {c.b?.name}</span><span className="font-mono text-cyan-atlas ml-2">{c.posterior.toFixed(3)}</span></div>
                <div className="text-[10.5px] text-fg-faint">{c.a?.type}</div></button></li>))}
        </ul>
        <div className="p-3">
          {!sel ? <Empty>Select a candidate to see the field-by-field evidence.</Empty> : (<div>
            <div className="grid grid-cols-2 gap-3 mb-3">
              {[sel.a, sel.b].map((e, i) => e && <div key={i} className="border border-line rounded-sm p-2"><div className="flex items-center gap-2"><b className="text-[13px]">{e.name}</b><OriginBadge origin={e.origin} /></div>
                <div className="text-[11px] text-fg-dim mt-1 break-words">{attrLine(e.attributes)}</div></div>)}
            </div>
            <p className="text-[12px] text-fg-dim mb-2">{sel.explanation?.summary}</p>
            <table className="w-full text-[11.5px] mb-2"><thead><tr className="text-fg-faint text-left text-[10px] uppercase tracking-wider"><th>Field</th><th>A</th><th>B</th><th>Agreement</th><th className="text-right">Weight (log₂)</th></tr></thead>
              <tbody>{sel.explanation?.fields.map((f) => (
                <tr key={f.field} className="border-t border-line/60"><td className="py-0.5 font-mono">{f.field}</td><td className="truncate max-w-[140px]">{f.a ?? "—"}</td><td className="truncate max-w-[140px]">{f.b ?? "—"}</td>
                  <td className="text-fg-dim">{f.label}</td>
                  <td className={`text-right font-mono ${f.weight_log2 > 0.5 ? "text-verified" : f.weight_log2 < -0.5 ? "text-anomaly" : "text-fg-faint"}`}>{f.weight_log2 > 0 ? "+" : ""}{f.weight_log2.toFixed(1)}</td></tr>))}</tbody></table>
            <ul className="text-[11px] text-fg-faint list-disc pl-4 mb-3">{sel.explanation?.caveats.map((c) => <li key={c}>{c}</li>)}</ul>
            <div className="flex gap-1.5">
              {can("entity:resolve") && <><button className={btn} onClick={() => void decide("REJECT")}>Not the same</button><button className={btn} onClick={() => void decide("DEFER")}>Defer</button></>}
              {can("entity:merge:approve") ? <button className={`${btn} border-cyan-atlas/60 text-cyan-atlas`} onClick={() => void decide("CONFIRM")}>Confirm same entity</button>
                : <span className="text-[11px] text-fg-faint self-center ml-2">Confirming a merge requires the reviewer role.</span>}
            </div>
          </div>)}
        </div>
      </div>
    </Panel>
  );
}
