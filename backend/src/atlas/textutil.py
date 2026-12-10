"""Dependency-free text normalisation and similarity primitives used by ingestion and entity resolution."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from functools import lru_cache

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_WS = re.compile(r"\s+")


def fold(s: str) -> str:
    """Unicode NFKD → strip combining marks → lower-case (so 'José' == 'jose')."""
    d = unicodedata.normalize("NFKD", s)
    return "".join(c for c in d if not unicodedata.combining(c)).lower()


def clean_text(s: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFC", s)).strip()


def tokens(s: str) -> list[str]:
    return [t for t in _WS.split(_PUNCT.sub(" ", fold(s))) if t]


NICKNAMES: dict[str, str] = {
    "bob": "robert",
    "rob": "robert",
    "bobby": "robert",
    "bill": "william",
    "will": "william",
    "billy": "william",
    "liz": "elizabeth",
    "beth": "elizabeth",
    "betty": "elizabeth",
    "jim": "james",
    "jimmy": "james",
    "mike": "michael",
    "mick": "michael",
    "dave": "david",
    "tom": "thomas",
    "tommy": "thomas",
    "tony": "anthony",
    "kate": "katherine",
    "kathy": "katherine",
    "katie": "katherine",
    "sue": "susan",
    "suzy": "susan",
    "chris": "christopher",
    "nick": "nicholas",
    "alex": "alexander",
    "sam": "samuel",
    "joe": "joseph",
    "dan": "daniel",
    "ben": "benjamin",
    "matt": "matthew",
    "pat": "patricia",
    "jen": "jennifer",
    "jenny": "jennifer",
    "andy": "andrew",
    "steve": "stephen",
    "ed": "edward",
    "ted": "edward",
    "ricky": "richard",
    "rick": "richard",
    "dick": "richard",
    "peggy": "margaret",
    "maggie": "margaret",
    "meg": "margaret",
    "hank": "henry",
    "harry": "henry",
}


def canonical_given_name(tok: str) -> str:
    return NICKNAMES.get(tok, tok)


LEGAL_SUFFIXES = {
    "ltd",
    "limited",
    "llc",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "plc",
    "gmbh",
    "sa",
    "srl",
    "bv",
    "ag",
    "llp",
    "lp",
    "pty",
    "holdings",
    "group",
}


def normalise_org_name(s: str) -> str:
    toks = [t for t in tokens(s) if t != "the"]
    while toks and toks[-1] in LEGAL_SUFFIXES:
        toks.pop()
    return " ".join(toks)


def parse_person_name(s: str) -> tuple[list[str], str]:
    """Return (given-name tokens, surname). Handles 'Last, First' and 'First Middle Last'."""
    if "," in s:
        last, _, first = s.partition(",")
        given, sur = tokens(first), tokens(last)
        return [canonical_given_name(t) for t in given], " ".join(sur)
    t = tokens(s)
    if not t:
        return [], ""
    if len(t) == 1:
        return [], t[0]
    return [canonical_given_name(x) for x in t[:-1]], t[-1]


ADDR_ABBR = {
    "street": "st",
    "str": "st",
    "road": "rd",
    "avenue": "ave",
    "av": "ave",
    "boulevard": "blvd",
    "lane": "ln",
    "drive": "dr",
    "court": "ct",
    "place": "pl",
    "square": "sq",
    "suite": "ste",
    "apartment": "apt",
    "flat": "apt",
    "floor": "fl",
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
}


def normalise_address(s: str) -> list[str]:
    return [ADDR_ABBR.get(t, t) for t in tokens(s)]


def soundex(s: str) -> str:
    s = "".join(c for c in fold(s) if c.isalpha())
    if not s:
        return ""
    codes = {
        **dict.fromkeys("bfpv", "1"),
        **dict.fromkeys("cgjkqsxz", "2"),
        **dict.fromkeys("dt", "3"),
        "l": "4",
        **dict.fromkeys("mn", "5"),
        "r": "6",
    }
    out, last = s[0].upper(), codes.get(s[0], "")
    for c in s[1:]:
        code = codes.get(c, "")
        if code and code != last:
            out += code
        if c not in "hw":
            last = code
    return (out + "000")[:4]


def jaro(a: str, b: str) -> float:
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    window = max(max(la, lb) // 2 - 1, 0)
    ma, mb = [False] * la, [False] * lb
    matches = 0
    for i, ca in enumerate(a):
        for j in range(max(0, i - window), min(lb, i + window + 1)):
            if not mb[j] and b[j] == ca:
                ma[i] = mb[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    k = trans = 0
    for i in range(la):
        if ma[i]:
            while not mb[k]:
                k += 1
            if a[i] != b[k]:
                trans += 1
            k += 1
    m = float(matches)
    return (m / la + m / lb + (m - trans / 2) / m) / 3


@lru_cache(maxsize=1_000_000)  # name vocabularies repeat heavily; this is the hot path of entity resolution
def jaro_winkler(a: str, b: str, p: float = 0.1) -> float:
    j = jaro(a, b)
    if j <= 0.7:
        return j
    prefix = 0
    for ca, cb in zip(a[:4], b[:4], strict=False):
        if ca != cb:
            break
        prefix += 1
    return j + prefix * p * (1 - j)


@lru_cache(maxsize=500_000)
def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def levenshtein_ratio(a: str, b: str) -> float:
    m = max(len(a), len(b))
    return 1.0 if m == 0 else 1.0 - levenshtein(a, b) / m


def jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    return 1.0 if not sa and not sb else len(sa & sb) / len(sa | sb)


def token_set_similarity(a: list[str], b: list[str]) -> float:
    """Order-insensitive similarity: best Jaro-Winkler match for every token, averaged both ways."""
    if not a or not b:
        return 0.0

    def one_way(x: list[str], y: list[str]) -> float:
        return sum(max(jaro_winkler(t, u) for u in y) for t in x) / len(x)

    return (one_way(a, b) + one_way(b, a)) / 2


_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d %b %Y",
    "%d %B %Y",
    "%B %d, %Y",
    "%d.%m.%Y",
)


def parse_date(s: str, *, day_first: bool = True) -> date | None:
    s = s.strip()
    fmts = _DATE_FORMATS if day_first else (_DATE_FORMATS[0], _DATE_FORMATS[2], _DATE_FORMATS[1], *_DATE_FORMATS[3:])
    for f in fmts:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None
