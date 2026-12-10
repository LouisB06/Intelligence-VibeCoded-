from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.ontology import (
    DEFAULT_ONTOLOGY,
    Ontology,
    OntologyValidator,
    classify_change,
    ontology_hash,
)
from atlas.ontology.models import EntityTypeDef, PropertyDef, RelationshipTypeDef
from atlas.ontology.validation import check_version_bump

V = OntologyValidator(DEFAULT_ONTOLOGY)


def codes(issues):  # type: ignore[no-untyped-def]
    return {i.code for i in issues}


def test_default_ontology_matches_spec() -> None:
    assert {e.name for e in DEFAULT_ONTOLOGY.entity_types} == {
        "Person",
        "Organisation",
        "Company",
        "Location",
        "Asset",
        "Event",
        "Document",
        "Infrastructure",
        "Transaction",
        "Supplier",
    }
    assert {r.name for r in DEFAULT_ONTOLOGY.relationship_types} == {
        "OWNS",
        "DIRECTS",
        "EMPLOYS",
        "LOCATED_AT",
        "ASSOCIATED_WITH",
        "SUPPLIES",
        "REFERENCES",
        "PARTICIPATED_IN",
        "CONNECTED_TO",
    }


def test_valid_person() -> None:
    assert not V.validate_entity(
        "Person", {"name": "Ada Lovelace", "date_of_birth": "1815-12-10", "aliases": ["A. Lovelace"]}
    )


def test_missing_required_and_unknown_property() -> None:
    issues = V.validate_entity("Person", {"nickname": "x"})
    assert codes(issues) == {"missing_property", "unknown_property"}


def test_extension_namespace_allowed() -> None:
    assert not V.validate_entity("Person", {"name": "A", "x_custom_flag": True})


def test_type_and_bounds() -> None:
    issues = V.validate_entity("Location", {"name": "X", "latitude": 123, "longitude": "east"})
    assert {"invalid_maximum", "invalid_type"} <= codes(issues)


def test_bad_date_pattern() -> None:
    assert "invalid_pattern" in codes(V.validate_entity("Person", {"name": "A", "date_of_birth": "10/12/1815"}))


def test_unknown_entity_type() -> None:
    assert codes(V.validate_entity("Spaceship", {})) == {"unknown_entity_type"}


def test_subtype_satisfies_domain_and_range() -> None:
    # Company is a subtype of Organisation: Person OWNS Company is allowed
    assert not V.validate_relationship("OWNS", "Person", "Company")
    assert not V.validate_relationship("SUPPLIES", "Supplier", "Company")


def test_domain_and_range_violations() -> None:
    assert "domain_violation" in codes(V.validate_relationship("DIRECTS", "Location", "Company"))
    assert "range_violation" in codes(V.validate_relationship("EMPLOYS", "Company", "Location"))


def test_interval_and_temporal_rules() -> None:
    a, b = datetime(2020, 1, 1, tzinfo=UTC), datetime(2019, 1, 1, tzinfo=UTC)
    assert "invalid_interval" in codes(V.validate_relationship("OWNS", "Person", "Company", valid_from=a, valid_to=b))
    assert "not_temporal" in codes(V.validate_relationship("REFERENCES", "Document", "Person", valid_from=a))


def test_confidence_requires_method_and_range() -> None:
    assert "confidence_unexplained" in codes(V.validate_relationship("OWNS", "Person", "Company", confidence=0.7))
    assert "confidence_range" in codes(
        V.validate_relationship("OWNS", "Person", "Company", confidence=1.4, confidence_method="m")
    )
    assert not V.validate_relationship("OWNS", "Person", "Company", confidence=0.7, confidence_method="bayes-v1")


def test_verified_requires_evidence() -> None:
    assert "verified_requires_evidence" in codes(
        V.validate_relationship("OWNS", "Person", "Company", epistemic_status="VERIFIED")
    )
    assert not V.validate_relationship("OWNS", "Person", "Company", epistemic_status="VERIFIED", evidence_count=1)


def test_relationship_property_validation() -> None:
    assert "invalid_maximum" in codes(
        V.validate_relationship("OWNS", "Person", "Company", properties={"share_pct": 150})
    )
    assert "unknown_property" in codes(V.validate_relationship("OWNS", "Person", "Company", properties={"foo": 1}))


# ---- ontology integrity & versioning
def _with(**kw):  # type: ignore[no-untyped-def]
    base = DEFAULT_ONTOLOGY.model_dump()
    base.update(kw)
    return Ontology.model_validate(base)


def test_integrity_rejects_dangling_types() -> None:
    bad = RelationshipTypeDef(name="X", source_types=("Ghost",), target_types=("Person",))
    with pytest.raises(ValueError, match="unknown entity type"):
        _with(relationship_types=(*DEFAULT_ONTOLOGY.relationship_types, bad))


def test_integrity_rejects_bad_semver_and_cycles() -> None:
    with pytest.raises(ValueError, match="semver"):
        _with(version="1.0")
    a = EntityTypeDef(name="Aa", parent="Bb")
    b = EntityTypeDef(name="Bb", parent="Aa")
    with pytest.raises(ValueError, match="cyclic"):
        _with(entity_types=(*DEFAULT_ONTOLOGY.entity_types, a, b))


def test_classify_additive_is_minor() -> None:
    new = _with(
        version="1.1.0",
        entity_types=(
            *DEFAULT_ONTOLOGY.entity_types,
            EntityTypeDef(name="Vessel", properties=(PropertyDef(name="name", required=True),)),
        ),
    )
    assert classify_change(DEFAULT_ONTOLOGY, new)[0] == "minor"
    assert not check_version_bump(DEFAULT_ONTOLOGY, new)


def test_classify_removal_is_major_and_minor_bump_rejected() -> None:
    new = _with(
        version="1.1.0",
        entity_types=tuple(e for e in DEFAULT_ONTOLOGY.entity_types if e.name != "Supplier"),
        relationship_types=tuple(r for r in DEFAULT_ONTOLOGY.relationship_types if r.name != "SUPPLIES"),
    )
    level, reasons = classify_change(DEFAULT_ONTOLOGY, new)
    assert level == "major" and any("Supplier" in r for r in reasons)
    assert "insufficient_version_bump" in codes(check_version_bump(DEFAULT_ONTOLOGY, new))


def test_new_required_property_is_major() -> None:
    people = tuple(
        e.model_copy(update={"properties": (*e.properties, PropertyDef(name="clearance", required=True))})
        if e.name == "Person"
        else e
        for e in DEFAULT_ONTOLOGY.entity_types
    )
    assert classify_change(DEFAULT_ONTOLOGY, _with(version="2.0.0", entity_types=people))[0] == "major"


def test_version_must_increase() -> None:
    assert "version_not_increasing" in codes(check_version_bump(DEFAULT_ONTOLOGY, _with(version="1.0.0")))


def test_hash_ignores_metadata_but_not_structure() -> None:
    assert ontology_hash(DEFAULT_ONTOLOGY) == ontology_hash(_with(version="1.0.1", changelog="x"))
    assert ontology_hash(DEFAULT_ONTOLOGY) != ontology_hash(
        _with(
            entity_types=DEFAULT_ONTOLOGY.entity_types[:-1],
            relationship_types=tuple(r for r in DEFAULT_ONTOLOGY.relationship_types if r.name not in ("SUPPLIES",)),
        )
    )
