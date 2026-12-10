# ADR-0004: Deterministic, tool-driven agents; LLM optional

**Status:** accepted

The seven specialist agents are deterministic programs over a permissioned tool registry. An LLM
may later be plugged in behind a `Planner` port to propose task graphs or draft prose, but it
cannot call tools directly, cannot create evidence, and all its claims pass the evidence gate.
This makes investigations reproducible, testable and auditable, and removes the main fabrication
vector. **Consequence:** less "open-ended" behaviour; accepted deliberately.
