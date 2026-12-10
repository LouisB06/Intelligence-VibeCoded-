import { NotImplemented, type PlannedSpec } from "../components/NotImplemented";

const SPECS: Record<string, { title: string; spec: PlannedSpec }> = {
  search: { title: "Intelligence Search", spec: { phase: 2, summary: "Full-text, entity and semantic search across indexed information with source inspection.",
    capabilities: ["Full-text (OpenSearch, SQL fallback)", "Entity search with fuzzy matching", "Semantic search (local LSA encoder, labelled as such)", "Filters by type, source, time"], endpoints: ["GET /search?q=&mode=fulltext|entity|semantic"], dependsOn: ["ingested documents"] } },
};

export function Planned({ id }: { id: keyof typeof SPECS }) {
  const s = SPECS[id]!;
  return <div><h1 className="text-[18px] mb-3">{s.title}</h1><NotImplemented title={s.title} spec={s.spec} /></div>;
}
