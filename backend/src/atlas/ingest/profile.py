"""Schema detection: infer column types/quality and propose an ontology mapping."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from atlas.ingest.parsers import ParsedRow
from atlas.ontology.models import Ontology
from atlas.textutil import parse_date

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^[+()\d][\d\s().-]{6,}$")
_ISO_DT = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")

# property -> column-name hints (lower-cased, punctuation removed)
SYNONYMS: dict[str, tuple[str, ...]] = {
    "name": ("name", "fullname", "legalname", "suppliername", "title", "organisation", "company"),
    "date_of_birth": ("dob", "birthdate", "dateofbirth", "born"),
    "nationality": ("nationality", "citizenship"),
    "national_id": ("nationalid", "nid", "ssn", "passport", "idnumber"),
    "email": ("email", "emailaddress", "mail"),
    "phone": ("phone", "mobile", "tel", "telephone"),
    "address": ("address", "homeaddress", "registeredaddress", "street"),
    "registration_id": ("registrationid", "regno", "companynumber", "registrationnumber"),
    "country": ("country", "jurisdiction", "countrycode"),
    "sector": ("sector", "industry"),
    "latitude": ("lat", "latitude"),
    "longitude": ("lon", "lng", "long", "longitude"),
    "postcode": ("postcode", "zip", "zipcode", "postalcode"),
    "occurred_at": ("occurredat", "eventdate", "timestamp"),
    "amount": ("amount", "value", "sum"),
    "currency": ("currency", "ccy"),
    "capacity": ("capacity",),
    "incorporated": ("incorporated", "founded", "incorporationdate"),
}


def _key(col: str) -> str:
    return re.sub(r"[^a-z0-9]", "", col.lower())


def infer_type(values: list[Any]) -> str:
    vals = [str(v).strip() for v in values if v is not None and str(v).strip() != ""]
    if not vals:
        return "empty"

    def frac(pred) -> float:  # type: ignore[no-untyped-def]
        return sum(1 for v in vals if pred(v)) / len(vals)

    if frac(lambda v: re.fullmatch(r"-?\d+", v) is not None) > 0.95:
        return "integer"
    if frac(lambda v: re.fullmatch(r"-?\d+([.,]\d+)?", v) is not None) > 0.95:
        return "number"
    if frac(lambda v: v.lower() in ("true", "false", "yes", "no")) > 0.95:
        return "boolean"
    if frac(lambda v: _EMAIL.match(v) is not None) > 0.9:
        return "email"
    if frac(lambda v: _ISO_DT.match(v) is not None) > 0.9:
        return "datetime"
    if frac(lambda v: parse_date(v) is not None) > 0.9:
        return "date"
    if frac(lambda v: _PHONE.match(v) is not None) > 0.9:
        return "phone"
    return "string"


def detect_schema(rows: list[ParsedRow], ontology: Ontology) -> dict[str, Any]:
    good = [r.data for r in rows if r.error is None]
    cols: list[str] = []
    for d in good:
        for k in d:
            if k not in cols:
                cols.append(k)
    profile: list[dict[str, Any]] = []
    for c in cols:
        vals = [d.get(c) for d in good]
        present = [v for v in vals if v is not None and str(v).strip() != ""]
        profile.append(
            {
                "column": c,
                "type": infer_type(vals),
                "null_rate": round(1 - len(present) / len(vals), 4) if vals else 1.0,
                "distinct": len({str(v) for v in present}),
                "examples": [str(v)[:60] for v in dict.fromkeys(present)][:3],
                "unique_ratio": round(len({str(v) for v in present}) / len(present), 3) if present else 0.0,
            }
        )
    # id candidate: fully populated, highest uniqueness, name hints
    id_candidates = sorted(
        (p for p in profile if p["null_rate"] == 0 and p["unique_ratio"] > 0.98),
        key=lambda p: (not re.search(r"id$|^id|ref|key", _key(p["column"])), p["column"]),
    )
    suggestions: list[dict[str, Any]] = []
    for e in ontology.entity_types:
        props = {p.name for p in e.properties}
        mapped: dict[str, str] = {}
        for prop in props:
            for p in profile:
                if _key(p["column"]) in SYNONYMS.get(prop, (prop.replace("_", ""),)) or _key(
                    p["column"]
                ) == prop.replace("_", ""):
                    mapped.setdefault(prop, p["column"])
        required = {p.name for p in e.properties if p.required}
        score = len(mapped) / max(1, len(props)) + (0.5 if required <= set(mapped) else 0)
        if mapped:
            suggestions.append(
                {
                    "entity_type": e.name,
                    "fields": mapped,
                    "covers_required": required <= set(mapped),
                    "score": round(score, 3),
                }
            )
    suggestions.sort(key=lambda s: -s["score"])
    rel_cols = {_key(p["column"]) for p in profile}
    looks_relational = {"sourceref", "targetref"} <= rel_cols or {"relationshiptype", "reltype"} & rel_cols
    fp = hashlib.sha256(
        "|".join(f"{p['column']}:{p['type']}" for p in sorted(profile, key=lambda p: p["column"])).encode()
    ).hexdigest()
    return {
        "rows_sampled": len(good),
        "rows_with_errors": len(rows) - len(good),
        "columns": profile,
        "id_candidates": [p["column"] for p in id_candidates[:3]],
        "suggested_kind": "relationship" if looks_relational else "entity",
        "entity_type_suggestions": suggestions[:3],
        "fingerprint": fp,
    }


def schema_fingerprint(rows: list[ParsedRow]) -> str:
    cols = sorted({k for r in rows if r.error is None for k in r.data})
    return hashlib.sha256("|".join(cols).encode()).hexdigest()
