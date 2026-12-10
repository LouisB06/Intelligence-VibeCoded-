import { useCallback, useEffect, useState } from "react";
import { EpistemicBadge, OriginBadge } from "../components/Badges";
import { epiColor, GraphCanvas, typeColor } from "../components/GraphCanvas";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { GEdge, GNode, Hub, Subgraph } from "../lib/types";

const input = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px]";
const iso = (d: string) => (d ? `${d}T00:00:00Z` : "");
const d10 = (s: string | null) => (s ? s.slice(0, 10) : "…");

export function EntityGraph() {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<GNode[]>([]);
  const [hubs, setHubs] = useState<Hub[]>([]);
  const [centre, setCentre] = useState<string | null>(null);
  const [depth, setDepth] = useState(1);
  const [validAt, setValidAt] = useState("");
  const [knownAt, setKnownAt] = useState("");
  const [types, setTypes] = useState("");
  const [g, setG] = useState<Subgraph | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [history, setHistory] = useState<GEdge[] | null>(null);
  const [diff, setDiff] = useState<{ axis: string; added: number; removed: number; names: string[] } | null>(null);
  const [d1, setD1] = useState(""); const [d2, setD2] = useState(""); const [axis, setAxis] = useState("valid");
  const [err, setErr] = useState<string | null>(null);
  const fail = (e: unknown) => setErr(e instanceof ApiError ? e.message : "request failed");

  useEffect(() => { api<{ items: Hub[] }>("/graph/hubs?limit=12").then((r) => setHubs(r.items)).catch(fail); }, []);

  const params = useCallback(() => {
    const p = new URLSearchParams({ depth: String(depth) });
    if (validAt) p.set("valid_at", iso(validAt));
    if (knownAt) p.set("known_at", iso(knownAt));
    if (types.trim()) p.set("types", types.trim());
    return p;
  }, [depth, validAt, knownAt, types]);

  useEffect(() => {
    if (!centre) return;
    let live = true;
    setErr(null);
    api<Subgraph>(`/graph/neighbourhood?entity_id=${centre}&${params()}`).then((r) => { if (live) setG(r); }).catch((e) => { if (live) fail(e); });
    return () => { live = false; };
  }, [centre, params]);

  const search = async () => {
    setErr(null);
    try { setFound((await api<{ items: GNode[] }>(`/entities?q=${encodeURIComponent(q)}&limit=10`)).items); } catch (e) { fail(e); }
  };
  const pick = (id: string) => { setCentre(id); setSel(id); setHistory(null); setDiff(null); };
  const showHistory = async (id: string) => {
    try { setHistory((await api<{ versions: GEdge[] }>(`/graph/timeline/${id}`)).versions); } catch (e) { fail(e); }
  };
  const runDiff = async () => {
    if (!centre || !d1 || !d2) return;
    try {
      const r = await api<{ added_edges: GEdge[]; removed_edges: GEdge[]; added_nodes: GNode[]; removed_nodes: GNode[] }>(
        `/graph/diff?entity_id=${centre}&depth=${depth}&axis=${axis}&t1=${iso(d1)}&t2=${iso(d2)}`);
      setDiff({ axis, added: r.added_edges.length, removed: r.removed_edges.length,
        names: [...r.added_nodes.map((n) => `+ ${n.name}`), ...r.removed_nodes.map((n) => `− ${n.name}`)] });
    } catch (e) { fail(e); }
  };

  const node = g?.nodes.find((n) => n.id === sel) ?? null;
  const nodeName = (id: string | GNode) => g?.nodes.find((n) => n.id === String(id))?.name ?? String(id);
  const edgesOf = g && sel ? g.edges.filter((e) => String(e.source) === sel || String(e.target) === sel) : [];

  return (
    <div className="grid gap-4 grid-cols-12 auto-rows-min">
      <header className="col-span-12"><h1 className="text-[18px]">Entity Graph</h1>
        <p className="text-fg-faint text-[12px]">Bitemporal: <b>valid time</b> = when it was true in the world · <b>known time</b> = what ATLAS believed then. Duplicates you confirmed are shown as one node.</p></header>

      <Panel title="Find an entity" className="col-span-12" bodyClass="p-3">
        <div className="flex flex-wrap items-end gap-3">
          <form onSubmit={(e) => { e.preventDefault(); void search(); }} className="flex gap-1.5">
            <input aria-label="Search entities" className={`${input} w-56`} placeholder="Search by name…" value={q} onChange={(e) => setQ(e.target.value)} />
            <button className="h-7 px-2.5 text-[12px] border border-line-strong rounded-sm hover:bg-ink-700">Search</button></form>
          <label className="text-[10px] uppercase tracking-wider text-fg-faint">Depth<select aria-label="Depth" className={`${input} block`} value={depth} onChange={(e) => setDepth(Number(e.target.value))}>{[1, 2, 3, 4].map((d) => <option key={d}>{d}</option>)}</select></label>
          <label className="text-[10px] uppercase tracking-wider text-fg-faint">As valid on<input aria-label="Valid at" type="date" className={`${input} block`} value={validAt} onChange={(e) => setValidAt(e.target.value)} /></label>
          <label className="text-[10px] uppercase tracking-wider text-fg-faint">As known on<input aria-label="Known at" type="date" className={`${input} block`} value={knownAt} onChange={(e) => setKnownAt(e.target.value)} /></label>
          <label className="text-[10px] uppercase tracking-wider text-fg-faint">Relationship types<input aria-label="Relationship types" className={`${input} block w-44`} placeholder="OWNS,SUPPLIES (all)" value={types} onChange={(e) => setTypes(e.target.value)} /></label>
          {(validAt || knownAt) && <button className="h-7 px-2 text-[11px] text-fg-dim underline" onClick={() => { setValidAt(""); setKnownAt(""); }}>reset to now</button>}
        </div>
        {found.length > 0 && <ul className="mt-2 flex flex-wrap gap-1.5">{found.map((n) => <li key={n.id}><button onClick={() => pick(n.id)} className="px-2 h-6 text-[11.5px] border border-line rounded-sm hover:bg-ink-700">{n.name} <span className="text-fg-faint">{n.type}</span></button></li>)}</ul>}
        {!centre && hubs.length > 0 && <div className="mt-3"><div className="text-[10px] uppercase tracking-wider text-fg-faint mb-1">Most connected (start here)</div>
          <ul className="flex flex-wrap gap-1.5">{hubs.map((h) => <li key={h.id}><button onClick={() => pick(h.id)} className="px-2 h-6 text-[11.5px] border border-line rounded-sm hover:bg-ink-700">{h.name} <span className="text-fg-faint">{h.degree}</span></button></li>)}</ul></div>}
        {err && <div role="alert" className="mt-2 text-[12px] text-anomaly">{err}</div>}
      </Panel>

      <Panel title={g ? `${g.nodes.length} nodes · ${g.edges.length} relationships${g.truncated ? " (truncated)" : ""}` : "Graph"} className="col-span-8" bodyClass="p-2"
        right={<span className="text-[10.5px] text-fg-faint">click = inspect · double-click = re-centre · dashed ring = not real-world</span>}>
        {!g ? <Empty>{centre ? "Loading…" : "Search for an entity or pick one of the most-connected to begin."}</Empty> : g.nodes.length <= 1 && g.edges.length === 0 ? <Empty>No relationships are visible for this entity under the selected times and filters.</Empty> :
          <GraphCanvas nodes={g.nodes} edges={g.edges} centre={centre} selected={sel} onSelect={(id) => { setSel(id); setHistory(null); }} onCentre={pick} />}
        {g && <div className="flex flex-wrap gap-x-4 gap-y-1 px-1 pt-2 text-[10.5px] text-fg-dim">
          {[...new Set(g.nodes.map((n) => n.type))].map((t) => <span key={t}><i className="inline-block w-2 h-2 rounded-full mr-1" style={{ background: typeColor(t) }} />{t}</span>)}
          <span className="text-fg-faint">edges:</span>{(["VERIFIED", "INFERRED", "HYPOTHESIS", "UNKNOWN"] as const).map((s) => <span key={s}><i className="inline-block w-3 h-0.5 mr-1 align-middle" style={{ background: epiColor(s) }} />{s}</span>)}
          <span className="text-fg-faint">dashed edge = relationship has ended</span></div>}
      </Panel>

      <div className="col-span-4 flex flex-col gap-4">
        <Panel title="Inspector" bodyClass="p-3">
          {!node ? <Empty>Select a node.</Empty> : (<div className="text-[12px]">
            <div className="flex items-center gap-2 mb-1"><b className="text-[13px]">{node.name}</b><OriginBadge origin={node.origin} /><EpistemicBadge status={node.epistemic_status} /></div>
            <div className="text-fg-faint mb-2">{node.type}</div>
            <div className="text-[10px] uppercase tracking-wider text-fg-faint mb-1">Relationships in this view</div>
            {edgesOf.length === 0 ? <Empty>none</Empty> : <ul className="max-h-48 overflow-auto">{edgesOf.map((e) => (
              <li key={e.id} className="py-1 border-t border-line/60"><span className="font-mono text-cyan-atlas/90">{e.type}</span>{" "}
                {String(e.source) === sel ? "→" : "←"} {nodeName(String(e.source) === sel ? e.target : e.source)}
                <div className="text-[10.5px] text-fg-faint">valid {d10(e.valid_from)} → {d10(e.valid_to)} · recorded {d10(e.recorded_at)} · <EpistemicBadge status={e.epistemic_status} />
                  {e.confidence != null && <span title={e.confidence_method ?? ""}> · confidence {e.confidence.toFixed(2)} <span className="text-fg-faint">({e.confidence_method})</span></span>}</div></li>))}</ul>}
            <button className="mt-2 h-7 px-2.5 text-[12px] border border-line-strong rounded-sm hover:bg-ink-700" onClick={() => void showHistory(node.id)}>Show full history</button>
          </div>)}
        </Panel>
        {history && <Panel title={`History — ${history.length} versions`} bodyClass="p-3">
          <ul className="max-h-56 overflow-auto text-[11px]">{history.map((e) => (
            <li key={e.id} className="py-1 border-t border-line/60"><span className="font-mono">{e.type}</span> {nodeName(e.source)} → {nodeName(e.target)}
              <div className="text-fg-faint">believed {d10(e.recorded_at)} → {e.superseded_at ? d10(e.superseded_at) : "now"}{e.supersedes_id ? " (correction)" : ""} · valid {d10(e.valid_from)} → {d10(e.valid_to)}</div></li>))}</ul></Panel>}
        <Panel title="Compare two moments" bodyClass="p-3">
          <div className="flex flex-wrap items-end gap-1.5 text-[12px]">
            <select aria-label="Diff axis" className={input} value={axis} onChange={(e) => setAxis(e.target.value)}><option value="valid">valid time</option><option value="known">known time</option></select>
            <input aria-label="From" type="date" className={input} value={d1} onChange={(e) => setD1(e.target.value)} /><input aria-label="To" type="date" className={input} value={d2} onChange={(e) => setD2(e.target.value)} />
            <button disabled={!centre || !d1 || !d2} className="h-7 px-2.5 border border-line-strong rounded-sm hover:bg-ink-700 disabled:opacity-40" onClick={() => void runDiff()}>Diff</button></div>
          {diff && <div className="mt-2 text-[12px]" role="status"><b>{diff.added}</b> relationships appear, <b>{diff.removed}</b> disappear ({diff.axis} time).
            <ul className="text-[11px] text-fg-dim mt-1 max-h-24 overflow-auto">{diff.names.map((n) => <li key={n}>{n}</li>)}</ul></div>}
        </Panel>
      </div>
    </div>
  );
}
