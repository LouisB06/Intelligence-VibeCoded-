# Directory structure

```
.
├── README.md  PROJECT_STATUS.md  docker-compose.yml  .env.example  Makefile
├── docs/                    ARCHITECTURE, DATABASE_SCHEMA, ONTOLOGY, API_CONTRACTS, RISKS, ROADMAP, adr/
├── backend/
│   ├── pyproject.toml  Dockerfile  alembic.ini
│   ├── migrations/          Alembic env + versions
│   ├── src/atlas/
│   │   ├── core/            config, logging, errors, ids, clock
│   │   ├── db/              base, models, session
│   │   ├── ontology/        types, registry, validation, default ontology
│   │   ├── security/        passwords, jwt, rbac, rate limit, audit chain
│   │   ├── observability/   metrics, probes
│   │   ├── api/             app factory, deps, routers/, schemas
│   │   └── (ingest, synth, resolution, graph, anomaly, reasoning, agents, sim, reporting — later phases)
│   └── tests/{unit,integration}/
├── frontend/
│   ├── package.json  vite.config.ts  tailwind.config.ts  Dockerfile
│   └── src/{app,components,screens,stores,lib,styles}
└── infra/                   postgres init, nginx conf
```
