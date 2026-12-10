from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, Field, StringConstraints

from atlas.api.deps import DbSession, Principal, SettingsDep, require
from atlas.collect.gleif import GLEIF_MAPPING, HOST, LICENCE, iter_gleif
from atlas.core.errors import PermissionDeniedError
from atlas.ingest.pipeline import run_job
from atlas.ingest.service import create_job, get_or_create_dataset, get_or_create_source
from atlas.security.access import require_dataset
from atlas.security.audit import write_audit

router = APIRouter(prefix="/collect", tags=["collect"])


class GleifRequest(BaseModel):
    country: Annotated[str, StringConstraints(min_length=2, max_length=2, pattern="^[A-Za-z]{2}$")]
    max_records: int = Field(500, ge=1, le=20_000)
    dataset: str = Field("gleif-open-data", min_length=1, max_length=128)


@router.post("/gleif", status_code=202)
def collect_gleif(
    body: GleifRequest,
    db: DbSession,
    settings: SettingsDep,
    bg: BackgroundTasks,
    request: Request,
    user: Principal = Depends(require("ingest:run")),
) -> dict[str, Any]:
    """Pull company records from the official GLEIF open-data API (CC0). Bounded by country and max_records."""
    if HOST not in settings.collect_allowed_hosts:
        raise PermissionDeniedError(f"{HOST} is not in ATLAS_COLLECT_ALLOWED_HOSTS")
    ds = get_or_create_dataset(
        db,
        body.dataset,
        origin="SOURCE",
        owner_id=user.id,
        description=f"Real public data from the GLEIF LEI registry. Licence: {LICENCE}",
    )
    require_dataset(db, user.id, user.role, ds.id, "WRITE")
    src = get_or_create_source(
        db,
        "gleif/lei-records",
        "REST",
        uri="https://api.gleif.org/api/v1/lei-records",
        config={"licence": LICENCE, "country": body.country.upper()},
    )
    job = create_job(
        db,
        source=src,
        dataset=ds,
        mapping=GLEIF_MAPPING,
        created_by=user.id,
        extra={
            "collector": "gleif",
            "country": body.country.upper(),
            "max_records": body.max_records,
            "licence": LICENCE,
        },
    )
    write_audit(
        db,
        action="collect.gleif",
        actor_id=user.id,
        actor_name=user.username,
        target_type="ingestion_job",
        target_id=job.id,
        detail={"country": body.country.upper(), "max_records": body.max_records},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    sf, job_id, country, n = request.app.state.session_factory, job.id, body.country, body.max_records
    bg.add_task(run_job, sf, settings, job_id, lambda: iter_gleif(country, n))
    return {"job_id": job_id, "dataset_id": ds.id, "licence": LICENCE, "origin": "SOURCE"}
