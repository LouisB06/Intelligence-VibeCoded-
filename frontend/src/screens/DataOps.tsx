import { useState } from "react";
import { NotImplemented } from "../components/NotImplemented";
import { Empty, Panel } from "../components/Panel";
import { useSystem } from "../stores/system";

export function DataOps() {
  const ontology = useSystem((s) => s.ontology);
  const [sel, setSel] = useState<string | null>(null);
  const defn = ontology?.definition;
  const selected = defn?.entity_types.find((e) => e.name === sel) ?? defn?.entity_types[0];

  return (
    <div className="grid gap-4 grid-cols-12 auto-rows-min">
      <header className="col-span-12"><h1 className="text-[18px]">Data Operations</h1>
        <p className="text-fg-faint text-[12px]">Schemas are live. Sources, ingestion jobs and pipeline health arrive in Phase 2.</p></header>

      <Panel title={`Ontology schema${ontology ? ` — v${ontology.version}` : ""}`} className="col-span-7" bodyClass="p-0">
        {!defn ? <div className="p-3"><Empty>Loading…</Empty></div> : (
          <div className="grid grid-cols-[180px_1fr]">
            <ul className="border-r border-line">{defn.entity_types.map((e) => (
              <li key={e.name}><button onClick={() => setSel(e.name)} className={`w-full text-left px-3 h-7 text-[12.5px] ${selected?.name === e.name ? "bg-cyan-atlas/10 text-cyan-atlas" : "text-fg-dim hover:bg-ink-700"}`}>
                {e.name}{e.parent && <span className="text-fg-faint text-[10px]"> ⊂ {e.parent}</span>}</button></li>))}</ul>
            <div className="p-3">
              {selected && (<>
                <p className="text-fg-dim mb-2">{selected.description}</p>
                <table className="w-full text-[12px]"><thead><tr className="text-fg-faint text-left text-[10px] uppercase tracking-wider"><th className="pb-1">Property</th><th>Type</th><th>Req.</th><th>Bounds</th></tr></thead>
                  <tbody>{selected.properties.map((p) => (
                    <tr key={p.name} className="border-t border-line/60"><td className="py-1 font-mono">{p.name}</td><td className="text-fg-dim">{p.type}</td>
                      <td>{p.required ? <span className="text-verified">●</span> : <span className="text-fg-faint">–</span>}</td>
                      <td className="font-mono text-fg-faint">{p.minimum != null || p.maximum != null ? `${p.minimum ?? "−∞"} … ${p.maximum ?? "∞"}` : ""}</td></tr>))}</tbody></table>
              </>)}
            </div>
          </div>)}
      </Panel>

      <Panel title="Relationship types" className="col-span-5" bodyClass="p-0 max-h-[420px] overflow-auto">
        {!defn ? <div className="p-3"><Empty>Loading…</Empty></div> : <ul>{defn.relationship_types.map((r) => (
          <li key={r.name} className="px-3 py-2 border-b border-line/60 last:border-0">
            <div className="flex justify-between"><span className="font-mono text-cyan-atlas/90">{r.name}</span>
              <span className="text-[10.5px] text-fg-faint">{r.directed ? "directed" : "undirected"} · {r.temporal ? "temporal" : "atemporal"}</span></div>
            <div className="text-[11.5px] text-fg-dim mt-0.5">{r.source_types.join(" | ")} → {r.target_types.join(" | ")}</div>
          </li>))}</ul>}
      </Panel>

      <div className="col-span-12"><NotImplemented title="Sources & ingestion pipeline" spec={{
        phase: 2, summary: "Connectors, schema detection, normalisation, validation, quality scoring and provenance for CSV, JSON, XML, PDF, REST and database sources.",
        capabilities: ["Active ingestion jobs with records processed / rejected and throughput", "Per-source status and reliability prior", "Schema detection & field normalisation preview", "Per-record quality score and rejection log"],
        endpoints: ["POST /sources · GET /sources", "POST /ingest/jobs · GET /ingest/jobs/{id}", "GET /ingest/jobs/{id}/errors", "POST /ingest/detect-schema"], dependsOn: ["ingestion_job / raw_record tables (schema ready)"] }} /></div>
    </div>
  );
}
