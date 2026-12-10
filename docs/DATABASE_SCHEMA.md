# ATLAS — Database schema (PostgreSQL, system of record)

Implemented in `backend/src/atlas/db/models.py`, migration `backend/migrations/versions/0001_initial.py`.
Types shown are logical; Postgres uses `uuid`, `jsonb`, `timestamptz`; the SQLite test dialect
falls back to `CHAR(32)`, `JSON`, `DATETIME`.

## Provenance & governance
| Table | Key columns | Notes |
|---|---|---|
| `app_user` | id, username (uniq), email, password_hash, role, is_active | role ∈ admin/analyst/reviewer/viewer |
| `dataset` | id, name (uniq), description, origin (SOURCE/SYNTHETIC/SIMULATED), classification | unit of access control |
| `dataset_permission` | dataset_id, user_id, level (READ/WRITE/ADMIN) | PK(dataset_id,user_id) |
| `data_source` | id, name, kind (CSV/JSON/XML/PDF/REST/DB/SYNTHETIC), uri, config jsonb, reliability_alpha, reliability_beta | Beta(α,β) prior over source reliability (Module G) |
| `ingestion_job` | id, source_id, dataset_id, status, started_at, finished_at, records_total/accepted/rejected, quality_score, error_summary, schema_fingerprint | |
| `ingestion_error` | id, job_id, row_ref, code, message, raw_excerpt | rejected-record log |
| `raw_record` | id, job_id, source_id, ingested_at, content_hash (uniq per source), payload jsonb, normalized jsonb, quality_score | **every record keeps source + ingest timestamp**; payload never mutated |
| `audit_log` | id (bigserial), ts, actor_id, action, target_type, target_id, detail jsonb, request_id, prev_hash, hash | hash-chained, append-only |

## Ontology
| Table | Key columns |
|---|---|
| `ontology_version` | id, version (semver, uniq), created_at, created_by, is_active, changelog, definition jsonb (full snapshot), content_hash |
| `ontology_entity_type` / `ontology_relationship_type` | **not tables** — types live in the versioned `definition` snapshot so a historical version is reproducible byte-for-byte. |

## Entities & facts (bitemporal)
| Table | Key columns | Notes |
|---|---|---|
| `entity` | id, entity_type, canonical_name, attributes jsonb, dataset_id, origin, epistemic_status, created_at, ontology_version_id, merged_into_id (nullable) | `merged_into_id` = soft merge pointer |
| `entity_mention` | id, entity_id, raw_record_id, name_as_written, attributes jsonb, extraction_method, confidence | links entity ⇄ raw evidence |
| `relationship` | id, rel_type, source_entity_id, target_entity_id, properties jsonb, **valid_from, valid_to, recorded_at, superseded_at, supersedes_id**, confidence, confidence_method, epistemic_status, origin, source_id, dataset_id | bitemporal, immutable |
| `evidence` | id, kind (RECORD/DOCUMENT/OBSERVATION/DERIVATION/ANALYST), raw_record_id, excerpt, source_id, reliability, created_at, created_by | |
| `relationship_evidence` | relationship_id, evidence_id, supports (bool), weight | `supports=false` = contradicting |
| `event` | id, event_type, occurred_at (valid time), recorded_at, location_entity_id, description, origin, dataset_id, attributes jsonb | |
| `document` | id, title, text, source_id, dataset_id, published_at, ingested_at, origin, content_hash | indexed in OpenSearch |

## Entity resolution
| Table | Key columns |
|---|---|
| `er_candidate` | id, entity_a_id, entity_b_id, score (log2 weight), posterior, status (PENDING/CONFIRMED/REJECTED/DEFERRED), model_version, explanation jsonb, created_at, decided_by, decided_at, decision_note |
| `er_merge` | id, survivor_id, merged_id, candidate_id, created_at, created_by, reverted_at |

## Anomalies
`anomaly`: id, method, severity (LOW..CRITICAL), confidence, confidence_method, explanation, entities jsonb, observations jsonb, detected_at, status (NEW/INVESTIGATING/DISMISSED/ESCALATED), reviewed_by, note, origin.

## Investigations & agents
| Table | Notes |
|---|---|
| `investigation` | id, title, objective, status, created_by, created_at, dataset_scope jsonb |
| `investigation_member` | investigation_id, user_id, role |
| `investigation_task` | id, investigation_id, agent, tool, params jsonb, status, depends_on jsonb, attempts, max_attempts, requires_approval, approved_by, result jsonb, error |
| `investigation_event` | id, investigation_id, ts, kind, actor, payload jsonb (append-only timeline) |
| `hypothesis` | id, investigation_id, statement, status, supporting/contradicting evidence via `hypothesis_evidence` |
| `note` | id, investigation_id, author_id, body, created_at |
| `report` | id, investigation_id, generated_at, content jsonb, content_hash, inputs_hash, generator_version |

## Simulation & ML
`simulation_scenario` (id, name, network jsonb, disruptions jsonb, seed, created_by), `simulation_run` (id, scenario_id, results jsonb, simulated=true, params_hash, started_at, duration_ms), `model_evaluation` (id, model, version, metric, value, dataset, computed_at, detail jsonb), `outbox` (id, topic, payload jsonb, created_at, processed_at) for projections.

## Indexes (essentials)
* `relationship(source_entity_id)`, `relationship(target_entity_id)`, partial `WHERE superseded_at IS NULL`.
* `relationship(rel_type, valid_from)`; `entity(entity_type)`, GIN on `entity.attributes`.
* `raw_record(source_id, content_hash)` unique; `audit_log(ts)`; `er_candidate(status, score DESC)`.
