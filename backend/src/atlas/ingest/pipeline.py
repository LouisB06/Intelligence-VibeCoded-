"""Ingestion pipeline: parse → map → normalise → validate → score → persist (with provenance).

Every accepted record is stored immutably in ``raw_record`` with its source and ingestion timestamp; entities,
relationships and evidence are derived from it and point back to it.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from atlas.core.config import Settings
from atlas.core.ids import new_id, utcnow
from atlas.core.logging import get_logger
from atlas.db.models import (
    DataSource,
    Document,
    Entity,
    EntityMention,
    Evidence,
    IngestionError,
    IngestionJob,
    RawRecord,
    Relationship,
    RelationshipEvidence,
    SyntheticTruth,
)
from atlas.ingest.extract import Gazetteer
from atlas.ingest.mapping import SourceMapping
from atlas.ingest.normalise import normalise_props, parse_datetime, score_quality
from atlas.ingest.parsers import ParsedRow
from atlas.ingest.profile import schema_fingerprint
from atlas.ontology import Ontology, OntologyValidator
from atlas.ontology.models import EntityTypeDef
from atlas.ontology.service import load_active

BATCH = 5000
MAX_STORED_ERRORS = 1000
MAX_EXTRACTION_AMBIGUITY = 5
log = get_logger("atlas.ingest")


def content_hash(row: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Counters:
    total: int = 0
    accepted: int = 0
    rejected: int = 0
    duplicate: int = 0
    quality_sum: float = 0.0
    components: dict[str, float] = field(
        default_factory=lambda: {"completeness": 0.0, "validity": 0.0, "plausibility": 0.0}
    )
    error_codes: Counter[str] = field(default_factory=Counter)
    extra: Counter[str] = field(default_factory=Counter)
    stored_errors: int = 0


@dataclass
class Ctx:
    settings: Settings
    ontology: Ontology
    validator: OntologyValidator
    ontology_version_id: str
    job: IngestionJob
    source: DataSource
    mapping: SourceMapping
    origin: str
    started: datetime
    truth: dict[str, str] | None = None
    ext_map: dict[str, tuple[str, str] | None] = field(default_factory=dict)  # external id -> (entity id, type)
    gazetteer: Gazetteer | None = None
    reliability: float = 0.5


def _reject(
    db: Session, ctx: Ctx, c: Counters, ref: str, code: str, msg: str, raw: dict[str, Any] | None = None
) -> None:
    c.rejected += 1
    c.error_codes[code] += 1
    if c.stored_errors < MAX_STORED_ERRORS:
        c.stored_errors += 1
        db.add(
            IngestionError(
                job_id=ctx.job.id,
                row_ref=ref[:64],
                code=code[:64],
                message=msg[:1000],
                raw_excerpt=json.dumps(raw, default=str)[:500] if raw else None,
            )
        )


def _drop_known_duplicates(db: Session, ctx: Ctx, items: list[dict[str, Any]], c: Counters) -> list[dict[str, Any]]:
    """Skip records already ingested from this source (same content hash) and repeats inside the batch."""
    hashes = [i["hash"] for i in items]
    seen: set[str] = set(
        db.execute(
            select(RawRecord.content_hash).where(
                RawRecord.source_id == ctx.source.id, RawRecord.content_hash.in_(hashes)
            )
        ).scalars()
    )
    out = []
    for it in items:
        if it["hash"] in seen:
            c.duplicate += 1
            c.accepted -= 1
            continue
        seen.add(it["hash"])
        out.append(it)
    return out


def _raw_row(ctx: Ctx, it: dict[str, Any], q: dict[str, float] | None) -> dict[str, Any]:
    return {
        "id": it["raw_id"],
        "job_id": ctx.job.id,
        "source_id": ctx.source.id,
        "ingested_at": utcnow(),
        "external_id": it["ext"],
        "content_hash": it["hash"],
        "payload": it["row"],
        "normalized": it.get("norm"),
        "quality_score": q["score"] if q else None,
    }


def _mapped_value(row: dict[str, Any], m: SourceMapping, prop: str) -> Any:
    if prop not in m.compose and prop not in m.fields:
        return None
    if prop in m.compose:
        parts = [str(row[c]).strip() for c in m.compose[prop] if row.get(c) not in (None, "")]
        return " ".join(parts) if parts else None
    return row.get(m.fields[prop])


# ------------------------------------------------------------------ entities
def process_entities(db: Session, ctx: Ctx, rows: list[ParsedRow], c: Counters) -> None:
    m = ctx.mapping
    items: list[dict[str, Any]] = []
    for pr in rows:
        c.total += 1
        if pr.error:
            _reject(db, ctx, c, pr.ref, "parse_error", pr.error)
            continue
        row = pr.data
        ext = row.get(m.id_field)
        if ext is None or str(ext).strip() == "":
            _reject(db, ctx, c, pr.ref, "missing_id", f"identifier field {m.id_field!r} is empty", row)
            continue
        etype = m.entity_type or m.type_map.get(str(row.get(m.type_field or "") or ""))
        etdef: EntityTypeDef | None = ctx.ontology.entity_type(etype) if etype else None
        if etdef is None:
            _reject(
                db,
                ctx,
                c,
                pr.ref,
                "unknown_entity_type",
                f"cannot determine entity type (value {row.get(m.type_field or '')!r})",
                row,
            )
            continue
        fmap = m.fields_by_type.get(etype, m.fields)  # type: ignore[arg-type]
        props_raw = {p: (_mapped_value(row, m, p) if p in m.compose else row.get(fmap[p])) for p in (*fmap, *m.compose)}
        supplied = sum(1 for v in props_raw.values() if v not in (None, ""))
        nm = normalise_props(props_raw, etdef, day_first=m.day_first)
        issues = ctx.validator.validate_entity(etype, nm.props)  # type: ignore[arg-type]
        if issues:
            _reject(db, ctx, c, pr.ref, issues[0].code, "; ".join(f"{i.path}: {i.message}" for i in issues[:3]), row)
            continue
        q = score_quality(
            mapped=len(props_raw),
            supplied=supplied,
            accepted=supplied - len(nm.dropped),
            checks=nm.checks,
            violations=nm.violations,
        )
        name = (
            nm.props.get("name")
            or nm.props.get("title")
            or (f"{nm.props.get('currency')} {nm.props.get('amount')}" if etype == "Transaction" else str(ext))
        )
        c.accepted += 1
        items.append(
            {
                "row": row,
                "ext": str(ext),
                "hash": content_hash(row),
                "raw_id": new_id(),
                "ent_id": new_id(),
                "etype": etype,
                "props": nm.props,
                "name": str(name)[:255],
                "written": str(_mapped_value(row, m, "name") or name)[:255],
                "q": q,
                "norm": {"properties": nm.props, "dropped": nm.dropped, "quality": q.as_dict()},
            }
        )
    items = _drop_known_duplicates(db, ctx, items, c)
    if not items:
        return
    for it in items:
        c.quality_sum += it["q"].score
        for k in c.components:
            c.components[k] += getattr(it["q"], k)
    db.execute(insert(RawRecord), [_raw_row(ctx, it, it["q"].as_dict()) for it in items])
    db.execute(
        insert(Entity),
        [
            {
                "id": it["ent_id"],
                "entity_type": it["etype"],
                "canonical_name": it["name"],
                "attributes": it["props"],
                "dataset_id": ctx.job.dataset_id,
                "origin": ctx.origin,
                "epistemic_status": "UNKNOWN",
                "ontology_version_id": ctx.ontology_version_id,
                "created_at": utcnow(),
            }
            for it in items
        ],
    )
    db.execute(
        insert(EntityMention),
        [
            {
                "id": new_id(),
                "entity_id": it["ent_id"],
                "raw_record_id": it["raw_id"],
                "name_as_written": it["written"],
                "attributes": it["props"],
                "extraction_method": f"structured_mapping:{ctx.source.kind}",
                "confidence": None,
            }
            for it in items
        ],
    )
    if ctx.truth:
        db.execute(
            insert(SyntheticTruth),
            [{"entity_id": it["ent_id"], "true_id": ctx.truth[it["ext"]]} for it in items if it["ext"] in ctx.truth],
        )


# --------------------------------------------------------------- relationships
def load_ext_map(db: Session, dataset_id: str) -> dict[str, tuple[str, str] | None]:
    q = (
        select(RawRecord.external_id, Entity.id, Entity.entity_type)
        .join(EntityMention, EntityMention.raw_record_id == RawRecord.id)
        .join(Entity, Entity.id == EntityMention.entity_id)
        .where(Entity.dataset_id == dataset_id, RawRecord.external_id.is_not(None))
    )
    out: dict[str, tuple[str, str] | None] = {}
    for ext, eid, et in db.execute(q):
        if ext is None:
            continue
        out[ext] = None if ext in out else (eid, et)  # None marks an ambiguous external id
    return out


def process_relationships(db: Session, ctx: Ctx, rows: list[ParsedRow], c: Counters) -> None:
    m = ctx.mapping
    items: list[dict[str, Any]] = []
    for pr in rows:
        c.total += 1
        if pr.error:
            _reject(db, ctx, c, pr.ref, "parse_error", pr.error)
            continue
        row = pr.data
        ext = row.get(m.id_field)
        rtype = str(m.rel_type or row.get(m.rel_type_field or "") or "").upper()
        rdef = ctx.ontology.relationship_type(rtype)
        if ext is None or rdef is None:
            _reject(
                db,
                ctx,
                c,
                pr.ref,
                "missing_id" if ext is None else "unknown_relationship_type",
                f"id={ext!r} type={rtype!r}",
                row,
            )
            continue
        s, t = (
            ctx.ext_map.get(str(row.get(m.source_ref_field or ""))),
            ctx.ext_map.get(str(row.get(m.target_ref_field or ""))),
        )
        if s is None or t is None:
            _reject(
                db,
                ctx,
                c,
                pr.ref,
                "unresolved_reference",
                f"cannot resolve {row.get(m.source_ref_field or '')!r} -> {row.get(m.target_ref_field or '')!r} (missing or ambiguous)",
                row,
            )
            continue
        vf = (
            parse_datetime(row[m.valid_from_field], m.day_first)
            if m.valid_from_field and row.get(m.valid_from_field)
            else None
        )
        vt = (
            parse_datetime(row[m.valid_to_field], m.day_first)
            if m.valid_to_field and row.get(m.valid_to_field)
            else None
        )
        rec = parse_datetime(row[m.recorded_at_field]) if m.recorded_at_field and row.get(m.recorded_at_field) else None
        raw_props = {p: row.get(col) for p, col in m.property_fields.items()}
        applicable = [
            p for p in raw_props if p in {d.name for d in rdef.properties}
        ]  # only properties this type defines
        nm = normalise_props(raw_props, EntityTypeDef(name="Rel", properties=rdef.properties), day_first=m.day_first)
        if m.claim_status_field and row.get(m.claim_status_field):
            nm.props["x_claim_status"] = str(row[m.claim_status_field])[:32]
        if not rdef.temporal:
            vf = vt = None
        issues = ctx.validator.validate_relationship(
            rtype, s[1], t[1], valid_from=vf, valid_to=vt, epistemic_status="UNKNOWN", properties=nm.props
        )
        if issues:
            _reject(db, ctx, c, pr.ref, issues[0].code, "; ".join(f"{i.path}: {i.message}" for i in issues[:3]), row)
            continue
        supplied = sum(1 for p in applicable if raw_props[p] not in (None, "")) + sum(
            1 for f, v in ((m.valid_from_field, vf), (m.valid_to_field, vt)) if f and v
        )
        q = score_quality(
            mapped=len(applicable) + (bool(m.valid_from_field) + bool(m.valid_to_field) if rdef.temporal else 0),
            supplied=supplied,
            accepted=supplied - len(nm.dropped),
            checks=1 if vf and vt else 0,
            violations=0,
        )
        c.accepted += 1
        items.append(
            {
                "row": row,
                "ext": str(ext),
                "hash": content_hash(row),
                "raw_id": new_id(),
                "rid": new_id(),
                "ev": new_id(),
                "rtype": rtype,
                "s": s[0],
                "t": t[0],
                "props": nm.props,
                "vf": vf,
                "vt": vt,
                "rec": rec or ctx.started,
                "q": q,
                "norm": {"properties": nm.props, "quality": q.as_dict()},
            }
        )
    items = _drop_known_duplicates(db, ctx, items, c)
    if not items:
        return
    for it in items:
        c.quality_sum += it["q"].score
        for k in c.components:
            c.components[k] += getattr(it["q"], k)
    db.execute(insert(RawRecord), [_raw_row(ctx, it, it["q"].as_dict()) for it in items])
    db.execute(
        insert(Relationship),
        [
            {
                "id": it["rid"],
                "rel_type": it["rtype"],
                "source_entity_id": it["s"],
                "target_entity_id": it["t"],
                "properties": it["props"],
                "valid_from": it["vf"],
                "valid_to": it["vt"],
                "recorded_at": it["rec"],
                "confidence": None,
                "confidence_method": None,
                "epistemic_status": "UNKNOWN",
                "origin": ctx.origin,
                "source_id": ctx.source.id,
                "dataset_id": ctx.job.dataset_id,
            }
            for it in items
        ],
    )
    db.execute(
        insert(Evidence),
        [
            {
                "id": it["ev"],
                "kind": "RECORD",
                "raw_record_id": it["raw_id"],
                "source_id": ctx.source.id,
                "excerpt": f"{ctx.source.name}:{it['ext']}",
                "reliability": ctx.reliability,
                "created_at": utcnow(),
                "created_by": "ingestion",
            }
            for it in items
        ],
    )
    db.execute(
        insert(RelationshipEvidence),
        [{"relationship_id": it["rid"], "evidence_id": it["ev"], "supports": True, "weight": None} for it in items],
    )


# ------------------------------------------------------------------- documents
def build_gazetteer(db: Session, dataset_id: str) -> Gazetteer:
    g = Gazetteer()
    for eid, et, name in db.execute(
        select(Entity.id, Entity.entity_type, Entity.canonical_name).where(
            Entity.dataset_id == dataset_id, Entity.entity_type.in_(("Person", "Organisation", "Company", "Supplier"))
        )
    ):
        g.add(eid, et, name)
    return g


def process_documents(db: Session, ctx: Ctx, rows: list[ParsedRow], c: Counters) -> None:
    m = ctx.mapping
    assert ctx.gazetteer is not None
    items: list[dict[str, Any]] = []
    for pr in rows:
        c.total += 1
        if pr.error:
            _reject(db, ctx, c, pr.ref, "parse_error", pr.error)
            continue
        row = pr.data
        title, body = row.get(m.title_field or ""), row.get(m.text_field or "")
        ext = row.get(m.id_field) or content_hash(row)[:16]
        if not title or not body:
            _reject(db, ctx, c, pr.ref, "missing_content", "document needs a title and text", row)
            continue
        pub = (
            parse_datetime(row[m.published_field], m.day_first)
            if m.published_field and row.get(m.published_field)
            else None
        )
        h = content_hash(row)
        c.accepted += 1
        items.append(
            {
                "row": row,
                "ext": str(ext),
                "hash": h,
                "raw_id": new_id(),
                "id": new_id(),
                "title": str(title)[:512],
                "text": str(body),
                "pub": pub,
                "text_hash": hashlib.sha256(str(body).encode()).hexdigest(),
                "norm": None,
            }
        )
    items = _drop_known_duplicates(db, ctx, items, c)
    if not items:
        return
    rels, evs, rev = [], [], []
    for it in items:
        for men in ctx.gazetteer.find(it["text"]):
            k = len(men.candidates)
            c.extra["mentions_found"] += 1
            if k > MAX_EXTRACTION_AMBIGUITY:
                c.extra["mentions_skipped_ambiguous"] += 1
                continue
            for cand in men.candidates:
                rid, ev = new_id(), new_id()
                rels.append(
                    {
                        "id": rid,
                        "rel_type": "REFERENCES",
                        "source_entity_id": it["id"],
                        "target_entity_id": cand,
                        "properties": {"x_surface": men.surface, "x_candidates": k},
                        "valid_from": None,
                        "valid_to": None,
                        "recorded_at": ctx.started,
                        "confidence": round(1 / k, 6),
                        "confidence_method": "gazetteer_uniform_over_name_matches:1/k",
                        "epistemic_status": "INFERRED",
                        "origin": ctx.origin,
                        "source_id": ctx.source.id,
                        "dataset_id": ctx.job.dataset_id,
                    }
                )
                evs.append(
                    {
                        "id": ev,
                        "kind": "DERIVATION",
                        "raw_record_id": it["raw_id"],
                        "source_id": ctx.source.id,
                        "excerpt": men.snippet[:500],
                        "reliability": ctx.reliability,
                        "created_at": utcnow(),
                        "created_by": "extractor:gazetteer-v1",
                    }
                )
                rev.append({"relationship_id": rid, "evidence_id": ev, "supports": True, "weight": None})
                c.extra["references_created"] += 1
    db.execute(insert(RawRecord), [_raw_row(ctx, it, None) for it in items])
    db.execute(
        insert(Entity),
        [
            {
                "id": it["id"],
                "entity_type": "Document",
                "canonical_name": it["title"][:255],
                "attributes": {"title": it["title"], "content_hash": it["text_hash"]},
                "dataset_id": ctx.job.dataset_id,
                "origin": ctx.origin,
                "epistemic_status": "UNKNOWN",
                "ontology_version_id": ctx.ontology_version_id,
                "created_at": utcnow(),
            }
            for it in items
        ],
    )
    db.execute(
        insert(Document),
        [
            {
                "id": it["id"],
                "title": it["title"],
                "text": it["text"],
                "source_id": ctx.source.id,
                "dataset_id": ctx.job.dataset_id,
                "published_at": it["pub"],
                "ingested_at": utcnow(),
                "origin": ctx.origin,
                "content_hash": it["text_hash"],
            }
            for it in items
        ],
    )
    db.execute(
        insert(EntityMention),
        [
            {
                "id": new_id(),
                "entity_id": it["id"],
                "raw_record_id": it["raw_id"],
                "name_as_written": it["title"][:255],
                "attributes": {},
                "extraction_method": "document",
                "confidence": None,
            }
            for it in items
        ],
    )
    for chunk in range(0, len(rels), 5000):
        db.execute(insert(Relationship), rels[chunk : chunk + 5000])
        db.execute(insert(Evidence), evs[chunk : chunk + 5000])
        db.execute(insert(RelationshipEvidence), rev[chunk : chunk + 5000])


# ------------------------------------------------------------------- the job
def run_job(
    sf: sessionmaker[Session],
    settings: Settings,
    job_id: str,
    rows: Callable[[], Iterator[ParsedRow]],
    *,
    truth: dict[str, str] | None = None,
) -> None:
    """Execute one ingestion job. Progress counters are committed per batch so the UI shows live numbers."""
    t0 = time.perf_counter()
    with sf() as db:
        job = db.get(IngestionJob, job_id)
        assert job is not None
        source = db.get(DataSource, job.source_id)
        assert source is not None
        job.status, job.started_at = "RUNNING", utcnow()
        db.commit()
        c = Counters()
        try:
            row, ontology = load_active(db)
            mapping = SourceMapping.model_validate(job.config["mapping"])
            from atlas.db.models import Dataset

            ds = db.get(Dataset, job.dataset_id)
            assert ds is not None
            ctx = Ctx(
                settings,
                ontology,
                OntologyValidator(ontology),
                row.id,
                job,
                source,
                mapping,
                ds.origin,
                job.started_at,
                truth,
                reliability=source.reliability_alpha / (source.reliability_alpha + source.reliability_beta),
            )
            proc: Callable[[Session, Ctx, list[ParsedRow], Counters], None]
            if mapping.kind == "entity":
                proc = process_entities
            elif mapping.kind == "relationship":
                ctx.ext_map = load_ext_map(db, job.dataset_id)
                proc = process_relationships
            else:
                ctx.gazetteer = build_gazetteer(db, job.dataset_id)
                proc = process_documents
            batch: list[ParsedRow] = []
            sample: list[ParsedRow] = []

            jb = job  # narrowed, stable reference for the closure

            def flush() -> None:
                proc(db, ctx, batch, c)
                jb.records_total, jb.records_accepted, jb.records_rejected, jb.records_duplicate = (
                    c.total,
                    c.accepted,
                    c.rejected,
                    c.duplicate,
                )
                db.commit()
                batch.clear()

            for pr in rows():
                if len(sample) < 200:
                    sample.append(pr)
                batch.append(pr)
                if len(batch) >= BATCH:
                    flush()
            flush()
            job.status, job.finished_at = "SUCCEEDED", utcnow()
            n = max(1, c.accepted)
            job.quality_score = round(c.quality_sum / n, 4) if mapping.kind != "document" else None
            job.schema_fingerprint = schema_fingerprint(sample)
            elapsed = time.perf_counter() - t0
            job.config = {
                **job.config,
                "result": {
                    "error_codes": dict(c.error_codes),
                    "extra": dict(c.extra),
                    "elapsed_s": round(elapsed, 3),
                    "records_per_s": round(c.total / elapsed, 1) if elapsed else None,
                    "quality_components": {k: round(v / n, 4) for k, v in c.components.items()}
                    if mapping.kind != "document"
                    else None,
                },
            }
            db.commit()
            log.info(
                "ingest_done",
                job=job_id,
                **{k: getattr(c, k) for k in ("total", "accepted", "rejected", "duplicate")},
                seconds=round(elapsed, 2),
            )
        except Exception as exc:  # noqa: BLE001 — a job must always end in a terminal state
            db.rollback()
            job = db.get(IngestionJob, job_id)
            assert job is not None
            job.status, job.finished_at = "FAILED", utcnow()
            job.error_summary = f"{type(exc).__name__}: {exc}"[:1000]
            db.commit()
            log.error("ingest_failed", job=job_id, error=str(exc)[:300])
