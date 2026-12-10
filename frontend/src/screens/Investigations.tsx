import { useCallback, useEffect, useState } from "react";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { Dataset, GNode, InvDetail, InvEvidence, InvFindings } from "../lib/types";
import { useAuth } from "../stores/auth";

const sel = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px]";
const btn = "h-7 px-2 border border-line-strong rounded-sm text-[12px] hover:bg-ink-700 disabled:opacity-40";
const stCls: Record<string, string> = { SUCCEEDED: "text-green-400", FAILED: "text-red-400", AWAITING_APPROVAL: "text-yellow-300", SKIPPED: "text-fg-faint", PENDING: "text-fg-faint", RUNNING: "text-blue-300" };

export function Investigations() {
  const can = useAuth((s) => s.can);
  const me = useAuth((s) => s.me);
  const [list, setList] = useState<{ id: string; title: string; status: string }[]>([]);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [ds, setDs] = useState("");
  const [title, setTitle] = useState("");
  const [objective, setObjective] = useState("");
  const [q, setQ] = useState("");
  const [found, setFound] = useState<GNode[]>([]);
  const [subjects, setSubjects] = useState<GNode[]>([]);
  const [escalate, setEscalate] = useState(false);
  const [cur, setCur] = useState<InvDetail | null>(null);
  const [fin, setFin] = useState<InvFindings | null>(null);
  const [ev, setEv] = useState<InvEvidence[]>([]);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const fail = (e: unknown) => setErr(e instanceof ApiError ? e.message : "request failed");

  const refresh = useCallback(() => { api<{ items: typeof list }>("/investigations").then((r) => setList(r.items)).catch(fail); }, []);
  useEffect(refresh, [refresh]);
  useEffect(() => { api<{ items: Dataset[] }>("/datasets").then((r) => { setDatasets(r.items); setDs((d) => d || r.items[0]?.id || ""); }).catch(fail); }, []);

  const open = useCallback(async (id: string) => {
    try {
      const [d, f, e] = await Promise.all([api<InvDetail>(`/investigations/${id}`), api<InvFindings>(`/investigations/${id}/findings`), api<{ items: InvEvidence[] }>(`/investigations/${id}/evidence`)]);
      setCur(d); setFin(f); setEv(e.items); setErr(null);
    } catch (e) { fail(e); }
  }, []);

  const search = async () => { try { setFound((await api<{ items: GNode[] }>(`/entities?q=${encodeURIComponent(q)}&limit=8`)).items); } catch (e) { fail(e); } };
  const create = async () => {
    setBusy(true);
    try {
      const d = await api<InvDetail>("/investigations", { method: "POST", body: JSON.stringify({ title, objective, dataset_ids: [ds], subject_entity_ids: subjects.map((s) => s.id), escalate_anomalies: escalate }) });
      setSubjects([]); setTitle(""); setObjective(""); refresh(); await open(d.id);
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const start = async () => { if (!cur) return; setBusy(true); try { await api(`/investigations/${cur.id}/start`, { method: "POST" }); await open(cur.id); refresh(); } catch (e) { fail(e); } finally { setBusy(false); } };
  const makeReport = async () => {
    if (!cur) return;
    try {
      const r = await api<{ id: string }>(`/investigations/${cur.id}/report`, { method: "POST" });
      const res = await fetch(`/api/v1/reports/${r.id}?format=md`, { headers: { Authorization: `Bearer ${useAuth.getState().token}` } });
      setReport(await res.text());
    } catch (e) { fail(e); }
  };
  const decide = async (tid: string, decision: "APPROVE" | "REJECT") => { if (!cur) return; try { await api(`/investigations/${cur.id}/tasks/${tid}/decision`, { method: "POST", body: JSON.stringify({ decision }) }); await open(cur.id); refresh(); } catch (e) { fail(e); } };

  const own = cur && me && cur.created_by === me.id;
  return (
    <div className="flex flex-col gap-3 h-full min-h-0">
      <h1 className="text-[18px]">Investigation Workspace</h1>
      <p className="text-[12px] text-fg-dim max-w-3xl">
        Deterministic specialist agents call permissioned tools over your datasets. Every claim must cite evidence gathered in the investigation or the evidence gate rejects it.
        Agents never mark anything VERIFIED. Consequential actions wait for a different, authorised human.
      </p>
      {err && <p role="alert" className="text-red-400 text-[12px]">{err}</p>}
      <div className="grid grid-cols-[300px_1fr] gap-3 min-h-0 flex-1">
        <div className="flex flex-col gap-3 min-h-0 overflow-auto">
          <Panel title="New investigation">
            <div className="flex flex-col gap-2">
              <input aria-label="title" className={sel} placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
              <textarea aria-label="objective" className={`${sel} h-16 py-1`} placeholder="Objective" value={objective} onChange={(e) => setObjective(e.target.value)} />
              <select aria-label="dataset" className={sel} value={ds} onChange={(e) => setDs(e.target.value)}>{datasets.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.origin})</option>)}</select>
              <div className="flex gap-1"><input aria-label="find subject" className={`${sel} flex-1`} placeholder="Find subject entity" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} /><button className={btn} onClick={search}>Find</button></div>
              <ul className="flex flex-wrap gap-1">{found.map((n) => <li key={n.id}><button className="px-2 h-6 text-[11px] border border-line rounded-sm" onClick={() => subjects.length < 5 && !subjects.some((s) => s.id === n.id) && setSubjects([...subjects, n])}>{n.name}</button></li>)}</ul>
              <p className="text-[11px] text-fg-dim">Subjects: {subjects.map((s) => s.name).join(", ") || "none yet (1–5)"}</p>
              <label className="text-[11px] flex gap-1 items-center"><input type="checkbox" checked={escalate} onChange={(e) => setEscalate(e.target.checked)} /> include "escalate anomalies" (needs approval)</label>
              <button className={btn} disabled={busy || !can("investigation:write") || title.length < 3 || objective.length < 3 || subjects.length === 0} onClick={create}>Create</button>
            </div>
          </Panel>
          <Panel title={`Investigations (${list.length})`}>
            {list.length === 0 && <Empty>None yet.</Empty>}
            <ul className="flex flex-col gap-1">{list.map((i) => <li key={i.id}><button className="text-left text-[12px] w-full hover:bg-ink-700 px-1" onClick={() => open(i.id)}>{i.title} <span className="text-fg-faint">{i.status}</span></button></li>)}</ul>
          </Panel>
        </div>
        <div className="flex flex-col gap-3 min-h-0 overflow-auto">
          {!cur ? <Panel title="Select an investigation"><Empty>Create or open an investigation to see its plan, findings and evidence.</Empty></Panel> : (<>
            <Panel title={`${cur.title} — ${cur.status}`} right={cur.status === "DRAFT" ? <button className={btn} disabled={busy} onClick={start}>{busy ? "Running…" : "Start"}</button> : <button className={btn} onClick={makeReport}>Generate report</button>}>
              <p className="text-[12px] mb-2">{cur.objective}</p>
              <table className="w-full text-[11px]"><thead><tr className="text-left text-fg-faint"><th>agent</th><th>tool</th><th>status</th><th>tries</th><th /></tr></thead><tbody>
                {cur.tasks.map((t) => (
                  <tr key={t.id}><td>{t.agent}</td><td>{t.tool}</td><td className={stCls[t.status]}>{t.status}</td><td>{t.attempts}</td>
                    <td>{t.status === "AWAITING_APPROVAL" && (can("agent:approve") && !own
                      ? <span className="flex gap-1"><button className={btn} onClick={() => decide(t.id, "APPROVE")}>Approve</button><button className={btn} onClick={() => decide(t.id, "REJECT")}>Reject</button></span>
                      : <span className="text-fg-faint">needs another reviewer</span>)}{t.error && <span className="text-red-400"> {t.error}</span>}</td></tr>
                ))}</tbody></table>
            </Panel>
            <Panel title="Findings" bodyClass="p-3">
              {fin?.summary && <p className="text-[12px] mb-2"><b>{fin.summary.outcome === "INSUFFICIENT_EVIDENCE" ? "Insufficient evidence" : "Findings"}</b> — {fin.summary.statement}</p>}
              {fin && fin.claims.length === 0 && !fin.summary && <Empty>Not run yet.</Empty>}
              <ul className="flex flex-col gap-1.5">{fin?.claims.map((c, i) => <li key={i} className="text-[12px] border border-line rounded-sm p-2">{c.text}<div className="text-[11px] text-fg-faint">{c.epistemic} · {c.agent} · {c.method} · evidence: {c.evidence_ids.length}</div></li>)}</ul>
              {fin && fin.rejected.length > 0 && <p className="text-[11px] text-yellow-300 mt-2">{fin.rejected.length} claim(s) rejected by the evidence gate: {fin.rejected.map((r) => r.reason).join("; ")}</p>}
              {fin?.summary && fin.summary.information_gaps.length > 0 && <div className="mt-2"><div className="text-[11px] text-fg-faint">Information gaps</div><ul className="list-disc ml-4 text-[11px]">{fin.summary.information_gaps.map((g, i) => <li key={i}>{g}</li>)}</ul></div>}
            </Panel>
            {report && <Panel title="Report (deterministic; hash-stamped)" bodyClass="p-3"><pre className="text-[11px] whitespace-pre-wrap">{report}</pre></Panel>}
            <Panel title={`Evidence (${ev.length})`} bodyClass="p-3"><ul className="text-[11px] flex flex-col gap-1">{ev.map((e) => <li key={e.id}><span className="text-fg-faint">{e.kind}</span> {e.excerpt}</li>)}</ul></Panel>
          </>)}
        </div>
      </div>
    </div>
  );
}
