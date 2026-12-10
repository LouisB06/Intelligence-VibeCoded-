"""GLEIF (Global Legal Entity Identifier Foundation) connector.

GLEIF publishes the LEI registry as open data (CC0) through an official API:
https://www.gleif.org/en/lei-data/gleif-lei-look-up-api  — so this is an API client, not a scraper.
Collection is bounded (country filter + max_records), paginated politely and every row keeps its LEI as the source id.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import httpx

from atlas.core.errors import ValidationFailure
from atlas.ingest.mapping import SourceMapping
from atlas.ingest.parsers import ParsedRow

API = "https://api.gleif.org/api/v1/lei-records"
HOST = "api.gleif.org"
LICENCE = "CC0 1.0 (GLEIF open data) — https://www.gleif.org/en/about/open-data"
PAGE_SIZE = 100
MIN_INTERVAL_S = 0.5  # at most ~2 requests/second

GLEIF_MAPPING = SourceMapping(
    kind="entity",
    entity_type="Company",
    id_field="lei",
    fields={
        "name": "name",
        "registration_id": "registered_as",
        "jurisdiction": "jurisdiction",
        "incorporated": "created",
        "status": "status",
    },
)


def flatten_record(rec: dict[str, Any]) -> dict[str, Any]:
    a = rec.get("attributes", {})
    e = a.get("entity", {})
    addr = e.get("legalAddress") or {}
    return {
        "lei": a.get("lei") or rec.get("id"),
        "name": (e.get("legalName") or {}).get("name"),
        "registered_as": e.get("registeredAs"),
        "jurisdiction": e.get("jurisdiction"),
        "created": (e.get("creationDate") or "")[:10] or None,
        "status": e.get("status"),
        "city": addr.get("city"),
        "country": addr.get("country"),
        "other_names": "; ".join(n.get("name", "") for n in e.get("otherNames", []) if n.get("name")) or None,
    }


def iter_gleif(
    country: str, max_records: int, *, client: httpx.Client | None = None, sleep: Any = time.sleep
) -> Iterator[ParsedRow]:
    if not (len(country) == 2 and country.isalpha()):
        raise ValidationFailure("country must be an ISO 3166-1 alpha-2 code")
    if not 1 <= max_records <= 20_000:
        raise ValidationFailure("max_records must be between 1 and 20000")
    own = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=False, headers={"User-Agent": "ATLAS-research/0.1"})
    got = 0
    page = 1
    try:
        while got < max_records:
            size = min(PAGE_SIZE, max_records - got)
            r = client.get(
                API,
                params={
                    "page[size]": size,
                    "page[number]": page,
                    "filter[entity.legalAddress.country]": country.upper(),
                },
            )
            if r.status_code != 200:
                raise ValidationFailure(f"GLEIF API returned HTTP {r.status_code}")
            data = r.json().get("data", [])
            if not data:
                return
            for rec in data:
                got += 1
                yield ParsedRow(rec.get("id", f"rec {got}"), flatten_record(rec))
            page += 1
            sleep(MIN_INTERVAL_S)
    except httpx.HTTPError as exc:
        raise ValidationFailure(f"GLEIF API unreachable: {type(exc).__name__}") from exc
    finally:
        if own:
            client.close()
