export type ServiceStatus = "UP" | "DOWN" | "NOT_CONFIGURED";
export interface ServiceProbe { name: string; status: ServiceStatus; latency_ms: number | null; detail: string; required: boolean }
export interface Me { id: string; username: string; role: string; permissions: string[] }
export interface Histogram { count: number; mean_ms: number; p50_ms: number; p95_ms: number; p99_ms: number; buckets_le_ms: Record<string, number> }
export interface Metrics { counters: Record<string, number>; histograms: Record<string, Histogram> }
export interface Queues {
  ingestion_jobs_queued: number; ingestion_jobs_running: number; ingestion_jobs_failed: number;
  agent_tasks_awaiting_approval: number; agent_tasks_failed: number; outbox_unprocessed: number;
}
export interface AuditItem { id: number; ts: string; actor: string | null; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; request_id: string | null; hash: string }
export interface AuditVerify { ok: boolean; entries_checked: number; first_bad_id: number | null; reason: string | null }
export interface PropertyDef { name: string; type: string; required: boolean; description: string; minimum: number | null; maximum: number | null }
export interface EntityTypeDef { name: string; description: string; parent: string | null; properties: PropertyDef[] }
export interface RelationshipTypeDef { name: string; description: string; source_types: string[]; target_types: string[]; directed: boolean; temporal: boolean; properties: PropertyDef[] }
export interface OntologyDoc {
  version: string; is_active: boolean; content_hash: string; created_at: string; changelog: string;
  definition: { entity_types: EntityTypeDef[]; relationship_types: RelationshipTypeDef[] };
}
export type Epistemic = "VERIFIED" | "INFERRED" | "HYPOTHESIS" | "UNKNOWN";
export type Origin = "SOURCE" | "SYNTHETIC" | "SIMULATED";

export interface Job {
  id: string; status: "QUEUED" | "RUNNING" | "SUCCEEDED" | "FAILED" | "CANCELLED"; source: string | null; dataset: string | null; dataset_id: string;
  records_total: number; records_accepted: number; records_rejected: number; records_duplicate: number;
  quality_score: number | null; started_at: string | null; finished_at: string | null; duration_s: number | null;
  throughput_rps: number | null; error_summary: string | null; created_at: string;
}
export interface Dataset { id: string; name: string; origin: Origin; classification: string; description: string }
export interface EntityRef { id: string; type: string; name: string; attributes: Record<string, unknown>; origin: Origin; epistemic_status: Epistemic; dataset_id: string }
export interface Candidate {
  id: string; status: "PENDING" | "CONFIRMED" | "REJECTED" | "DEFERRED"; posterior: number; score: number; model_version: string;
  a: EntityRef | null; b: EntityRef | null; summary?: string; explanation?: Explanation; decision_note: string | null;
}
export interface ExplField { field: string; a: string | null; b: string | null; level: number | null; label: string; m: number | null; u: number | null; weight_log2: number; effect: string }
export interface Explanation { summary: string; fields: ExplField[]; caveats: string[]; prior: number; total_weight_log2: number; model_version: string }
export interface ErRun { id: string; status: string; dataset_id: string; created_at: string; summary: { families: Record<string, { records: number; candidate_pairs: number; persisted: { created: number }; evaluation_vs_synthetic_truth?: { thresholds: { threshold: number; precision: number; recall_vs_all_true_pairs: number }[] } }> } | null; error: string | null }
export interface SchemaDetection {
  format: string; sampled_rows: number; id_candidates: string[];
  columns: { column: string; type: string; null_rate: number; examples: string[] }[];
  entity_type_suggestions: { entity_type: string; fields: Record<string, string>; covers_required: boolean; score: number }[];
}

export interface GNode { id: string; type: string; name: string; origin: Origin; epistemic_status: Epistemic; dataset_id: string; depth?: number }
export interface GEdge {
  id: string; type: string; source: string | GNode; target: string | GNode; valid_from: string | null; valid_to: string | null; recorded_at: string;
  superseded_at: string | null; confidence: number | null; confidence_method: string | null; epistemic_status: Epistemic; origin: Origin;
  properties: Record<string, unknown>; supersedes_id?: string | null; current?: boolean;
}
export interface Subgraph { nodes: GNode[]; edges: GEdge[]; truncated: boolean }
export interface Hub { id: string; name: string; type: string; origin: Origin; degree: number }
export interface GeoFeature { type: "Feature"; geometry: { type: "Point"; coordinates: [number, number] }; properties: { id: string; name: string; origin: Origin; country: string | null } }

export interface Anomaly {
  id: string; method: string; severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"; status: string; explanation: string;
  entities: { id: string; name: string }[]; n_entities: number; observations: Record<string, unknown>[]; detected_at: string;
  origin: Origin; reviewed_by: string | null; note: string | null; confidence: number | null; confidence_method: string | null;
}
export interface DetectorEval { metric: string; planted: number; found: number; recall: number; flagged: number; flagged_touching_planted: number; precision: number }

export interface InvTask { id: string; agent: string; tool: string; status: string; depends_on: string[]; attempts: number; requires_approval: boolean; approved_by: string | null; error: string | null; result: Record<string, unknown> | null }
export interface InvDetail { id: string; title: string; objective: string; status: string; created_by: string; dataset_scope: string[]; tasks: InvTask[] }
export interface InvFindings {
  claims: { text: string; method: string; epistemic: string; evidence_ids: string[]; agent: string }[];
  rejected: { reason: string; text: string }[];
  summary: { outcome: string; information_gaps: string[]; statement: string; accepted_claims: number; rejected_claims: number } | null;
  hypotheses: { id: string; statement: string; status: string }[];
}
export interface InvEvidence { id: string; kind: string; excerpt: string; created_by: string | null }

export interface SimNodeRes { id: string; name: string; unavailable: number; unavailable_ci95: [number, number]; baseline_unavailable: number; is_sink: boolean }
export interface SimResults {
  simulated: true; banner: string; seed: number; trials: number; sinks: number; nodes_total: number;
  delivery_fraction: { baseline_mean: number; scenario_mean: number; delta_mean: number; delta_ci95: [number, number]; scenario_p5_p50_p95: number[]; ci_method: string };
  node_unavailability: SimNodeRes[];
  restoration_days: { trials: number; share_with_any_sink_down_at_start: number; median_given_down: number; p90_given_down: number; model: string };
  single_points_of_failure: { id: string; name: string; sinks_lost: number; of_sinks: number }[];
  sensitivity_one_at_a_time: { id: string; name: string; p_fail_from: number; p_fail_to: number; delivery_change: number }[];
  assumptions: string[];
}
export interface SimScenario { id: string; name: string; seed: number; nodes: number; banner: string; disruptions: { node_id: string; p_fail: number }[]; network?: { nodes: { id: string; name: string; p_fail: number; recovery_days: number }[] } }
