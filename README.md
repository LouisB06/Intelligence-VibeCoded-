# ATLAS — Autonomous Temporal & Linked Analysis System

> *Understand the connections others miss.*

ATLAS is an intelligence-analysis platform for fusing heterogeneous data into a **bitemporal knowledge graph**,
resolving duplicate identities, surfacing anomalies, running supervised investigations and simulating scenarios —
with provenance and epistemic status (`VERIFIED` / `INFERRED` / `HYPOTHESIS` / `UNKNOWN`) on everything.
It uses **public and synthetic data only**; all synthetic/simulated content is labelled as such.

**Current state: Phase 1 of 7 (foundations) is complete.** See [`PROJECT_STATUS.md`](PROJECT_STATUS.md) for exactly what
works, what is stubbed and what is not started. Unbuilt screens say so on-screen and show no placeholder data.

## Documentation
| Doc | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System design, principles, bitemporal & epistemic model, ER/agent/simulation designs |
| [`docs/DATABASE_SCHEMA.md`](docs/DATABASE_SCHEMA.md) | PostgreSQL schema (implemented in `backend/src/atlas/db/models.py`) |
| [`docs/ONTOLOGY.md`](docs/ONTOLOGY.md) | Entity & relationship types, validation and versioning rules |
| [`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md) | REST contracts (✅ implemented / ⏳ planned) |
| [`docs/RISKS.md`](docs/RISKS.md) · [`docs/ROADMAP.md`](docs/ROADMAP.md) · [`docs/DIRECTORY_STRUCTURE.md`](docs/DIRECTORY_STRUCTURE.md) | Risks, phases, layout |
| [`docs/adr/`](docs/adr) | Architecture decision records with alternatives considered |

## Quick start (Docker)
```bash
cp .env.example .env        # then edit secrets
docker compose up --build   # core: postgres, redis, backend, frontend
# UI  http://localhost:8080   API docs  http://localhost:8000/api/docs
# sign in as "admin" with ATLAS_BOOTSTRAP_ADMIN_PASSWORD from .env
docker compose --profile full up   # also neo4j, opensearch, kafka (health-probed only in Phase 1)
```

## Local development
```bash
# backend (Python ≥ 3.11)
cd backend && python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
ATLAS_BOOTSTRAP_ADMIN_PASSWORD=dev-pass-123 alembic upgrade head
ATLAS_BOOTSTRAP_ADMIN_PASSWORD=dev-pass-123 uvicorn atlas.api.app:app_factory --factory --reload
python -m pytest                      # SQLite, hermetic
ATLAS_TEST_DATABASE_URL=postgresql+psycopg://user@host/db python -m pytest   # real PostgreSQL
ruff check src tests && mypy          # lint + strict typing

# frontend (Node ≥ 20) — proxies /api to :8000
cd frontend && npm install && npm run dev
npm test && npm run build
```
Default `ATLAS_DATABASE_URL` is a local SQLite file for development; production uses PostgreSQL. In
`ATLAS_ENV=production` the server refuses to start with the default JWT secret.

## Layout
`backend/` FastAPI + SQLAlchemy + Alembic · `frontend/` React/TS/Vite/Tailwind/Zustand/D3 · `docs/` design · `docker-compose.yml`

## Safety & scope
No covert collection, no surveillance of real individuals, no autonomous actions against external systems.
Consequential actions require human approval (enforced mechanically from Phase 5). Simulations are never real-world predictions.
