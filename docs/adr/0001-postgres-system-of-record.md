# ADR-0001: PostgreSQL is the system of record; Neo4j and OpenSearch are projections

**Status:** accepted

## Context
The brief lists PostgreSQL, Neo4j and OpenSearch. Using all three as sources of truth creates
dual-write consistency problems and makes audit/provenance guarantees hard.

## Decision
All facts, evidence, audit and bitemporal history live in PostgreSQL. Neo4j (graph traversal) and
OpenSearch (full-text) are populated by idempotent *projectors* reading from PostgreSQL
(`outbox` table → worker). Projections can be dropped and rebuilt.

## Alternatives
* **Neo4j primary** – excellent traversal, weak at constraints, audit hash chains, and bitemporal queries by SQL.
* **Dual write** – partial-failure inconsistency.

## Consequences
+ Single transactional truth; simple backup/restore; hermetic tests (NetworkX engine implements the same `GraphStore` port).
− Deep traversals on Postgres alone are slower; mitigated by Neo4j projection and in-memory NetworkX snapshots for analytics.
