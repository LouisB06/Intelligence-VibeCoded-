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
