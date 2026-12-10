"""Streaming, hardened parsers. Each yields ParsedRow; malformed input becomes an error row, never an exception
(unless the whole file is unreadable)."""

from __future__ import annotations

import csv
import io
import ipaddress
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import defusedxml.ElementTree as DET
import httpx
from sqlalchemy import create_engine, text

from atlas.core.config import Settings
from atlas.core.errors import PermissionDeniedError, ValidationFailure

csv.field_size_limit(1_000_000)
MAX_PDF_PAGES = 500


@dataclass
class ParsedRow:
    ref: str  # row number / path used in error messages
    data: dict[str, Any]
    error: str | None = None


def flatten(d: dict[str, Any], prefix: str = "", depth: int = 0) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and depth < 3:
            out.update(flatten(v, key + ".", depth + 1))
        else:
            out[key] = v
    return out


def sniff_format(head: bytes, filename: str = "") -> str:
    """Content-based format detection (the extension is only a tie-breaker)."""
    if head.startswith(b"%PDF-"):
        return "pdf"
    h = head.lstrip(b"\xef\xbb\xbf \r\n\t")
    if h.startswith(b"<"):
        return "xml"
    if h.startswith((b"[", b"{")):
        return "json"
    ext = Path(filename).suffix.lower()
    if ext in (".csv", ".tsv", ".txt"):
        return "csv"
    try:
        head.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationFailure("unrecognised or binary file content") from exc
    return "csv"


def iter_csv(path: Path) -> Iterator[ParsedRow]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel  # type: ignore[assignment,unused-ignore]
        reader = csv.DictReader(f, dialect=dialect)
        if not reader.fieldnames:
            raise ValidationFailure("CSV has no header row")
        for i, row in enumerate(reader, start=2):  # line 1 is the header
            if None in row:
                yield ParsedRow(f"line {i}", {}, "more fields than header columns")
                continue
            yield ParsedRow(f"line {i}", {k: (v if v != "" else None) for k, v in row.items() if k is not None})


def _records_from_json(obj: Any, records_path: str | None) -> list[Any]:
    if records_path:
        for part in records_path.split("."):
            obj = obj.get(part) if isinstance(obj, dict) else None
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        lists = [v for v in obj.values() if isinstance(v, list)]
        return lists[0] if len(lists) == 1 else [obj]
    raise ValidationFailure("JSON must contain an object or an array of objects")


def iter_json_text(raw: str, records_path: str | None = None) -> Iterator[ParsedRow]:
    try:
        records = _records_from_json(json.loads(raw), records_path)
    except json.JSONDecodeError:
        records = []  # maybe JSON Lines
        for n, line in enumerate(raw.splitlines(), 1):
            if line.strip():
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    records.append({"__parse_error__": f"line {n} is not valid JSON"})
        if not records:
            raise ValidationFailure("file is not valid JSON or JSON Lines") from None
    for i, rec in enumerate(records, 1):
        if isinstance(rec, dict) and "__parse_error__" in rec:
            yield ParsedRow(f"item {i}", {}, rec["__parse_error__"])
        elif isinstance(rec, dict):
            yield ParsedRow(f"item {i}", flatten(rec))
        else:
            yield ParsedRow(f"item {i}", {}, "record is not a JSON object")


def iter_json(path: Path, records_path: str | None = None) -> Iterator[ParsedRow]:
    yield from iter_json_text(path.read_text(encoding="utf-8-sig"), records_path)


def iter_xml(path: Path) -> Iterator[ParsedRow]:
    """Streaming XML. defusedxml rejects entity expansion / external entities / DTD tricks."""
    depth = 0
    record_tag: str | None = None
    counts: dict[str, int] = {}
    # pass 1: the record element is the most frequent child of the root
    try:
        for ev, el in DET.iterparse(str(path), events=("start", "end"), forbid_dtd=True):
            if ev == "start":
                depth += 1
                if depth == 2:
                    counts[el.tag] = counts.get(el.tag, 0) + 1
            else:
                depth -= 1
                if depth >= 1:
                    el.clear()
    except Exception as exc:  # defusedxml.* and ParseError
        raise ValidationFailure(f"XML rejected: {type(exc).__name__}") from exc
    if not counts:
        raise ValidationFailure("XML contains no records")
    record_tag = max(counts, key=lambda k: counts[k])
    n = 0
    for _, el in DET.iterparse(str(path), events=("end",), forbid_dtd=True):
        if el.tag == record_tag:
            n += 1
            row: dict[str, Any] = {f"@{k}": v for k, v in el.attrib.items()}
            for child in el:
                row[child.tag] = (child.text or "").strip() or None
            yield ParsedRow(f"<{record_tag}> #{n}", row)
            el.clear()


