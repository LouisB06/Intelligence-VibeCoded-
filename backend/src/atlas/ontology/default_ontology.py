"""ATLAS ontology v1.0.0 — mirrors docs/ONTOLOGY.md."""

from __future__ import annotations

from atlas.ontology.models import EntityTypeDef, Ontology, PropertyDef, RelationshipTypeDef

P = PropertyDef
_addr = P(name="address", type="string")
_aliases = P(name="aliases", type="string_list")
_lat = P(name="latitude", type="number", minimum=-90, maximum=90)
_lon = P(name="longitude", type="number", minimum=-180, maximum=180)

_ORG_LIKE = ("Organisation", "Company", "Supplier")

DEFAULT_ONTOLOGY = Ontology(
    version="1.1.0",
    changelog="1.1.0: Supplier gains optional address (needed for entity resolution). 1.0.0: initial 10 entity / 9 relationship types.",
    entity_types=(
        EntityTypeDef(
            name="Person",
            description="A natural person.",
            properties=(
                P(name="name", required=True),
                _aliases,
                P(name="date_of_birth", type="date"),
                P(name="nationality"),
                P(name="national_id"),
                P(name="email"),
                P(name="phone"),
                _addr,
            ),
        ),
        EntityTypeDef(
            name="Organisation",
            description="Any organised group (agency, NGO, firm).",
            properties=(
                P(name="name", required=True),
                _aliases,
                P(name="org_kind"),
                P(name="country"),
                P(name="founded", type="date"),
                _addr,
                P(name="registration_id"),
            ),
        ),
        EntityTypeDef(
            name="Company",
            parent="Organisation",
            description="A legally registered company.",
            properties=(
                P(name="name", required=True),
                _aliases,
                P(name="registration_id"),
                P(name="jurisdiction"),
                P(name="sector"),
                P(name="incorporated", type="date"),
                P(name="status"),
                _addr,
            ),
        ),
        EntityTypeDef(
            name="Location",
            description="A place.",
            properties=(
                P(name="name", required=True),
                P(name="location_kind"),
                _lat,
                _lon,
                P(name="country"),
                P(name="region"),
                _addr,
                P(name="postcode"),
            ),
        ),
        EntityTypeDef(
            name="Asset",
            description="A tangible or intangible asset.",
            properties=(
                P(name="name", required=True),
                P(name="asset_kind"),
                P(name="identifier"),
                P(name="value_estimate", type="number", minimum=0),
                P(name="currency"),
            ),
        ),
        EntityTypeDef(
            name="Event",
            description="Something that happened.",
            properties=(
                P(name="name", required=True),
                P(name="event_kind"),
                P(name="occurred_at", type="datetime"),
                P(name="description"),
            ),
        ),
        EntityTypeDef(
            name="Document",
            description="A document or report.",
            properties=(
                P(name="title", required=True),
                P(name="doc_kind"),
                P(name="published_at", type="datetime"),
                P(name="language"),
                P(name="content_hash"),
            ),
        ),
        EntityTypeDef(
            name="Infrastructure",
            description="Physical infrastructure node.",
            properties=(
                P(name="name", required=True),
                P(name="infra_kind"),
                P(name="capacity", type="number", minimum=0),
                _lat,
                _lon,
                P(name="operator"),
                P(name="criticality", type="integer", minimum=1, maximum=5),
            ),
        ),
        EntityTypeDef(
            name="Transaction",
            description="A financial or goods transaction.",
            properties=(
                P(name="amount", type="number", required=True),
                P(name="currency", required=True),
                P(name="occurred_at", type="datetime"),
                P(name="reference"),
                P(name="channel"),
            ),
        ),
        EntityTypeDef(
            name="Supplier",
            parent="Organisation",
            description="An organisation supplying goods or services.",
            properties=(
                P(name="name", required=True),
                _aliases,
                P(name="sector"),
                P(name="registration_id"),
                P(name="lead_time_days", type="number", minimum=0),
                P(name="country"),
                _addr,
            ),
        ),
    ),
    relationship_types=(
        RelationshipTypeDef(
            name="OWNS",
            description="Ownership (optionally partial).",
            source_types=("Person", "Organisation"),
            target_types=("Organisation", "Asset", "Infrastructure"),
            properties=(P(name="share_pct", type="number", minimum=0, maximum=100),),
        ),
        RelationshipTypeDef(
            name="DIRECTS", description="Directs / controls.", source_types=("Person",), target_types=("Organisation",)
        ),
        RelationshipTypeDef(
            name="EMPLOYS",
            description="Employment.",
            source_types=("Organisation",),
            target_types=("Person",),
            properties=(P(name="title"),),
        ),
        RelationshipTypeDef(
            name="LOCATED_AT", description="Physical location.", source_types=("*",), target_types=("Location",)
        ),
        RelationshipTypeDef(
            name="ASSOCIATED_WITH",
            description="Generic association (undirected).",
            source_types=("*",),
            target_types=("*",),
            directed=False,
            properties=(P(name="role"),),
        ),
        RelationshipTypeDef(
            name="SUPPLIES",
            description="Supply relationship.",
            source_types=("Organisation",),
            target_types=("Organisation", "Infrastructure"),
            properties=(P(name="commodity"), P(name="volume", type="number", minimum=0)),
        ),
        RelationshipTypeDef(
            name="REFERENCES",
            description="Document references an entity.",
            source_types=("Document",),
            target_types=("*",),
            temporal=False,
        ),
        RelationshipTypeDef(
            name="PARTICIPATED_IN",
            description="Participation in an event.",
            source_types=("Person", "Organisation"),
            target_types=("Event",),
            properties=(P(name="role"),),
        ),
        RelationshipTypeDef(
            name="CONNECTED_TO",
            description="Physical/logical connection (undirected).",
            source_types=("Infrastructure", "Location", "Asset"),
            target_types=("Infrastructure", "Location", "Asset"),
            directed=False,
        ),
    ),
)
assert set(_ORG_LIKE) <= {e.name for e in DEFAULT_ONTOLOGY.entity_types}
