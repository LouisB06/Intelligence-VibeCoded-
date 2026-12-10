"""Schema validation, compatibility classification and hashing for ontologies."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from jsonschema import Draft202012Validator

from atlas.ontology.models import Ontology, PropertyDef

EXTENSION_PREFIX = "x_"
EPISTEMIC = {"VERIFIED", "INFERRED", "HYPOTHESIS", "UNKNOWN"}

_DATE = r"^\d{4}-\d{2}-\d{2}$"
_DATETIME = r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$"


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


def _prop_schema(p: PropertyDef) -> dict[str, Any]:
    s: dict[str, Any]
    match p.type:
        case "string":
            s = {"type": "string", "minLength": 1}
        case "number":
            s = {"type": "number"}
        case "integer":
            s = {"type": "integer"}
        case "boolean":
            s = {"type": "boolean"}
        case "date":
            s = {"type": "string", "pattern": _DATE}
        case "datetime":
            s = {"type": "string", "pattern": _DATETIME}
        case "string_list":
            s = {"type": "array", "items": {"type": "string", "minLength": 1}}
    if p.minimum is not None:
        s["minimum"] = p.minimum
    if p.maximum is not None:
        s["maximum"] = p.maximum
    if p.description:
        s["description"] = p.description
    return s


def ontology_hash(o: Ontology) -> str:
    """Stable content hash (version string and changelog excluded: they are metadata)."""
    body = o.model_dump(mode="json", exclude={"version", "changelog"})
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class OntologyValidator:
    """Validates entities and relationships against one immutable ontology version."""

    def __init__(self, ontology: Ontology) -> None:
        self.ontology = ontology
        self._schemas: dict[str, Draft202012Validator] = {}
        self._raw: dict[str, dict[str, Any]] = {}
        for e in ontology.entity_types:
            schema = {
                "type": "object",
                "properties": {p.name: _prop_schema(p) for p in e.properties},
                "required": e.required,
                "patternProperties": {f"^{EXTENSION_PREFIX}": {}},
                "additionalProperties": False,
            }
            self._raw[e.name] = schema
            self._schemas[e.name] = Draft202012Validator(schema)

    def json_schema(self, entity_type: str) -> dict[str, Any]:
        return self._raw[entity_type]

    def validate_entity(self, entity_type: str, properties: dict[str, Any]) -> list[ValidationIssue]:
        v = self._schemas.get(entity_type)
        if v is None:
            return [ValidationIssue("unknown_entity_type", "entity_type", f"unknown entity type {entity_type!r}")]
        issues: list[ValidationIssue] = []
        for err in sorted(v.iter_errors(properties), key=lambda e: list(e.absolute_path)):
            path = ".".join(str(p) for p in err.absolute_path) or "$"
            if err.validator == "required":
                issues.append(ValidationIssue("missing_property", path, err.message))
            elif err.validator == "additionalProperties":
                issues.append(
                    ValidationIssue(
                        "unknown_property",
                        path,
                        f"{err.message} (custom properties must be prefixed {EXTENSION_PREFIX!r})",
                    )
                )
            else:
                issues.append(ValidationIssue(f"invalid_{err.validator}", path, err.message))
        return issues

    def validate_relationship(
        self,
        rel_type: str,
        source_type: str,
        target_type: str,
        *,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        confidence: float | None = None,
        confidence_method: str | None = None,
        epistemic_status: str = "UNKNOWN",
        evidence_count: int = 0,
        properties: dict[str, Any] | None = None,
    ) -> list[ValidationIssue]:
        o = self.ontology
        r = o.relationship_type(rel_type)
        if r is None:
            return [ValidationIssue("unknown_relationship_type", "rel_type", f"unknown relationship type {rel_type!r}")]
        issues: list[ValidationIssue] = []

        def _fits(actual: str, allowed: tuple[str, ...]) -> bool:
            if o.entity_type(actual) is None:
                return False
            return "*" in allowed or any(a in allowed for a in o.ancestors(actual))

        if o.entity_type(source_type) is None:
            issues.append(ValidationIssue("unknown_entity_type", "source_type", f"unknown entity type {source_type!r}"))
        elif not _fits(source_type, r.source_types):
            issues.append(
                ValidationIssue(
                    "domain_violation",
                    "source_type",
                    f"{rel_type} cannot start at {source_type}; allowed: {', '.join(r.source_types)}",
                )
            )
        if o.entity_type(target_type) is None:
            issues.append(ValidationIssue("unknown_entity_type", "target_type", f"unknown entity type {target_type!r}"))
        elif not _fits(target_type, r.target_types):
            issues.append(
                ValidationIssue(
                    "range_violation",
                    "target_type",
                    f"{rel_type} cannot end at {target_type}; allowed: {', '.join(r.target_types)}",
                )
            )

        if valid_from and valid_to and valid_to < valid_from:
            issues.append(ValidationIssue("invalid_interval", "valid_to", "valid_to precedes valid_from"))
        if not r.temporal and (valid_from or valid_to):
            issues.append(ValidationIssue("not_temporal", "valid_from", f"{rel_type} is not a temporal relationship"))
        if confidence is not None:
            if not 0.0 <= confidence <= 1.0:
                issues.append(ValidationIssue("confidence_range", "confidence", "confidence must be within [0, 1]"))
            if not confidence_method:
                issues.append(
                    ValidationIssue(
                        "confidence_unexplained",
                        "confidence_method",
                        "a confidence value requires the method that computed it",
                    )
                )
        if epistemic_status not in EPISTEMIC:
            issues.append(ValidationIssue("invalid_status", "epistemic_status", f"must be one of {sorted(EPISTEMIC)}"))
        if epistemic_status == "VERIFIED" and evidence_count < 1:
            issues.append(
                ValidationIssue(
                    "verified_requires_evidence",
                    "evidence",
                    "VERIFIED relationships require at least one supporting evidence item",
                )
            )

        declared = {p.name: p for p in r.properties}
        for k, val in (properties or {}).items():
            if k.startswith(EXTENSION_PREFIX):
                continue
            p = declared.get(k)
            if p is None:
                issues.append(
                    ValidationIssue("unknown_property", f"properties.{k}", f"{k!r} not defined for {rel_type}")
                )
                continue
            sub = Draft202012Validator(_prop_schema(p))
            issues.extend(
                ValidationIssue(f"invalid_{e.validator}", f"properties.{k}", e.message) for e in sub.iter_errors(val)
            )
        return issues


def _semver(v: str) -> tuple[int, int, int]:
    a, b, c = v.split(".")
    return int(a), int(b), int(c)


def classify_change(old: Ontology, new: Ontology) -> tuple[str, list[str]]:
    """Return (required bump, reasons) for old -> new.

    major: anything that can invalidate existing data (removal, rename, new required property,
           type change, tighter bounds, narrower relationship domain/range).
    minor: additive (new type, new optional property, wider domain/range).
    patch: metadata only.
    """
    major: list[str] = []
    minor: list[str] = []
    for oe in old.entity_types:
        ne = new.entity_type(oe.name)
        if ne is None:
            major.append(f"entity type {oe.name} removed")
            continue
        if oe.parent != ne.parent:
            major.append(f"entity type {oe.name}: parent changed")
        oprops = {p.name: p for p in oe.properties}
        nprops = {p.name: p for p in ne.properties}
        for n, op in oprops.items():
            np_ = nprops.get(n)
            if np_ is None:
                major.append(f"{oe.name}.{n} removed")
                continue
            if np_.type != op.type:
                major.append(f"{oe.name}.{n}: type {op.type} -> {np_.type}")
            if np_.required and not op.required:
                major.append(f"{oe.name}.{n} became required")
            if (np_.minimum is not None and (op.minimum is None or np_.minimum > op.minimum)) or (
                np_.maximum is not None and (op.maximum is None or np_.maximum < op.maximum)
            ):
                major.append(f"{oe.name}.{n}: bounds tightened")
        for n, np_ in nprops.items():
            if n not in oprops:
                (major if np_.required else minor).append(
                    f"{oe.name}.{n} added ({'required' if np_.required else 'optional'})"
                )
    for ne in new.entity_types:
        if old.entity_type(ne.name) is None:
            minor.append(f"entity type {ne.name} added")
    for orl in old.relationship_types:
        nrl = new.relationship_type(orl.name)
        if nrl is None:
            major.append(f"relationship {orl.name} removed")
            continue
        if orl.directed != nrl.directed:
            major.append(f"relationship {orl.name}: directedness changed")
        for label, o_set, n_set in (
            ("source", orl.source_types, nrl.source_types),
            ("target", orl.target_types, nrl.target_types),
        ):
            if "*" in n_set and "*" not in o_set:
                minor.append(f"{orl.name}: {label} types widened to any")
            elif "*" in o_set and "*" not in n_set or not set(o_set) <= set(n_set):
                major.append(f"{orl.name}: {label} types narrowed")
            elif set(n_set) > set(o_set):
                minor.append(f"{orl.name}: {label} types widened")
    for nrl in new.relationship_types:
        if old.relationship_type(nrl.name) is None:
            minor.append(f"relationship {nrl.name} added")
    if major:
        return "major", major
    if minor:
        return "minor", minor
    return "patch", []


def check_version_bump(old: Ontology, new: Ontology) -> list[ValidationIssue]:
    """Ensure ``new.version`` is a strictly greater version and honours the required bump."""
    issues: list[ValidationIssue] = []
    ov, nv = _semver(old.version), _semver(new.version)
    if nv <= ov:
        return [
            ValidationIssue("version_not_increasing", "version", f"{new.version} must be greater than {old.version}")
        ]
    needed, reasons = classify_change(old, new)
    actual = "major" if nv[0] > ov[0] else "minor" if nv[1] > ov[1] else "patch"
    rank = {"patch": 0, "minor": 1, "major": 2}
    if rank[actual] < rank[needed]:
        issues.append(
            ValidationIssue(
                "insufficient_version_bump",
                "version",
                f"changes require a {needed} bump ({'; '.join(reasons)}), got {actual}",
            )
        )
    return issues
