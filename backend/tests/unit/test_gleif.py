from __future__ import annotations

import httpx
import pytest

from atlas.collect.gleif import flatten_record, iter_gleif
from atlas.core.errors import ValidationFailure


def _rec(i: int) -> dict:  # type: ignore[type-arg]
    return {
        "id": f"LEI{i:03d}",
        "attributes": {
            "lei": f"LEI{i:03d}",
            "entity": {
                "legalName": {"name": f"Example {i} Ltd"},
                "registeredAs": str(1000 + i),
                "jurisdiction": "GB",
                "creationDate": "2016-06-01T00:00:00Z",
                "status": "ACTIVE",
                "legalAddress": {"city": "Leeds", "country": "GB"},
                "otherNames": [{"name": "Old Name"}],
            },
        },
    }


def test_flatten() -> None:
    f = flatten_record(_rec(1))
    assert f["lei"] == "LEI001" and f["created"] == "2016-06-01" and f["other_names"] == "Old Name"


def test_pagination_cap_and_params() -> None:
    seen: list[dict[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(dict(req.url.params))
        page = int(req.url.params["page[number]"])
        size = int(req.url.params["page[size]"])
        return httpx.Response(200, json={"data": [_rec(page * 1000 + i) for i in range(size)]})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    rows = list(iter_gleif("gb", 250, client=c, sleep=lambda _s: None))
    assert len(rows) == 250  # capped exactly
    assert [s["page[size]"] for s in seen] == ["100", "100", "50"]
    assert all(s["filter[entity.legalAddress.country]"] == "GB" for s in seen)


def test_stops_on_empty_page_and_rejects_bad_input() -> None:
    c = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": []})))
    assert list(iter_gleif("GB", 10, client=c, sleep=lambda _s: None)) == []
    for bad in (("G", 10), ("GB", 0), ("GB", 10**6), ("12", 5)):
        with pytest.raises(ValidationFailure):
            list(iter_gleif(*bad))
    err = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(ValidationFailure, match="503"):
        list(iter_gleif("GB", 5, client=err))
