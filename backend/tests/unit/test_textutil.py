from __future__ import annotations

import pytest

from atlas.textutil import (
    canonical_given_name,
    jaro_winkler,
    levenshtein,
    normalise_org_name,
    parse_date,
    soundex,
)


def test_known_string_metric_values() -> None:
    assert jaro_winkler("MARTHA", "MARHTA") == pytest.approx(0.961, abs=1e-3)
    assert levenshtein("kitten", "sitting") == 3
    assert soundex("Robert") == "R163"
    assert soundex("Tymczak") == "T522"


def test_identity_and_symmetry() -> None:
    assert jaro_winkler("abc", "abc") == 1.0
    assert jaro_winkler("abc", "xyz") == 0.0
    assert jaro_winkler("dixon", "dicksonx") == pytest.approx(jaro_winkler("dicksonx", "dixon"))


def test_nickname_and_org_normalisation() -> None:
    assert canonical_given_name("bob") == canonical_given_name("robert")
    assert normalise_org_name("Acme Holdings Ltd.") == normalise_org_name("ACME Holdings Limited")


def test_parse_date_formats_and_invalid() -> None:
    assert parse_date("2020-03-04").isoformat() == "2020-03-04"  # type: ignore[union-attr]
    assert parse_date("04/03/2020", day_first=True).isoformat() == "2020-03-04"  # type: ignore[union-attr]
    assert parse_date("not a date") is None
