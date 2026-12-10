# ATLAS — Project status

_Last updated: end of Phase 1._  Legend: ✅ done & tested · 🟡 partial · ⬜ not started

## Verification performed (Phase 1)
| Check | Result |
|---|---|
| Backend tests (`pytest`) | **49 passed** on SQLite **and** on a real PostgreSQL 16 instance |
| Backend `ruff check` / `mypy --strict` | clean (35 source files) |
| Alembic `upgrade → downgrade → upgrade` | verified on SQLite and PostgreSQL 16 |
| Frontend `tsc --noEmit`, `vitest` | clean, **15 passed** |
| `vite build` | succeeds (≈104 kB gzip JS) |
| Browser run (Playwright, API on PostgreSQL + Vite) | login → Command Centre / Observatory / Data Ops / planned screen render live data; **0 console errors** |
| `docker compose config` | valid (core and `full` profiles) |
| **Not verified** | Docker **images were not built/run** in this environment (no image build performed); only compose syntax was validated. Redis/Neo4j/OpenSearch/Kafka probes were only exercised in their `NOT_CONFIGURED` path. |

## Phase 1 — Foundations
| Item | Status | Notes |
|---|---|---|
| Architecture, schema, ontology, API contracts, risks, roadmap, 6 ADRs | ✅ | `docs/` |
| Backend config (`ATLAS_*`), structured JSON logging, RFC-7807 errors, request IDs | ✅ | prod refuses default JWT secret |
| DB schema: 31 tables incl. bitemporal `relationship`, provenance, ER, anomaly, investigation, simulation | ✅ | DB-level CHECKs: epistemic/origin vocab, valid-time order, confidence-needs-method, `simulation_run.simulated` must be true |
| Alembic migration `0001` | ✅ | |
| Ontology engine: 10 entity / 9 relationship types, subtype-aware domain/range, JSON-Schema property validation, `x_` extension namespace, semver versioning with automatic major/minor/patch classification, content hash | ✅ | versions immutable; publish via API |
| AuthN (bcrypt, JWT), RBAC (4 roles), per-IP rate limiting, login throttling | ✅ | Redis limiter implemented, **untested against a live Redis** |
| Tamper-evident hash-chained audit log + verify endpoint | ✅ | tamper detection unit-tested |
| Health probes (real, `NOT_CONFIGURED` is never reported as UP), metrics registry, queue-depth endpoint | ✅ | |
| Frontend shell: 9-screen nav, design system, live Command Centre / Observatory (D3 latency chart) / Data Ops ontology browser | ✅ | |
| Docker: backend/frontend Dockerfiles, compose with `full` profile | 🟡 | validated syntax only (see above) |
| Dataset-level & investigation-level **enforcement** | ⬜ | tables exist (`dataset_permission`, `investigation_member`); no code enforces them yet — **no dataset-scoped queries exist yet to protect** |
| Input upload limits / content sniffing | ⬜ | arrives with ingestion (Phase 2) |
| SSE / live push stream | ⬜ | UI polls the API every 5 s (real data, not push) |

## Phases 2–7
All ⬜ — see `docs/ROADMAP.md`. In particular **not implemented**: synthetic data generator, every ingestion format, entity resolution,
graph/Neo4j/OpenSearch/Kafka adapters, map, graph explorer, anomaly detection, probabilistic reasoning, agents, simulation, reports,
benchmarks. Their UI screens show an explicit "not implemented" panel; Command Centre feeds for them are intentionally empty.

## Deliberate deviations / decisions
* **Dependencies added when used.** `three`, `maplibre-gl`, PyTorch, scikit-learn, NetworkX, PyMC, neo4j/opensearch/kafka clients are declared as optional extras (backend) or omitted (frontend) until the phase that uses them — avoiding unused dependencies.
* **Ontology subtyping:** `Company` and `Supplier` are subtypes of `Organisation`, so e.g. `OWNS` targets `Organisation` and covers `Company`.
* Postgres is the system of record; Neo4j/OpenSearch are rebuildable projections (ADR-0001).

## Technical debt / known issues
1. Access token stored in `sessionStorage` (XSS trade-off); no refresh tokens, no token revocation list (revocation = disabling the user, checked per request).
2. Rate limiter keys on the socket peer IP; behind a reverse proxy it needs trusted `X-Forwarded-For` handling.
3. No user-management endpoints; the only way to create users is the bootstrap admin (+ direct DB).
4. Audit chain head selection uses `FOR UPDATE` (effective on PostgreSQL only); single-writer assumption on SQLite.
5. Ontology publish validates version bump vs. the *active* version only; existing entity data is not yet re-validated against a new major version (no entity data exists yet).
6. Frontend has no route-level code splitting yet and no e2e test suite (browser check was manual/scripted).
7. `datetime` ISO strings in API responses rely on FastAPI defaults (no explicit `Z` normalisation test).
8. Import-linter architectural-boundary test (from ARCHITECTURE §3) not yet written.

## Next: Phase 2 — synthetic data generator (seeded, ground-truth labelled), ingestion (CSV/JSON/XML/PDF/REST/DB), entity resolution (Fellegi–Sunter)
