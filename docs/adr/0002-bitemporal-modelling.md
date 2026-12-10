# ADR-0002: Bitemporal modelling via append-only versioned facts

**Status:** accepted

Relationships and attribute assertions are immutable rows with `valid_from/valid_to` (world time)
and `recorded_at/superseded_at` (system time). Corrections supersede, never update. See
ARCHITECTURE §5.

**Rejected:** SCD-2 (single time axis can't answer "what did we know then"); Postgres `tstzrange`
exclusion constraints as the only mechanism (kept optional as an index optimisation; SQLite tests need plain columns).

**Trade-off:** table growth and join complexity; mitigated by partial indexes on
`superseded_at IS NULL` for "current belief" queries.
