# ATLAS — Major engineering risks

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | **Scope vs. honesty** — the brief is years of work; shipping decorative placeholders would violate its own rules | Credibility | Phased delivery; `PROJECT_STATUS.md` lists every feature as Done/Partial/Not started; unbuilt screens show explicit "Not implemented" panels; no fabricated metrics |
| R2 | **Graph scale in browser** (100k relationships) | UI freeze | Server-side neighbourhood expansion, depth caps, cluster aggregation, Canvas/WebGL rendering, level-of-detail |
| R3 | **Entity-resolution O(n²) & false merges** | Wrong conclusions | Multi-pass blocking; thresholds with a review band; reversible merges; ground-truth precision/recall tracked |
| R4 | **Confidence mis-calibration** | Misleading analysts | Only computed confidences; reliability diagrams/ECE/Brier on labelled synthetic data; explanations stored with every score |
| R5 | **Bitemporal query complexity/perf** | Slow or wrong historical views | Append-only model + partial indexes + property tests for as-of semantics |
| R6 | **Synthetic data realism & bias** — models trained on generator quirks look better than they are | Over-claimed performance | Document the generator as the benchmark's limit; noise/duplicate injection parameterised; hold-out seeds; report as *synthetic* results only |
| R7 | **Agent fabrication** | Fake evidence | Deterministic agents, evidence-id gate, tool registry; LLM only behind planner port |
| R8 | **Operational weight** (6 datastores) | Hard to run/test | Ports + in-memory adapters; compose profiles; Postgres-only degraded mode; real health probes show NOT_CONFIGURED honestly |
| R9 | **Security of upload/parsing** (XML bombs, PDF exploits, SSRF in REST ingest) | RCE/DoS | `defusedxml`, size/time limits, PDF text extraction only (no execution), REST ingest allow-list & no private-IP targets |
| R10 | **Simulation misread as prediction** | Harmful decisions | `simulated=true` in every payload, mandatory UI banner, no real-world entity linkage in synthetic networks |
| R11 | **Dual-use / surveillance concerns** | Ethical | Synthetic/public data only; no covert collection; audit log; approval gates; documented non-goals |
| R12 | **Dependency/ML install weight** (PyTorch) | Image size, slow CI | PyTorch isolated in optional extra `[ml]`; sklearn/NetworkX core; torch only for autoencoder challenger model |
