"""Multi-pass blocking: a pair is a candidate if the two records share at least one blocking key."""

from __future__ import annotations

from dataclasses import dataclass, field

from atlas.resolution.records import LOCATION, ORG, PERSON, Rec
from atlas.textutil import soundex


def block_keys(r: Rec) -> list[str]:
    k: list[str] = []
    if r.family == PERSON:
        if r.nid:
            k.append(f"nid:{r.nid}")
        if r.email:
            k.append(f"em:{r.email}")
        if r.phone:
            k.append(f"ph:{r.phone[-8:]}")
        if r.surname:
            k.append(f"sx:{soundex(r.surname)}:{r.given[0][0] if r.given else '_'}")
            if r.dob:
                k.append(f"sxy:{soundex(r.surname)}:{r.dob.year}")
        if r.dob:
            k.append(f"dob:{r.dob.isoformat()}")
    elif r.family == ORG:
        if r.reg:
            k.append(f"reg:{r.reg}")
        t = r.name_tokens
        if len(t) >= 2:
            k.append(f"n2:{soundex(t[0])}:{soundex(t[1])}")
        if t:
            k.append(f"pre:{r.name_norm[:6]}")
    elif r.family == LOCATION:
        t = r.name_tokens
        if t:
            k.append(f"ln:{soundex(t[0])}:{soundex(t[-1])}:{r.country}")
        if r.lat is not None and r.lon is not None:
            k.append(f"cell:{round(r.lat, 1)}:{round(r.lon, 1)}:{soundex(t[-1]) if t else ''}")
    return k


@dataclass
class BlockingStats:
    blocks: int = 0
    skipped_blocks: int = 0
    skipped_records: int = 0
    candidate_pairs: int = 0
    largest_block: int = 0
    skipped_keys: list[str] = field(default_factory=list)


def candidate_pairs(recs: list[Rec], max_block: int = 200) -> tuple[dict[tuple[int, int], list[str]], BlockingStats]:
    """Return {(i, j): [shared keys]} with i < j. Oversized blocks are skipped (and reported), never silently truncated."""
    index: dict[str, list[int]] = {}
    for i, r in enumerate(recs):
        for key in block_keys(r):
            index.setdefault(key, []).append(i)
    st = BlockingStats(blocks=len(index))
    pairs: dict[tuple[int, int], list[str]] = {}
    for key, members in index.items():
        st.largest_block = max(st.largest_block, len(members))
        if len(members) < 2:
            continue
        if len(members) > max_block:
            st.skipped_blocks += 1
            st.skipped_records += len(members)
            if len(st.skipped_keys) < 10:
                st.skipped_keys.append(f"{key} ({len(members)})")
            continue
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                pairs.setdefault((members[a], members[b]), []).append(key.split(":", 1)[0])
    st.candidate_pairs = len(pairs)
    return pairs, st
