# ADR-0006: Local, reproducible semantic search

**Status:** accepted

Default encoder: TF-IDF → truncated SVD (LSA) via scikit-learn: deterministic, offline, no data
egress. Encoder is behind a `TextEncoder` port so a sentence-transformer or hosted model can be
swapped in. UI labels semantic results with the encoder name so analysts know what "semantic"
means in the running system.
