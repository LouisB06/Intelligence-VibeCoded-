"""Dictionary-based (gazetteer) entity extraction from free text.

Deliberately simple and auditable: exact normalised-name matching over token n-grams. It cannot find names it has
never seen and it cannot disambiguate homonyms — those limits are reported through the ambiguity count `k`.
"""

from __future__ import annotations

from dataclasses import dataclass

from atlas.textutil import LEGAL_SUFFIXES, parse_person_name, tokens

MAX_N = 6


@dataclass(frozen=True)
class Mention:
    surface: str
    key: str
    start_token: int
    candidates: tuple[str, ...]  # entity ids sharing this key
    snippet: str


def person_keys(name: str) -> set[str]:
    given, sur = parse_person_name(name)
    toks = [t for t in tokens(name)]
    keys: set[str] = set()
    if given and sur:
        keys.add(f"{given[0]} {sur}")
    if len(toks) >= 2:
        keys.add(" ".join(toks))
    return {k for k in keys if len(k) >= 5}


def org_keys(name: str) -> set[str]:
    toks = [t for t in tokens(name) if t != "the"]
    keys = {" ".join(toks)}
    stripped = list(toks)
    while stripped and stripped[-1] in LEGAL_SUFFIXES:
        stripped.pop()
    if len(stripped) >= 2:
        keys.add(" ".join(stripped))
    return {k for k in keys if len(k) >= 5}


class Gazetteer:
    def __init__(self) -> None:
        self._idx: dict[str, set[str]] = {}

    def add(self, entity_id: str, entity_type: str, name: str) -> None:
        keys = (
            person_keys(name)
            if entity_type == "Person"
            else org_keys(name)
            if entity_type in ("Organisation", "Company", "Supplier")
            else set()
        )
        for k in keys:
            self._idx.setdefault(k, set()).add(entity_id)

    def __len__(self) -> int:
        return len(self._idx)

    def find(self, text: str) -> list[Mention]:
        words = text.split()
        toks = tokens(text)
        found: list[Mention] = []
        i = 0
        while i < len(toks):
            hit = None
            for n in range(min(MAX_N, len(toks) - i), 1, -1):  # longest match first
                key = " ".join(toks[i : i + n])
                if key in self._idx:
                    hit = (n, key)
                    break
            if hit:
                n, key = hit
                lo, hi = max(0, i - 8), min(len(words), i + n + 8)
                found.append(
                    Mention(" ".join(toks[i : i + n]), key, i, tuple(sorted(self._idx[key])), " ".join(words[lo:hi]))
                )
                i += n
            else:
                i += 1
        return found
