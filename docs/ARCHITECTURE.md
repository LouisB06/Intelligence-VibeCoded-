# ATLAS — Architecture

**ATLAS** — Autonomous Temporal & Linked Analysis System.
*"Understand the connections others miss."*

> Status of this document: design baseline (Phase 1). Sections marked **[planned]** describe
> intended behaviour that is not yet implemented. `PROJECT_STATUS.md` is the source of truth for
> what actually works.

## 1. Guiding principles

1. **Epistemic honesty is a data-model feature, not a UI label.** Every fact, relationship and
   conclusion carries an *epistemic status* (`VERIFIED`, `INFERRED`, `HYPOTHESIS`, `UNKNOWN`) and
   an *origin* (`SOURCE`, `SYNTHETIC`, `SIMULATED`). These are columns, enforced by constraints,
   rendered everywhere.
2. **Provenance is mandatory.** No record exists without a `source_id`, `ingestion_job_id` and
   `ingested_at`. Derived facts reference the evidence rows that support them.
3. **Bitemporal by default.** Facts have *valid time* (when true in the world) and *transaction
   time* (when ATLAS learned / retracted it). Nothing is updated in place; facts are superseded.
4. **No silent merges.** Entity resolution proposes; analysts dispose. Merges are reversible
   (they are links in a `merge_decision` table, never destructive row rewrites).
5. **No invented confidence.** A confidence number is only ever the output of a documented
   computation (Bayesian update / Fellegi–Sunter weights / calibrated model) and ships with its
   derivation. Calibration is measured against labelled synthetic ground truth.
6. **Replaceable components behind ports.** Each external system (graph DB, search, queue, cache)
   sits behind a Python `Protocol`. A Postgres-only deployment must run (degraded) without
   Neo4j/OpenSearch/Kafka — this is also what makes the unit/integration tests hermetic.
7. **Humans approve consequential actions.** Agents act only through a permissioned tool
   registry; anything with side effects or externally visible conclusions passes an approval gate.

## 2. System context

```
                    ┌──────────────────────────── Browser (React/TS) ────────────────────────────┐
                    │ Command Centre · Map · Graph · Investigation · Search · Discovery · Sim ·  │
                    │ Data Ops · Observatory                    (Zustand, D3, MapLibre, Three.js) │
                    └───────────────▲─────────────────────────────────────────▲──────────────────┘
                              REST /api/v1                               SSE /api/v1/stream
                    ┌───────────────┴─────────────────────────────────────────┴──────────────────┐
                    │                        FastAPI  (atlas.api)                                 │
                    │  authn (JWT) · RBAC · dataset/investigation ACL · rate limit · audit · SSE  │
                    ├─────────────────────────────────────────────────────────────────────────────┤
                    │                      Domain services (atlas.*)                              │
                    │ ontology │ ingest │ resolution │ graph │ anomaly │ reasoning │ agents │ sim │
                    │ reporting │ observability                                                   │
                    └───┬──────────┬───────────┬────────────┬───────────┬──────────┬──────────────┘
                        │          │           │            │           │          │
                  PostgreSQL     Neo4j     OpenSearch      Redis      Kafka     object store
                 (system of     (graph     (full-text/   (cache,     (event    (raw files:
                  record)     projection)   semantic)   rate-limit,  backbone,  local FS /
                                                          pub/sub)   optional)   S3-compatible)
```

**PostgreSQL is the system of record.** Neo4j and OpenSearch are *rebuildable projections*; losing
them loses no information (see ADR-0001). Redis is ephemeral. Kafka is an optional transport
(ADR-0003).

## 3. Components

