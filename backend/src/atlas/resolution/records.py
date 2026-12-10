"""Standardised, comparison-ready view of an entity."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from atlas.textutil import (
    canonical_given_name,
    fold,
    normalise_address,
    normalise_org_name,
    parse_person_name,
    tokens,
)

PERSON = "person"
ORG = "org"
LOCATION = "location"
# Events are intentionally absent: their candidate sets are ~pure (blocked on identical titles) with too few fields for
# unsupervised Fellegi–Sunter to identify the classes (measured: EM collapses). See PROJECT_STATUS.md.
FAMILY = {"Person": PERSON, "Organisation": ORG, "Company": ORG, "Supplier": ORG, "Location": LOCATION}
TITLES = {"dr", "mr", "mrs", "ms", "miss", "prof", "sir", "mx"}


@dataclass
class Rec:
    id: str
    etype: str
    family: str
    name: str  # as stored
    given: list[str] = field(default_factory=list)
    surname: str = ""
    name_norm: str = ""  # family-specific normalised full name
    name_tokens: list[str] = field(default_factory=list)
    dob: date | None = None
    nid: str | None = None
    email: str | None = None
    phone: str | None = None  # digits only
    addr: list[str] = field(default_factory=list)
    reg: str | None = None
    country: str | None = None
    sector: str | None = None
    lat: float | None = None
    lon: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def _date(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def to_rec(entity_id: str, etype: str, name: str, attrs: dict[str, Any]) -> Rec | None:
    fam = FAMILY.get(etype)
    if fam is None:
        return None
    r = Rec(id=entity_id, etype=etype, family=fam, name=name, raw=attrs)
    if fam == PERSON:
        toks = [t for t in tokens(name) if t not in TITLES]
        clean = " ".join(toks)
        if "," in name:  # keep "Last, First" ordering information when parsing
            given, sur = parse_person_name(name)
        else:
            given, sur = parse_person_name(clean)
        r.given = [canonical_given_name(g) for g in given if g]
        r.surname = sur
        r.name_tokens = sorted([*r.given, *tokens(sur)])
        r.name_norm = " ".join([*r.given, sur]).strip()
        r.dob = _date(attrs.get("date_of_birth"))
        r.nid = fold(str(attrs["national_id"])).replace(" ", "") if attrs.get("national_id") else None
        r.email = fold(str(attrs["email"])) if attrs.get("email") else None
        digits = "".join(c for c in str(attrs.get("phone") or "") if c.isdigit())
        r.phone = digits if len(digits) >= 7 else None
        r.country = attrs.get("nationality")
    elif fam == ORG:
        r.name_norm = normalise_org_name(name)
        r.name_tokens = r.name_norm.split()
        r.reg = fold(str(attrs["registration_id"])).replace(" ", "") if attrs.get("registration_id") else None
        r.country = attrs.get("country") or attrs.get("jurisdiction")
        r.sector = attrs.get("sector")
    elif fam == LOCATION:
        r.name_norm = " ".join(tokens(name))
        r.name_tokens = r.name_norm.split()
        r.country = attrs.get("country")
        r.lat, r.lon = attrs.get("latitude"), attrs.get("longitude")
    if attrs.get("address"):
        r.addr = normalise_address(str(attrs["address"]))
    if attrs.get("postcode"):
        r.addr = [*r.addr, *tokens(str(attrs["postcode"]))]
    return r


def haversine_km(a: Rec, b: Rec) -> float | None:
    if None in (a.lat, a.lon, b.lat, b.lon):
        return None
    p1, p2 = math.radians(a.lat), math.radians(b.lat)  # type: ignore[arg-type]
    dphi, dl = p2 - p1, math.radians(b.lon - a.lon)  # type: ignore[operator]
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))
