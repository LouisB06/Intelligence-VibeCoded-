# ADR-0003: Kafka behind an `EventBus` port, optional

**Status:** accepted

Kafka is appropriate for multi-producer high-throughput ingest, but is heavy for a single-node
deployment. `EventBus` has `InProcessBus` (default, tests), `RedisStreamsBus`, and `KafkaBus`
(compose profile `full`). Topics: `atlas.ingest.records`, `atlas.graph.changes`,
`atlas.alerts`. Delivery is at-least-once; consumers are idempotent (keyed by record hash).
Kafka is used "where appropriate" — i.e. only for the ingest and projector fan-out paths.
