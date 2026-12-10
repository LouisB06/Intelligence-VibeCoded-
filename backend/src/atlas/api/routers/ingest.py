from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, SettingsDep, require
from atlas.core.errors import NotFoundError, ValidationFailure
from atlas.db.models import Dataset, DataSource, IngestionError, IngestionJob
from atlas.ingest.mapping import SourceMapping
from atlas.ingest.parsers import iter_file, sniff_format
from atlas.ingest.pipeline import run_job
from atlas.ingest.profile import detect_schema
from atlas.ingest.service import create_job, get_or_create_dataset, get_or_create_source, plan_synthetic, run_plan
from atlas.ontology.service import load_active
from atlas.security.access import accessible_dataset_ids, require_dataset
from atlas.security.audit import write_audit
from atlas.synth.generator import SynthConfig

router = APIRouter(tags=["ingest"])
SAMPLE_ROWS = 500


async def _save_upload(upload: UploadFile, max_mb: int) -> tuple[Path, str]:
    """Stream to a temp file with a hard size cap; the format comes from content sniffing, not the extension alone."""
    limit = max_mb * 1024 * 1024
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".upload")  # noqa: SIM115  (deleted explicitly by the caller)
    size = 0
    head = b""
    try:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                raise ValidationFailure(f"upload exceeds {max_mb} MB limit")
            if not head:
                head = chunk[:4096]
            tmp.write(chunk)
    except Exception:
        tmp.close()
        Path(tmp.name).unlink(missing_ok=True)
        raise
    tmp.close()
    if size == 0:
        Path(tmp.name).unlink(missing_ok=True)
        raise ValidationFailure("empty upload")
    return Path(tmp.name), sniff_format(head, upload.filename or "")


def _job_dict(j: IngestionJob, source: str | None = None, dataset: str | None = None) -> dict[str, Any]:
    secs = (j.finished_at - j.started_at).total_seconds() if j.started_at and j.finished_at else None
    return {
        "id": j.id,
        "status": j.status,
        "source": source,
        "dataset": dataset,
        "dataset_id": j.dataset_id,
        "records_total": j.records_total,
        "records_accepted": j.records_accepted,
        "records_rejected": j.records_rejected,
        "records_duplicate": j.records_duplicate,
        "quality_score": j.quality_score,
        "started_at": j.started_at,
        "finished_at": j.finished_at,
        "duration_s": secs,
        "throughput_rps": round(j.records_total / secs, 1) if secs and secs > 0 else None,
        "error_summary": j.error_summary,
        "created_at": j.created_at,
    }


@router.post("/ingest/detect-schema")
async def detect(
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    file: Annotated[UploadFile, File()],
    _: Principal = Depends(require("ingest:run")),
) -> dict[str, Any]:
    path, fmt = await _save_upload(file, settings.max_upload_mb)
    try:
        rows = []
        for r in iter_file(path, fmt):
            rows.append(r)
            if len(rows) >= SAMPLE_ROWS:
                break
        _ver, onto = load_active(db)
        out = detect_schema(rows, onto)
        out["format"] = fmt
        out["sampled_rows"] = len(rows)
        return out
    finally:
        path.unlink(missing_ok=True)