def iter_pdf(path: Path, title: str | None = None) -> Iterator[ParsedRow]:
    """Text extraction only; PDF content is never executed or rendered."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        pages = reader.pages[:MAX_PDF_PAGES]
        text_ = "\n".join((p.extract_text() or "") for p in pages).strip()
        meta_title = (reader.metadata.title if reader.metadata else None) or title or path.stem
    except Exception as exc:
        raise ValidationFailure(f"PDF could not be read: {type(exc).__name__}") from exc
    if not text_:
        yield ParsedRow("pdf", {}, "no extractable text (scanned image? OCR is not implemented)")
        return
    yield ParsedRow(
        "pdf", {"title": str(meta_title), "text": text_, "page_count": len(reader.pages), "doc_id": path.stem}
    )


# ------------------------------------------------------------------ remote sources
def check_rest_url(url: str, settings: Settings) -> None:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValidationFailure("REST source must be an http(s) URL")
    if u.hostname.lower() not in {h.lower() for h in settings.ingest_rest_allowed_hosts}:
        raise PermissionDeniedError(
            f"host {u.hostname!r} is not on the ingestion allow-list (ATLAS_INGEST_REST_ALLOWED_HOSTS)"
        )
    try:  # literal IPs must still not be link-local/metadata even if someone allow-listed them by mistake
        ip = ipaddress.ip_address(u.hostname)
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
            raise PermissionDeniedError("link-local/multicast addresses are never allowed")
    except ValueError:
        pass


def iter_rest(
    url: str, settings: Settings, records_path: str | None = None, *, client: httpx.Client | None = None
) -> Iterator[ParsedRow]:
    check_rest_url(url, settings)
    limit = settings.ingest_rest_max_mb * 1024 * 1024
    own = client is None
    client = client or httpx.Client(timeout=15.0, follow_redirects=False)
    try:
        with client.stream("GET", url, headers={"Accept": "application/json"}) as resp:
            if resp.status_code != 200:
                raise ValidationFailure(f"remote source returned HTTP {resp.status_code}")
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise ValidationFailure("remote response exceeds size limit")
    except httpx.HTTPError as exc:
        raise ValidationFailure(f"remote source unreachable: {type(exc).__name__}") from exc
    finally:
        if own:
            client.close()
    yield from iter_json_text(buf.decode("utf-8-sig"), records_path)


_SELECT_ONLY = re.compile(r"^\s*(select|with)\b", re.I)


def iter_db(alias: str, query: str, settings: Settings) -> Iterator[ParsedRow]:
    url = settings.ingest_db_aliases.get(alias)
    if url is None:
        raise PermissionDeniedError(f"unknown database alias {alias!r}")
    if not _SELECT_ONLY.match(query) or ";" in query.strip().rstrip(";"):
        raise ValidationFailure("only a single SELECT / WITH statement is allowed")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            if engine.dialect.name == "sqlite":
                conn.exec_driver_sql("PRAGMA query_only=ON")
            elif engine.dialect.name == "postgresql":
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            result = conn.execution_options(stream_results=True).execute(text(query.strip().rstrip(";")))
            for i, m in enumerate(result.mappings(), 1):
                yield ParsedRow(
                    f"row {i}",
                    {k: (v if v is None or isinstance(v, (int, float, str)) else str(v)) for k, v in m.items()},
                )
    finally:
        engine.dispose()


def iter_file(path: Path, fmt: str, records_path: str | None = None) -> Iterator[ParsedRow]:
    match fmt:
        case "csv":
            return iter_csv(path)
        case "json":
            return iter_json(path, records_path)
        case "xml":
            return iter_xml(path)
        case "pdf":
            return iter_pdf(path)
    raise ValidationFailure(f"unsupported format {fmt!r}")


def sample_rows(it: Iterator[ParsedRow], n: int = 500) -> list[ParsedRow]:
    out: list[ParsedRow] = []
    for r in it:
        out.append(r)
        if len(out) >= n:
            break
    return out


def read_head(path: Path, n: int = 4096) -> bytes:
    with path.open("rb") as f:
        return f.read(n)


def to_text_stream(b: bytes) -> io.StringIO:  # small helper used by tests
    return io.StringIO(b.decode("utf-8-sig"))
