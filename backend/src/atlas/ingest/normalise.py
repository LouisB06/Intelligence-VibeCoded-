"""Field normalisation, plausibility checks and data-quality scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from atlas.core.ids import utcnow
from atlas.ontology.models import EntityTypeDef, PropertyDef
from atlas.textutil import clean_text, parse_date

_NUM = re.compile(r"[^\d.,\-]")


@dataclass
class Normalised:
    props: dict[str, Any] = field(default_factory=dict)
    dropped: list[tuple[str, str]] = field(default_factory=list)  # (property, reason): value present but unusable
    checks: int = 0  # plausibility checks performed
    violations: int = 0


def parse_number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = _NUM.sub("", str(v))
    if not s or s in "-.,":
        return None
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".") if re.fullmatch(r"-?\d+,\d{1,2}", s) else s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_datetime(v: Any, day_first: bool = True) -> datetime | None:
    """Return an aware UTC datetime or None. Date-only values are midnight UTC."""
    s = str(v).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        d = parse_date(s, day_first=day_first)
        return datetime(d.year, d.month, d.day, tzinfo=UTC) if d else None


def normalise_props(raw: dict[str, Any], etype: EntityTypeDef, *, day_first: bool = True) -> Normalised:
    out = Normalised()
    defs: dict[str, PropertyDef] = {p.name: p for p in etype.properties}
    today = utcnow().date()
    for name, value in raw.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        p = defs.get(name)
        if p is None:  # extension (x_*) or unknown: keep as cleaned text; the validator decides
            out.props[name] = clean_text(str(value))
            continue
        v: Any = None
        match p.type:
            case "string":
                v = clean_text(str(value))
                if name in ("country", "nationality", "jurisdiction") and len(v) == 2:
                    v = v.upper()
                elif name == "email":
                    v = v.lower()
                elif name == "postcode":
                    v = v.upper()
            case "number" | "integer":
                num = parse_number(value)
                v = None if num is None else (int(num) if p.type == "integer" and num == int(num) else num)
            case "boolean":
                v = str(value).lower() in ("true", "yes", "1")
            case "date":
                d = parse_date(str(value), day_first=day_first)
                v = d.isoformat() if d else None
            case "datetime":
                dt = parse_datetime(value, day_first)
                v = dt.strftime("%Y-%m-%dT%H:%M:%S") if dt else None
            case "string_list":
                v = [clean_text(x) for x in re.split(r"[;|]", str(value)) if x.strip()] or None
        if v is None:
            out.dropped.append((name, "unparseable"))
            continue
        out.props[name] = v
        # plausibility
        if p.type == "date" and name in ("date_of_birth", "founded", "incorporated"):
            out.checks += 1
            d = date.fromisoformat(v)
            if d > today or (name == "date_of_birth" and d.year < 1900):
                out.violations += 1
                out.dropped.append((name, "implausible"))
                del out.props[name]
    return out


@dataclass(frozen=True)
class Quality:
    completeness: float
    validity: float
    plausibility: float

    @property
    def score(self) -> float:
        """0.5·completeness + 0.3·validity + 0.2·plausibility, each in [0,1].

        completeness = populated / mapped fields (measured against what the source schema promises, not the whole ontology)
        validity     = 1 − unusable values / values supplied
        plausibility = 1 − failed sanity checks / checks run (dates in range, etc.)
        """
        return round(0.5 * self.completeness + 0.3 * self.validity + 0.2 * self.plausibility, 4)

    def as_dict(self) -> dict[str, float]:
        return {
            "completeness": round(self.completeness, 4),
            "validity": round(self.validity, 4),
            "plausibility": round(self.plausibility, 4),
            "score": self.score,
        }


def score_quality(*, mapped: int, supplied: int, accepted: int, checks: int, violations: int) -> Quality:
    completeness = supplied / mapped if mapped else 1.0
    validity = accepted / supplied if supplied else 1.0
    plausibility = 1 - violations / checks if checks else 1.0
    return Quality(completeness, validity, plausibility)
