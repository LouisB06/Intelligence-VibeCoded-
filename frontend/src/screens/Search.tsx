import { useEffect, useState } from "react";
import { EpistemicBadge, OriginBadge } from "../components/Badges";
import { Empty, Panel } from "../components/Panel";
import { api, ApiError } from "../lib/api";
import type { EntityRef } from "../lib/types";

const sel = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px]";
const btn = "h-7 px-2 border border-line-strong rounded-sm text-[12px] hover:bg-ink-700 disabled:opacity-40";
const PAGE = 25;
interface Prov { records: { source: string; external_id: string | null; ingested_at: string; content_hash: string }[] }

export function Search() {
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [offset, setOffset] = useState(0);
  const [res, setRes] = useState<{ total: number; items: EntityRef[] } | null>(null);
  const [sel1, setSel1] = useState<EntityRef | null>(null);
  const [prov, setProv] = useState<Prov | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const fail = (e: unknown) => setErr(e instanceof ApiError ? e.message : "request failed");

  const go = (off: number) => {
    const p = new URLSearchParams({ limit: String(PAGE), offset: String(off) });
    if (q.trim()) p.set("q", q.trim());
    if (type) p.set("type", type);
    setOffset(off);
    api<{ total: number; items: EntityRef[] }>(`/entities?${p}`).then((r) => { setRes(r); setErr(null); }).catch(fail);
  };
  useEffect(() => { go(0); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [type]);

  const open = async (e: EntityRef) => {
    setSel1(e); setProv(null);
    try { setProv(await api<Prov>(`/entities/${e.id}/provenance`)); } catch (x) { fail(x); }
  };

  return (
    <div className="flex flex-col gap-3 h-full min-h-0">
      <h1 className="text-[18px]">Intelligence Search</h1>
      <p className="text-[12px] text-fg-dim max-w-3xl">
        Case-insensitive substring search over entity names in the datasets you can read, with source inspection. This is <b>not</b> full-text, fuzzy or semantic search:
        those need an index (OpenSearch is not built), so document contents are not searchable here.
      </p>
      {err && <p role="alert" className="text-red-400 text-[12px]">{err}</p>}
      <div className="flex gap-2">
        <input aria-label="query" className={`${sel} w-72`} placeholder="Entity name contains…" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go(0)} />
        <select aria-label="type" className={sel} value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">any type</option>{["Person", "Company", "Organization", "Location", "Event", "Transaction", "Document"].map((t) => <option key={t}>{t}</option>)}
        </select>
        <button className={btn} onClick={() => go(0)}>Search</button>
      </div>
      <div className="grid grid-cols-[1fr_380px] gap-3 min-h-0 flex-1">
        <Panel title={res ? `Results (${res.total})` : "Results"} bodyClass="p-3 overflow-auto">
          {res && res.items.length === 0 && <Empty>No entity name matches. Load data in Data Operations if the system is empty.</Empty>}
          <ul className="flex flex-col gap-1">{res?.items.map((e) => (
            <li key={e.id}><button className={`w-full text-left text-[12px] px-2 py-1 border rounded-sm hover:bg-ink-700 ${sel1?.id === e.id ? "border-line-strong" : "border-line"}`} onClick={() => open(e)}>
              {e.name} <span className="text-fg-faint">{e.type}</span> <OriginBadge origin={e.origin} />
            </button></li>))}</ul>
          {res && res.total > PAGE && (
            <div className="flex gap-2 mt-3 items-center text-[11px]">
              <button className={btn} disabled={offset === 0} onClick={() => go(Math.max(0, offset - PAGE))}>Previous</button>
              <span>{offset + 1}–{Math.min(offset + PAGE, res.total)} of {res.total}</span>
              <button className={btn} disabled={offset + PAGE >= res.total} onClick={() => go(offset + PAGE)}>Next</button>
            </div>)}
        </Panel>
        <Panel title="Source inspection" bodyClass="p-3 overflow-auto">
          {!sel1 ? <Empty>Select a result to see its attributes and the raw source records it was built from.</Empty> : (<>
            <p className="text-[13px]">{sel1.name}</p>
            <p className="text-[11px] text-fg-faint mb-2">{sel1.type} · <EpistemicBadge status={sel1.epistemic_status} /></p>
            <pre className="text-[11px] bg-ink-800 p-2 overflow-auto max-h-40">{JSON.stringify(sel1.attributes, null, 2)}</pre>
            <div className="text-[11px] text-fg-faint mt-3 mb-1">Source records</div>
            {!prov ? <Empty>Loading…</Empty> : prov.records.length === 0 ? <Empty>No source records linked.</Empty> :
              <ul className="text-[11px] flex flex-col gap-1">{prov.records.map((r) => <li key={r.content_hash}>{r.source} · id {r.external_id ?? "—"} · ingested {r.ingested_at.slice(0, 10)} · hash {r.content_hash.slice(0, 10)}…</li>)}</ul>}
          </>)}
        </Panel>
      </div>
    </div>
  );
}