| Package | Responsibility | Pure-Python testable? |
|---|---|---|
| `atlas.core` | settings, structured logging, errors, clock, IDs | yes |
| `atlas.db` | SQLAlchemy models, sessions, Alembic migrations | needs DB (SQLite in tests where feasible; Postgres in CI) |
| `atlas.ontology` | entity/relationship type registry, JSON-Schema validation, versioning | yes |
| `atlas.ingest` | parsers (CSV/JSON/XML/PDF/REST/DB), schema detection, normalisation, validation, quality score, provenance | yes |
| `atlas.synth` | seeded synthetic world generator, ground-truth labels | yes |
| `atlas.resolution` | blocking, comparators, Fellegi–Sunter (EM), candidate scoring, explanations, review queue | yes |
| `atlas.graph` | bitemporal graph store port, NetworkX engine, Neo4j adapter, analytics, as-of reconstruction | yes (NetworkX) |
| `atlas.anomaly` | IsolationForest, LOF, robust-z, community detection, degree, link-surprise, change-point | yes |
| `atlas.reasoning` | Bayesian evidence combination, source reliability, calibration (reliability diagrams, Brier, ECE), uncertainty propagation | yes |
| `atlas.agents` | orchestrator, DAG scheduler, tool registry + permissions, evidence gate, approval checkpoints | yes (deterministic agents; LLM optional) |
| `atlas.sim` | Monte Carlo, discrete-event simulation, dependency analysis, sensitivity | yes |
| `atlas.reporting` | report assembly, content-hash reproducibility | yes |
| `atlas.observability` | metrics registry, health checks, profiling harness, benchmarks | yes |
| `atlas.api` | FastAPI routers, DTOs, dependencies (auth, RBAC, rate-limit) | yes (TestClient) |

Dependency rule (enforced by an import-linter test **[planned]**): `api → services → ports`;
domain packages never import `api`; adapters (`neo4j`, `opensearch`, `kafka`) are imported only
from composition root `atlas.api.deps` / `atlas.core.container`.

## 4. Key decisions

Documented as ADRs in `docs/adr/`:

| ADR | Decision | Alternatives rejected |
|---|---|---|
| 0001 | Postgres = system of record; Neo4j/OpenSearch = projections | Neo4j as primary (weak relational integrity/audit); dual-write (consistency risk) |
| 0002 | Bitemporal modelling via append-only facts with 4 timestamps | SCD-2 (valid-time only); Postgres temporal extensions (not portable) |
| 0003 | Kafka optional behind `EventBus` port; default in-process/Redis streams | Kafka mandatory (heavy for single-node analyst deployments) |
| 0004 | Deterministic, tool-driven agents; LLM is an optional planner behind a port | LLM-driven free-form agents (unauditable, fabrication risk) |
| 0005 | Fellegi–Sunter with EM-estimated m/u probabilities for linkage | Black-box classifier only (no explanation), rule-only (no probabilities) |
| 0006 | Semantic search via local TF-IDF/LSA embeddings, pluggable encoder | Mandatory hosted embedding API (egress, cost, non-reproducible) |

## 5. Bitemporal model

Each relationship (and attribute assertion) is an immutable row with:

| Column | Meaning |
|---|---|
| `valid_from`, `valid_to` | when the fact held in the world (`valid_to NULL` = open-ended/unknown end) |
| `recorded_at` | when ATLAS learned the fact (transaction start) |
| `superseded_at` | when ATLAS stopped believing this version (`NULL` = current belief) |

*As-of query* `(valid_at=V, known_at=K)`:
`valid_from <= V AND (valid_to IS NULL OR valid_to > V) AND recorded_at <= K AND (superseded_at IS NULL OR superseded_at > K)`.

A correction never edits a row: it sets `superseded_at` on the old row and inserts a new one,
linking via `supersedes_id`. "What did we believe on 1 March about the state of the world on 1
January?" is a single parameterised query. Graph diff = set difference of two as-of snapshots.

## 6. Epistemic model

| Field | Values | Rule |
|---|---|---|
| `epistemic_status` | `VERIFIED` · `INFERRED` · `HYPOTHESIS` · `UNKNOWN` | `VERIFIED` requires ≥1 evidence row from a source with reliability ≥ policy threshold *or* analyst sign-off (recorded in audit log). `INFERRED` requires a `derivation` (method + inputs). `HYPOTHESIS` is analyst/agent-authored and carries no confidence unless computed. |
| `origin` | `SOURCE` · `SYNTHETIC` · `SIMULATED` | Everything produced by `atlas.synth` is `SYNTHETIC`; everything produced by `atlas.sim` is `SIMULATED` and can never be promoted to `VERIFIED`. |

"Unknown" is first-class: investigations list explicit *information gaps* and the evidence gate
returns `INSUFFICIENT_EVIDENCE` rather than a guess.

## 7. Entity resolution (design)

1. **Standardise** (case-fold, unicode NFKD, strip punctuation/legal suffixes, nickname map, address
   parse/normalise).
2. **Block** (multi-pass: phonetic(name)+year, identifier, postcode+initial) to avoid O(n²).
3. **Compare** field-wise: exact id, Jaro–Winkler, token-set, Levenshtein ratio, address token
   Jaccard + house-number match, date proximity.