@router.post("/ingest/jobs", status_code=202)
async def create_upload_job(
    db: DbSession,
    settings: SettingsDep,
    bg: BackgroundTasks,
    request: Request,
    file: Annotated[UploadFile, File()],
    mapping: Annotated[str, Form()],
    dataset: Annotated[str, Form(min_length=1, max_length=128)],
    user: Principal = Depends(require("ingest:run")),
) -> dict[str, Any]:
    try:
        mp = SourceMapping.model_validate(json.loads(mapping))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValidationFailure(f"invalid mapping: {exc}") from exc
    ds = get_or_create_dataset(db, dataset, origin="SOURCE", owner_id=user.id)
    require_dataset(db, user.id, user.role, ds.id, "WRITE")
    path, fmt = await _save_upload(file, settings.max_upload_mb)
    src = get_or_create_source(
        db,
        f"upload/{file.filename or 'file'}"[:128],
        fmt if fmt in ("CSV", "JSON", "XML", "PDF") else fmt.upper(),
        config={"format": fmt},
    )
    job = create_job(db, source=src, dataset=ds, mapping=mp, created_by=user.id, extra={"format": fmt})
    write_audit(
        db,
        action="ingest.job.create",
        actor_id=user.id,
        actor_name=user.username,
        target_type="ingestion_job",
        target_id=job.id,
        detail={"dataset": dataset, "format": fmt},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    sf = request.app.state.session_factory
    job_id = job.id

    def go() -> None:
        try:
            run_job(sf, settings, job_id, lambda: iter_file(path, fmt))
        finally:
            path.unlink(missing_ok=True)

    bg.add_task(go)
    return _job_dict(job, src.name, ds.name)


class SyntheticRequest(BaseModel):
    seed: int = 42
    scale: float = Field(0.05, gt=0, le=1.0)
    dataset: str = Field("synthetic-core", min_length=1, max_length=128)


@router.post("/ingest/synthetic", status_code=202)
def generate_synthetic(
    body: SyntheticRequest,
    db: DbSession,
    settings: SettingsDep,
    bg: BackgroundTasks,
    request: Request,
    user: Principal = Depends(require("ingest:run")),
) -> dict[str, Any]:
    """Generate the SYNTHETIC world to disk and queue ingestion jobs for it. Everything produced is labelled SYNTHETIC."""
    cfg = SynthConfig(seed=body.seed, scale=body.scale).scaled()
    specs, manifest = plan_synthetic(db, settings, cfg, user_id=user.id, dataset_name=body.dataset)
    write_audit(
        db,
        action="ingest.synthetic.create",
        actor_id=user.id,
        actor_name=user.username,
        target_type="dataset",
        detail={"seed": body.seed, "scale": body.scale, "jobs": len(specs)},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    sf = request.app.state.session_factory
    bg.add_task(run_plan, sf, settings, specs)
    return {"job_ids": [s.job_id for s in specs], "manifest": manifest, "origin": "SYNTHETIC"}


@router.get("/ingest/jobs")
def list_jobs(
    db: DbSession, limit: int = Query(50, ge=1, le=200), user: Principal = Depends(require("dataset:read"))
) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = (
        select(IngestionJob, DataSource.name, Dataset.name)
        .join(DataSource, DataSource.id == IngestionJob.source_id)
        .join(Dataset, Dataset.id == IngestionJob.dataset_id)
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id)
        .limit(limit)
    )
    if allowed is not None:
        q = q.where(IngestionJob.dataset_id.in_(allowed))
    return {"items": [_job_dict(j, s, d) for j, s, d in db.execute(q)]}


def _job(db: DbSession, user: Principal, job_id: str) -> IngestionJob:
    j = db.get(IngestionJob, job_id)
    if j is None:
        raise NotFoundError("job not found")
    require_dataset(db, user.id, user.role, j.dataset_id)
    return j


@router.get("/ingest/jobs/{job_id}")
def get_job(job_id: str, db: DbSession, user: Principal = Depends(require("dataset:read"))) -> dict[str, Any]:
    j = _job(db, user, job_id)
    out = _job_dict(j)
    out["mapping"] = (j.config or {}).get("mapping")
    out["schema_fingerprint"] = j.schema_fingerprint
    return out


@router.get("/ingest/jobs/{job_id}/errors")
def job_errors(
    job_id: str,
    db: DbSession,
    limit: int = Query(100, ge=1, le=1000),
    user: Principal = Depends(require("dataset:read")),
) -> dict[str, Any]:
    _job(db, user, job_id)
    rows = db.execute(
        select(IngestionError).where(IngestionError.job_id == job_id).order_by(IngestionError.id).limit(limit)
    ).scalars()
    return {
        "items": [
            {"row_ref": e.row_ref, "code": e.code, "message": e.message, "raw_excerpt": e.raw_excerpt} for e in rows
        ]
    }


@router.get("/datasets")
def list_datasets(db: DbSession, user: Principal = Depends(require("dataset:read"))) -> dict[str, Any]:
    allowed = accessible_dataset_ids(db, user.id, user.role)
    q = select(Dataset).order_by(Dataset.name)
    if allowed is not None:
        q = q.where(Dataset.id.in_(allowed))
    return {
        "items": [
            {
                "id": d.id,
                "name": d.name,
                "origin": d.origin,
                "classification": d.classification,
                "description": d.description,
            }
            for d in db.execute(q).scalars()
        ]
    }


@router.get("/sources")
def list_sources(db: DbSession, _: Principal = Depends(require("dataset:read"))) -> dict[str, Any]:
    return {
        "items": [
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "uri": s.uri if s.kind != "SYNTHETIC" else None,
                "reliability_alpha": s.reliability_alpha,
                "reliability_beta": s.reliability_beta,
            }
            for s in db.execute(select(DataSource).order_by(DataSource.name)).scalars()
        ]
    }
