"""Field comparators. Each returns an integer agreement *level* (0 = strongest disagreement) or None when either
side is missing (missing data carries no evidence either way — it is excluded from the weight, not penalised)."""

from __future__ import annotations

from collections.abc import Callable

from atlas.resolution.records import LOCATION, ORG, PERSON, Rec, haversine_km
from atlas.textutil import jaccard, jaro_winkler, levenshtein, token_set_similarity

Comparator = Callable[[Rec, Rec], int | None]


def _level_name_sim(sim: float) -> int:
    return 4 if sim >= 0.995 else 3 if sim >= 0.93 else 2 if sim >= 0.85 else 1 if sim >= 0.75 else 0


def person_name(a: Rec, b: Rec) -> int | None:
    if not a.surname or not b.surname:
        return None
    sur = jaro_winkler(a.surname, b.surname)
    if a.given and b.given:
        ga, gb = a.given[0], b.given[0]
        if ga == gb:
            giv = 1.0
        elif (len(ga) == 1 or len(gb) == 1) and ga[0] == gb[0]:
            giv = 0.9  # initial matches full name
        else:
            giv = jaro_winkler(ga, gb)
        sim = 0.6 * sur + 0.4 * giv
    else:
        sim = sur * 0.9  # one side lacks a given name: cannot reach "exact"
    # order-insensitive fallback handles swapped / mis-parsed "Last First" strings
    sim = max(
        sim, 0.97 * token_set_similarity(a.name_tokens, b.name_tokens) if a.name_tokens and b.name_tokens else 0.0
    )
    return _level_name_sim(sim)


def dob(a: Rec, b: Rec) -> int | None:
    if a.dob is None or b.dob is None:
        return None
    if a.dob == b.dob:
        return 3
    if (a.dob.year == b.dob.year and a.dob.month == b.dob.day and a.dob.day == b.dob.month) or levenshtein(
        a.dob.isoformat(), b.dob.isoformat()
    ) == 1:
        return 2  # day/month transposed or a single-character typo
    return 1 if a.dob.year == b.dob.year else 0


def _id_like(x: str | None, y: str | None) -> int | None:
    if not x or not y:
        return None
    return 2 if x == y else 1 if levenshtein(x, y) == 1 else 0


def national_id(a: Rec, b: Rec) -> int | None:
    return _id_like(a.nid, b.nid)


def reg_id(a: Rec, b: Rec) -> int | None:
    return _id_like(a.reg, b.reg)


def email(a: Rec, b: Rec) -> int | None:
    if not a.email or not b.email:
        return None
    if a.email == b.email:
        return 2
    return 1 if a.email.split("@")[0] == b.email.split("@")[0] else 0


def phone(a: Rec, b: Rec) -> int | None:
    if not a.phone or not b.phone:
        return None
    x, y = a.phone[-8:], b.phone[-8:]
    return 2 if x == y else 1 if len(x) == len(y) and levenshtein(x, y) == 1 else 0


def address(a: Rec, b: Rec) -> int | None:
    if not a.addr or not b.addr:
        return None
    j = jaccard(a.addr, b.addr)
    na = next((t for t in a.addr if t.isdigit()), None)
    nb = next((t for t in b.addr if t.isdigit()), None)
    if j >= 0.8 and na == nb:
        return 3
    if j >= 0.6:
        return 2
    return 1 if j >= 0.3 else 0


def org_name(a: Rec, b: Rec) -> int | None:
    if not a.name_norm or not b.name_norm:
        return None
    if a.name_norm == b.name_norm:
        return 4
    jw = jaro_winkler(a.name_norm, b.name_norm)
    ts = token_set_similarity(a.name_tokens, b.name_tokens)
    return _level_name_sim(max(jw, ts * 0.98))


def country(a: Rec, b: Rec) -> int | None:
    if not a.country or not b.country:
        return None
    return int(a.country.upper() == b.country.upper())


def sector(a: Rec, b: Rec) -> int | None:
    if not a.sector or not b.sector:
        return None
    return int(a.sector == b.sector)


def generic_name(a: Rec, b: Rec) -> int | None:
    if not a.name_norm or not b.name_norm:
        return None
    return _level_name_sim(
        max(jaro_winkler(a.name_norm, b.name_norm), 0.98 * token_set_similarity(a.name_tokens, b.name_tokens))
    )


def geo(a: Rec, b: Rec) -> int | None:
    d = haversine_km(a, b)
    if d is None:
        return None
    return 3 if d < 0.3 else 2 if d < 2 else 1 if d < 10 else 0


# field name -> (comparator, level labels from 0..K-1)
FieldSpec = tuple[str, Comparator, tuple[str, ...]]
_NAME_LEVELS = ("different", "weak similarity", "similar", "very similar", "identical")
_ID_LEVELS = ("different", "one-character difference", "identical")

SPECS: dict[str, list[FieldSpec]] = {
    PERSON: [
        ("name", person_name, _NAME_LEVELS),
        ("date_of_birth", dob, ("different", "same year only", "transposed/typo", "identical")),
        ("national_id", national_id, _ID_LEVELS),
        ("email", email, ("different", "same local part", "identical")),
        ("phone", phone, _ID_LEVELS),
        ("address", address, ("different", "weak overlap", "strong overlap", "same number & street")),
    ],
    ORG: [
        ("name", org_name, _NAME_LEVELS),
        ("registration_id", reg_id, _ID_LEVELS),
        ("address", address, ("different", "weak overlap", "strong overlap", "same number & street")),
        ("country", country, ("different", "same")),
        ("sector", sector, ("different", "same")),
    ],
    LOCATION: [
        ("name", generic_name, _NAME_LEVELS),
        ("distance", geo, ("> 10 km", "< 10 km", "< 2 km", "< 300 m")),
        ("address", address, ("different", "weak overlap", "strong overlap", "same number & street")),
        ("country", country, ("different", "same")),
    ],
}
