import { useCallback, useRef, useState } from "react";
import { api, ApiError } from "../lib/api";
import { fmtTime } from "../lib/format";
import { usePolling } from "../lib/usePolling";
import type { Job, SchemaDetection } from "../lib/types";
import { useAuth } from "../stores/auth";
import { Empty, Panel } from "./Panel";

const TONE: Record<string, string> = { SUCCEEDED: "text-verified", RUNNING: "text-cyan-atlas", QUEUED: "text-fg-dim", FAILED: "text-anomaly", CANCELLED: "text-fg-faint" };
const btn = "h-7 px-2.5 text-[12px] border border-line-strong rounded-sm hover:bg-ink-700 disabled:opacity-40";
const input = "h-7 px-2 bg-ink-800 border border-line-strong rounded-sm text-[12px] w-24";

export function IngestPanel({ onChange }: { onChange?: () => void }) {
  const can = useAuth((s) => s.can)("ingest:run");
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [country, setCountry] = useState("GB");
  const [max, setMax] = useState(500);
  const [scale, setScale] = useState(0.05);
  const [detect, setDetect] = useState<{ file: File; d: SchemaDetection } | null>(null);
  const [dataset, setDataset] = useState("my-upload");
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try { setJobs((await api<{ items: Job[] }>("/ingest/jobs?limit=30")).items); } catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : "failed to load jobs" }); }
  }, []);
  usePolling(load, 3000);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setMsg(null);
    try { await fn(); setMsg({ ok: true, text: `${label} started` }); void load(); onChange?.(); }
    catch (e) { setMsg({ ok: false, text: e instanceof ApiError ? e.message : `${label} failed` }); }
  };

  const post = (path: string, body: unknown) => api(path, { method: "POST", body: JSON.stringify(body) });

  const onFile = async (f: File | undefined) => {
    if (!f) return;
    setMsg(null);
    const fd = new FormData(); fd.append("file", f);
    try { setDetect({ file: f, d: await api<SchemaDetection>("/ingest/detect-schema", { method: "POST", body: fd }) }); }
    catch (e) { setDetect(null); setMsg({ ok: false, text: e instanceof ApiError ? e.message : "schema detection failed" }); }
  };

  const ingestUpload = () => {
    if (!detect) return;
    const sug = detect.d.entity_type_suggestions[0];
    const idf = detect.d.id_candidates[0];
    if (!sug || !idf) { setMsg({ ok: false, text: "No usable mapping could be inferred (needs an identifier column and a recognisable entity type)." }); return; }
    const mapping = { kind: "entity", entity_type: sug.entity_type, id_field: idf, fields: sug.fields };
    const fd = new FormData(); fd.append("file", detect.file); fd.append("mapping", JSON.stringify(mapping)); fd.append("dataset", dataset);
    void act("Upload ingestion", () => api("/ingest/jobs", { method: "POST", body: fd }));
    setDetect(null); if (fileRef.current) fileRef.current.value = "";
  };

  return (
    <Panel title="Sources & ingestion jobs" className="col-span-12" bodyClass="p-0"
      right={<span className="text-[10.5px] text-fg-faint">refreshes every 3 s</span>}>
      {can && (
        <div className="flex flex-wrap items-end gap-x-6 gap-y-2 p-3 border-b border-line">
          <div className="flex items-end gap-1.5">
            <label className="text-[10px] uppercase tracking-wider text-fg-faint">Country<input aria-label="GLEIF country" className={`${input} block w-14 uppercase`} maxLength={2} value={country} onChange={(e) => setCountry(e.target.value.toUpperCase())} /></label>
            <label className="text-[10px] uppercase tracking-wider text-fg-faint">Max records<input aria-label="GLEIF max records" type="number" min={1} max={20000} className={`${input} block`} value={max} onChange={(e) => setMax(Number(e.target.value))} /></label>
            <button className={btn} onClick={() => act("GLEIF collection", () => post("/collect/gleif", { country, max_records: max }))} title="Real company records from the official GLEIF open-data API (CC0)">Load real data (GLEIF)</button>
          </div>
          <div className="flex items-end gap-1.5">
            <label className="text-[10px] uppercase tracking-wider text-fg-faint">Scale<input aria-label="Synthetic scale" type="number" step={0.01} min={0.01} max={1} className={`${input} block`} value={scale} onChange={(e) => setScale(Number(e.target.value))} /></label>
            <button className={btn} onClick={() => act("Synthetic generation", () => post("/ingest/synthetic", { scale }))}>Generate SYNTHETIC data</button>
          </div>
          <div className="flex items-end gap-1.5">
            <label className="text-[10px] uppercase tracking-wider text-fg-faint">Your file<input ref={fileRef} aria-label="Upload file" type="file" accept=".csv,.json,.xml,.pdf" className="block text-[11px] w-56" onChange={(e) => void onFile(e.target.files?.[0])} /></label>
          </div>
        </div>
      )}
      {!can && <div className="p-3 border-b border-line"><Empty>Your role cannot start ingestion (requires ingest:run). Jobs below are read-only.</Empty></div>}

      {detect && (
        <div className="p-3 border-b border-line bg-ink-800/50 text-[12px]" role="region" aria-label="Schema detection">
          <div className="mb-1"><span className="text-fg-dim">Detected {detect.d.format.toUpperCase()}, {detect.d.sampled_rows} rows sampled. </span>
            {detect.d.entity_type_suggestions[0] ? <>Suggested type <b>{detect.d.entity_type_suggestions[0].entity_type}</b>, id column <code>{detect.d.id_candidates[0] ?? "none found"}</code>.</> : "No entity type recognised."}</div>
          <table className="text-[11.5px] mb-2"><tbody>{Object.entries(detect.d.entity_type_suggestions[0]?.fields ?? {}).map(([prop, col]) => (
            <tr key={prop}><td className="pr-3 font-mono text-fg-dim">{prop}</td><td className="font-mono">← {col}</td></tr>))}</tbody></table>
          <label className="text-[10px] uppercase tracking-wider text-fg-faint mr-2">Dataset<input aria-label="Dataset name" className={`${input} w-40 ml-1`} value={dataset} onChange={(e) => setDataset(e.target.value)} /></label>
          <button className={btn} onClick={ingestUpload}>Ingest with this mapping</button>
          <button className={`${btn} ml-1`} onClick={() => setDetect(null)}>Cancel</button>
        </div>
      )}
      {msg && <div role="status" className={`px-3 py-1.5 text-[12px] ${msg.ok ? "text-verified" : "text-anomaly"}`}>{msg.text}</div>}

      {!jobs ? <div className="p-3"><Empty>Loading…</Empty></div> : jobs.length === 0 ? <div className="p-3"><Empty>No ingestion jobs yet. Load some data above.</Empty></div> : (
        <table className="w-full text-[12px]"><thead><tr className="text-fg-faint text-left text-[10px] uppercase tracking-wider">
          <th className="px-3 py-1.5">Source</th><th>Status</th><th className="text-right">Processed</th><th className="text-right">Rejected</th><th className="text-right">Dup.</th><th className="text-right">Quality</th><th className="text-right">Rec/s</th><th className="pr-3 text-right">Created</th></tr></thead>
          <tbody>{jobs.map((j) => (
            <tr key={j.id} className="border-t border-line/60"><td className="px-3 py-1">{j.source}<span className="text-fg-faint"> · {j.dataset}</span></td>
              <td className={TONE[j.status]} title={j.error_summary ?? undefined}>{j.status}</td>
              <td className="text-right font-mono">{j.records_accepted.toLocaleString()} / {j.records_total.toLocaleString()}</td>
              <td className={`text-right font-mono ${j.records_rejected ? "text-uncertain" : "text-fg-faint"}`}>{j.records_rejected}</td>
              <td className="text-right font-mono text-fg-faint">{j.records_duplicate}</td>
              <td className="text-right font-mono" title="0.5·completeness + 0.3·validity + 0.2·plausibility">{j.quality_score == null ? "—" : j.quality_score.toFixed(3)}</td>
              <td className="text-right font-mono">{j.throughput_rps ?? "—"}</td>
              <td className="pr-3 text-right text-fg-faint font-mono">{fmtTime(j.created_at).slice(5, 16)}</td></tr>))}</tbody></table>)}
    </Panel>
  );
}
