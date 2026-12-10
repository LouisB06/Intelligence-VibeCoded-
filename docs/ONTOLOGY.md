# ATLAS — Ontology v1.1.0

Machine-readable form: `backend/src/atlas/ontology/default_ontology.py` (validated by tests).
Ontology versions are immutable snapshots; changes create a new semver version with changelog.
Compatibility rule: *adding* optional properties/types = minor; *removing/renaming/tightening* = major.

## Entity types
| Type | Required properties | Optional properties |
|---|---|---|
| Person | name | aliases[], date_of_birth, nationality, national_id, email, phone, address |
| Organisation | name | aliases[], org_kind, country, founded, address, registration_id |
| Company | name | aliases[], registration_id, jurisdiction, sector, incorporated, status, address |
| Location | name | location_kind, latitude, longitude, country, region, address, postcode |
| Asset | name | asset_kind, identifier, value_estimate, currency |
| Event | name | event_kind, occurred_at, description |
| Document | title | doc_kind, published_at, language, content_hash |
| Infrastructure | name | infra_kind, capacity, latitude, longitude, operator, criticality |
| Transaction | amount, currency | occurred_at, reference, channel |
| Supplier | name | aliases[], sector, registration_id, lead_time_days, country, address |

All types additionally carry system fields (origin, epistemic_status, dataset, provenance).
`Company` and `Supplier` are subtypes of `Organisation` for relationship-domain purposes.

## Relationship types
| Type | Allowed source → target | Directed | Temporal |
|---|---|---|---|
| OWNS | Person/Organisation/Company → Company/Asset/Infrastructure/Organisation | yes | yes |
| DIRECTS | Person → Organisation/Company | yes | yes |
| EMPLOYS | Organisation/Company → Person | yes | yes |
| LOCATED_AT | any → Location | yes | yes |
| ASSOCIATED_WITH | any → any | no | yes |
| SUPPLIES | Supplier/Company/Organisation → Organisation/Company/Infrastructure | yes | yes |
| REFERENCES | Document → any | yes | no (doc date) |
| PARTICIPATED_IN | Person/Organisation/Company/Supplier → Event | yes | yes |
| CONNECTED_TO | Infrastructure/Location/Asset → same | no | yes |

**Relationship properties (all types):** `valid_from`, `valid_to`, `recorded_at`, `source`,
`confidence` (0–1, only with `confidence_method`), `epistemic_status`, `evidence[]`, plus
type-specific: OWNS `share_pct`; SUPPLIES `commodity`, `volume`; EMPLOYS `title`; TRANSACTION
participation is modelled by `Transaction` entity with `PARTICIPATED_IN`-style edges (payer/payee roles).

## Validation rules
1. Entity `entity_type` ∈ active ontology; required properties present; property types/format checked (JSON-Schema draft 2020-12 generated per type).
2. Relationship endpoints' types must satisfy domain/range.
3. `valid_to ≥ valid_from` when both present.
4. `confidence` ∈ [0,1] and requires `confidence_method` ≠ null; `VERIFIED` requires evidence.
5. Unknown properties are allowed under `attributes.x_*` only (extension namespace) — others rejected.

## Changelog
* **1.1.0 (minor)** — `Supplier` gained optional `address` (supplier master data carries addresses and entity resolution uses them);
  `ASSOCIATED_WITH` gained optional `role` (hub-director and associate feeds carry a role). Both additions are optional, so no
  existing data is invalidated.
* 1.0.0 — initial ontology.