4. **Score** with Fellegi–Sunter: per-field agreement levels with `m`/`u` probabilities estimated by
   EM on unlabelled pairs; match weight = Σ log₂(m/u); posterior via prior odds.
5. **Decide** with two thresholds: `≥ T_hi` → *proposed match* (still analyst-confirmed unless
   policy allows exact-identifier auto-link), `≤ T_lo` → non-match, between → **review queue**.
6. **Explain**: every candidate stores per-field comparison, level, weight contribution.
7. **Validate** against synthetic ground-truth duplicate labels (precision/recall, calibration).

## 8. Agent architecture (design)

* **Shared state**: `investigation` row + append-only `investigation_event` log + `evidence_item`s.
* **Tasks** form a DAG (`depends_on`); the orchestrator topologically schedules, with per-task
  retry policy (max attempts, backoff), timeout, and idempotency key.
* **Tools** are registered with a `required_permission` and a `side_effect` class
  (`READ`, `WRITE_INTERNAL`, `CONSEQUENTIAL`). Agents hold a capability set; calling a tool outside
  it raises `ToolPermissionError` (audited). `CONSEQUENTIAL` tools park the task in
  `AWAITING_APPROVAL`.
* **Evidence gate**: every claim emitted by an agent is `Claim(text, evidence_ids[], method)`.
  A claim with no resolvable evidence ids is rejected by the gate; evidence ids are validated to
  exist and to be scoped to the investigation's dataset ACL. This is how "no fabricated sources" is
  enforced mechanically.
* **No external actions**: the only network-capable tool is the *Research* tool which reads from
  already-ingested datasets and analyst-configured, allow-listed public REST sources.

## 9. Simulation (design)

Synthetic supply-chain/infrastructure DAG (`origin=SIMULATED` for all outputs). Monte Carlo over
node failure probabilities and recovery-time distributions; a discrete-event engine
(`heapq` event queue) for propagation/recovery timelines; dependency analysis via NetworkX
(dominators, articulation points, reachability); one-at-a-time and Sobol-style sensitivity.
Every result object carries `simulated=true`, seed, parameter hash, and a banner string the UI
must render.

## 10. Security & governance

* **AuthN**: OAuth2 password flow → short-lived JWT (HS256 in dev, configurable RS256), Argon2/bcrypt hashes.
* **RBAC roles**: `admin`, `analyst`, `reviewer`, `viewer`. Permissions are strings
  (`dataset:read`, `entity:merge:approve`, …); roles map to sets.
* **Dataset ACL**: `dataset_permission(dataset_id, principal, level)`. Every query that touches
  records is filtered through the caller's readable dataset ids.
* **Investigation ACL**: `investigation_member(investigation_id, user_id, role)`.
* **Audit**: append-only `audit_log` with hash chaining (`prev_hash`, `hash`) so tampering is detectable.
* **Rate limiting**: Redis token bucket (in-memory fallback). **Input validation**: Pydantic v2
  models with `extra="forbid"`, size limits on uploads, content-type sniffing.
* **Out of scope by design**: covert collection, scraping non-consented sources, actions against
  external systems.

## 11. Observability

Structured JSON logs (`structlog`) with request id correlation; Prometheus-style in-process metrics
(counters, histograms) exposed at `/api/v1/observatory/metrics`; real service probes for Postgres,
Redis, Neo4j, OpenSearch, Kafka (`UP`/`DOWN`/`NOT_CONFIGURED` — never faked); job/queue depth read
from tables; model metrics (calibration, precision/recall) written by evaluation jobs and read back.

## 12. Deployment

`docker-compose.yml` profiles: `core` (postgres, redis, backend, frontend) and `full`
(+ neo4j, opensearch, kafka). Config via environment (`ATLAS_*`), `.env.example` provided.

## 13. Phase-1 scope boundary

Implemented in Phase 1: repo layout, settings/logging/errors, DB schema + migration, ontology
registry (types + validation + versioning), auth/RBAC/audit/rate-limit primitives, health/probe
endpoints, frontend shell with routing, design system, live system-health wiring, Docker.
Everything else is explicit **[planned]**; frontend screens for unbuilt modules render a clearly
labelled "Not implemented — Phase N" panel with the planned contract, not fake data.
