from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from atlas.core.config import Settings
from atlas.core.errors import PermissionDeniedError, ValidationFailure
from atlas.ingest.parsers import (
    check_rest_url,
    iter_csv,
    iter_db,
    iter_file,
    iter_json,
    iter_pdf,
    iter_rest,
    iter_xml,
    sniff_format,
)


def _settings(**kw: object) -> Settings:
    return Settings(env="test", **kw)  # type: ignore[arg-type]


def test_csv_json_xml_roundtrip(tmp_path: Path) -> None:
    c = tmp_path / "a.csv"
    c.write_text("id,name\n1,Ann\n2,Bo\n")
    rows = [r.data for r in iter_csv(c)]
    assert rows == [{"id": "1", "name": "Ann"}, {"id": "2", "name": "Bo"}]
    j = tmp_path / "a.json"
    j.write_text(json.dumps({"data": [{"id": 1, "n": {"x": 2}}]}))
    got = list(iter_json(j, "data"))
    assert got[0].data["n.x"] == 2 or got[0].data.get("n", {}).get("x") == 2
    x = tmp_path / "a.xml"
    x.write_text("<r><item><id>1</id><name>Ann</name></item><item><id>2</id><name>Bo</name></item></r>")
    xr = [r.data for r in iter_xml(x)]
    assert len(xr) == 2 and xr[0]["name"] == "Ann"


def test_xml_entity_expansion_rejected(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.xml"
    bomb.write_text(
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        "<r><item><v>&b;</v></item></r>"
    )
    with pytest.raises(ValidationFailure, match="XML rejected"):
        list(iter_xml(bomb))


def test_malformed_rows_are_reported_not_fatal(tmp_path: Path) -> None:
    j = tmp_path / "bad.json"
    j.write_text('[{"a": 1}, 5, {"a": 3}]')
    rows = list(iter_json(j))
    assert sum(1 for r in rows if r.error) == 1 and sum(1 for r in rows if not r.error) == 2


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_pdf_text_extraction(tmp_path: Path) -> None:
    p = tmp_path / "doc.pdf"
    p.write_bytes(_pdf("Hello Atlas"))
    rows = list(iter_pdf(p))
    assert rows[0].error is None and "Hello Atlas" in rows[0].data["text"]
    assert sniff_format(p.read_bytes()[:100], "doc.pdf") == "pdf"


def test_pdf_garbage_rejected(tmp_path: Path) -> None:
    p = tmp_path / "x.pdf"
    p.write_bytes(b"not a pdf at all")
    with pytest.raises(ValidationFailure):
        list(iter_pdf(p))


def test_unsupported_format() -> None:
    with pytest.raises(ValidationFailure):
        iter_file(Path("x"), "exe")


def test_rest_allow_list_and_ssrf_guards() -> None:
    s = _settings(ingest_rest_allowed_hosts=["api.example.test", "169.254.169.254"])
    check_rest_url("https://api.example.test/x", s)
    with pytest.raises(PermissionDeniedError):
        check_rest_url("https://evil.test/x", s)
    with pytest.raises(PermissionDeniedError):
        check_rest_url("http://169.254.169.254/latest/meta-data", s)  # allow-listed by mistake, still refused
    with pytest.raises(ValidationFailure):
        check_rest_url("file:///etc/passwd", s)
    with pytest.raises(PermissionDeniedError):
        check_rest_url("https://localhost/x", _settings())  # empty allow-list denies everything


def test_rest_fetch_status_and_size_cap() -> None:
    s = _settings(ingest_rest_allowed_hosts=["api.example.test"], ingest_rest_max_mb=1)
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[{"a": 1}, {"a": 2}])))
    assert [r.data for r in iter_rest("https://api.example.test/d", s, client=ok)] == [{"a": 1}, {"a": 2}]
    redir = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://10.0.0.1/"}))
    )
    with pytest.raises(ValidationFailure):
        list(iter_rest("https://api.example.test/d", s, client=redir))  # redirects are not followed
    big = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"[" + b" " * (2 * 1024 * 1024) + b"]"))
    )
    with pytest.raises(ValidationFailure):
        list(iter_rest("https://api.example.test/d", s, client=big))


def test_db_source_alias_and_read_only(tmp_path: Path) -> None:
    dbp = tmp_path / "src.db"
    con = sqlite3.connect(dbp)
    con.execute("create table t (id integer, name text)")
    con.execute("insert into t values (1,'a'),(2,'b')")
    con.commit()
    con.close()
    s = _settings(ingest_db_aliases={"src": f"sqlite:///{dbp}"})
    assert [r.data for r in iter_db("src", "select * from t order by id", s)] == [
        {"id": 1, "name": "a"},
        {"id": 2, "name": "b"},
    ]
    with pytest.raises(PermissionDeniedError):
        list(iter_db("unknown", "select 1", s))
    for q in ("delete from t", "select 1; drop table t", "update t set name='x'"):
        with pytest.raises(ValidationFailure):
            list(iter_db("src", q, s))
    con = sqlite3.connect(dbp)
    assert con.execute("select count(*) from t").fetchone()[0] == 2
