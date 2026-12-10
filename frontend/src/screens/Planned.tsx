import { NotImplemented, type PlannedSpec } from "../components/NotImplemented";

const SPECS: Record<string, { title: string; spec: PlannedSpec }> = {
  map: { title: "Global Intelligence Map", spec: { phase: 3, summary: "Full-screen MapLibre environment for entity locations, infrastructure layers, event markers and relationship overlays.",
    capabilities: ["Entity & infrastructure layers with geographic clustering", "Event markers with temporal filter (valid time vs. recorded time)", "Relationship overlays", "All synthetic content labelled SYNTHETIC"], endpoints: ["GET /graph/neighbors/{id}", "GET /entities?bbox="], dependsOn: ["synthetic dataset (Phase 2)", "maplibre-gl (added when used)"] } },
  graph: { title: "Entity Graph Explorer", spec: { phase: 3, summary: "Interactive bitemporal knowledge graph: expand, filter, search, cluster, compare historical states and inspect evidence.",
    capabilities: ["Multi-hop expansion with depth caps", "Filter by relationship type and as-of time (valid_at / known_at)", "Evidence panel per relationship", "Cluster detection and graph diff between two states"], endpoints: ["GET /graph/neighbors/{id}?depth=&valid_at=&known_at=", "GET /graph/diff", "GET /graph/clusters"], dependsOn: ["relationship table (bitemporal schema ready)", "entity resolution (Phase 2)"] } },
  investigations: { title: "Investigation Workspace", spec: { phase: 5, summary: "Supervised multi-agent investigations with shared state, evidence requirements, hypotheses, timeline and approval checkpoints.",
    capabilities: ["Seven specialist agents over a permissioned tool registry", "Evidence gate: claims without resolvable evidence are rejected", "Explicit 'insufficient evidence' outcomes", "Human approval for consequential actions"], endpoints: ["POST /investigations", "POST /investigations/{id}/tasks/{t}/approve"], dependsOn: ["graph (Phase 3)", "reasoning (Phase 4)"] } },
  search: { title: "Intelligence Search", spec: { phase: 2, summary: "Full-text, entity and semantic search across indexed information with source inspection.",
    capabilities: ["Full-text (OpenSearch, SQL fallback)", "Entity search with fuzzy matching", "Semantic search (local LSA encoder, labelled as such)", "Filters by type, source, time"], endpoints: ["GET /search?q=&mode=fulltext|entity|semantic"], dependsOn: ["ingested documents"] } },
  discovery: { title: "Discovery Centre", spec: { phase: 4, summary: "Anomalies and discovered relationships with method, entities, observations, severity, confidence and explanation — investigate, dismiss or escalate.",
    capabilities: ["Isolation Forest, LOF, robust z-score, community & degree analysis, temporal change", "Confidence only from documented, calibrated computations", "Statistical anomaly ≠ wrongdoing: wording enforced in explanations"], endpoints: ["GET /anomalies", "POST /anomalies/{id}/action"], dependsOn: ["graph (Phase 3)"] } },
  simulation: { title: "Simulation Laboratory", spec: { phase: 6, summary: "Hypothetical disruptions on synthetic supply-chain and infrastructure networks (Monte Carlo, discrete-event, dependency, sensitivity).",
    capabilities: ["Scenario comparison with uncertainty ranges", "Every result flagged SIMULATED — never a real-world prediction", "Seeded and reproducible"], endpoints: ["POST /sim/scenarios/{id}/run", "POST /sim/compare"], dependsOn: ["synthetic networks (Phase 2)"] } },
};

export function Planned({ id }: { id: keyof typeof SPECS }) {
  const s = SPECS[id]!;
  return <div><h1 className="text-[18px] mb-3">{s.title}</h1><NotImplemented title={s.title} spec={s.spec} /></div>;
}
