# ATLAS — Roadmap

| Phase | Scope | Exit criteria |
|---|---|---|
| **1** Foundations | Repo, architecture docs, backend (config, logging, errors, DB schema+migration, ontology, auth/RBAC/audit/rate-limit, health probes), frontend shell (routing, design system, live health), Docker | tests green; app boots; compose config valid |
| **2** Data & ER | Seeded synthetic generator (+ground truth), ingest (CSV/JSON/XML/PDF/REST/DB), schema detection, quality score, provenance, ER (blocking, comparators, F-S EM), review UI, Data Ops screen | ER P/R measured on ground truth; ingest of 100k+ rows benchmarked |
| **3** Graph | Bitemporal graph store (NetworkX + Neo4j adapter), neighbour expansion, as-of reconstruction, diff, clusters, graph explorer UI, map screen | as-of property tests; UI expands/filters/diffs |
| **4** Discovery & Reasoning (✅ quick pass: SCC, robust-z, round-trip, IsolationForest, Beta source reliability, log-odds belief; ⬜ LOF, Louvain, change-point, calibration) | IF, LOF, robust-z, Louvain, degree, link-surprise, change-point; Bayesian combination, source reliability, calibration; Discovery Centre | every anomaly has full schema; calibration report |
| **5** Investigations (✅ quick pass: 7 deterministic agents, evidence gate, two-person approval, workspace UI; ⬜ notes, LLM planner port, SSE) | Agents, orchestrator, tool permissions, evidence gate, approvals, workspace UI | end-to-end investigation with insufficient-evidence path |
| **6** Sim, Reports, Observatory (✅ quick pass: Monte Carlo + DES + SPOF + OAT sensitivity, deterministic hash-stamped reports, agent/model observability; ⬜ Sobol, report sign-off, network editor) | MC, DES, dependency, sensitivity; reports; observatory metrics | reproducible report hash; simulation banner |
| **7** Harden (✅ quick pass: graph traversal batching found by benchmark, API latency benchmark, e2e workflow test; ⬜ browser e2e, Docker build, load test, hubs/no-path optimisation) | Benchmarks, profiling, optimisation, e2e tests, polish | published benchmark numbers |

Technical debt is tracked per-phase in `PROJECT_STATUS.md`.
