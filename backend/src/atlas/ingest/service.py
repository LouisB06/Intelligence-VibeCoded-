"""Orchestration helpers shared by the API and the synthetic loader."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from atlas.core.config import Settings
from atlas.core.errors import ConflictError
from atlas.db.models import Dataset, DatasetPermission, DataSource, IngestionJob
from atlas.ingest.mapping import SourceMapping
from atlas.ingest.parsers import ParsedRow, iter_file
from atlas.ingest.pipeline import run_job
from atlas.synth.generator import SynthConfig, generate
from atlas.synth.io import FILES, write_world


def get_or_create_dataset(
    db: Session, name: str, *, origin: str, owner_id: str | None, description: str = ""
) -> Dataset:
    ds = db.execute(select(Dataset).where(Dataset.name == name)).scalar_one_or_none()
    if ds is None:
        ds = Dataset(name=name, origin=origin, description=description)
        db.add(ds)
        db.flush()
        if owner_id:
            db.add(DatasetPermission(dataset_id=ds.id, user_id=owner_id, level="ADMIN"))
    elif ds.origin != origin:
        raise ConflictError(f"dataset {name!r} already exists with origin {ds.origin}")
    return ds


def get_or_create_source(
    db: Session, name: str, kind: str, uri: str | None = None, config: dict[str, Any] | None = None
) -> DataSource:
    src = db.execute(select(DataSource).where(DataSource.name == name)).scalar_one_or_none()
    if src is None:
        src = DataSource(name=name, kind=kind, uri=uri, config=config or {})
        db.add(src)
        db.flush()
    return src


def create_job(
    db: Session,
    *,
    source: DataSource,
    dataset: Dataset,
    mapping: SourceMapping,
    created_by: str | None,
    extra: dict[str, Any] | None = None,
) -> IngestionJob:
    job = IngestionJob(
        source_id=source.id,
        dataset_id=dataset.id,
        status="QUEUED",
        created_by=created_by,
        config={"mapping": mapping.model_dump(mode="json"), **(extra or {})},
    )
    db.add(job)
    db.flush()
    return job


# ----------------------------------------------------------------------------- synthetic
def _m(**kw: Any) -> SourceMapping:
    return SourceMapping(**kw)


SYNTH_MAPPINGS: dict[str, SourceMapping] = {
    "locations": _m(
        kind="entity",
        entity_type="Location",
        id_field="record_id",
        fields={
            "name": "name",
            "location_kind": "location_kind",
            "latitude": "latitude",
            "longitude": "longitude",
            "country": "country",
            "address": "address",
            "postcode": "postcode",
        },
    ),
    "civil_registry": _m(
        kind="entity",
        entity_type="Person",
        id_field="record_id",
        fields={
            "name": "full_name",
            "date_of_birth": "dob",
            "nationality": "nationality",
            "national_id": "national_id",
            "email": "email",
            "phone": "phone",
            "address": "address",
        },
    ),
    "hr_feed": _m(
        kind="entity",
        entity_type="Person",
        id_field="record_id",
        compose={"name": ["given_name", "family_name"]},
        fields={
            "date_of_birth": "birth_date",
            "email": "email",
            "phone": "mobile",
            "address": "home_address",
            "national_id": "national_id",
        },
    ),
    "corporate_registry": _m(
        kind="entity",
        type_field="entity_kind",
        type_map={"Company": "Company", "Organisation": "Organisation"},
        id_field="record_id",
        fields={"name": "legal_name", "registration_id": "registration_id", "address": "registered_address"},
        fields_by_type={
            "Company": {
                "name": "legal_name",
                "registration_id": "registration_id",
                "jurisdiction": "jurisdiction",
                "sector": "sector",
                "incorporated": "incorporated",
                "address": "registered_address",
                "status": "status",
            },
            "Organisation": {
                "name": "legal_name",
                "registration_id": "registration_id",
                "country": "jurisdiction",
                "founded": "incorporated",
                "address": "registered_address",
            },
        },
    ),
    "supplier_master": _m(
        kind="entity",
        entity_type="Supplier",
        id_field="record_id",
        fields={
            "name": "supplier_name",
            "sector": "sector",
            "country": "country",
            "registration_id": "reg_no",
            "address": "address",
            "lead_time_days": "lead_time_days",
        },
    ),
    "infrastructure": _m(
        kind="entity",
        entity_type="Infrastructure",
        id_field="record_id",
        fields={
            "name": "name",
            "infra_kind": "infra_kind",
            "capacity": "capacity",
            "latitude": "latitude",
            "longitude": "longitude",
            "criticality": "criticality",
        },
    ),
    "assets": _m(
        kind="entity",
        entity_type="Asset",
        id_field="record_id",
        fields={
            "name": "name",
            "asset_kind": "asset_kind",
            "identifier": "identifier",
            "value_estimate": "value_estimate",
            "currency": "currency",
        },
    ),
    "events": _m(
        kind="entity",
        entity_type="Event",
        id_field="record_id",
        fields={"name": "title", "event_kind": "event_kind", "occurred_at": "occurred_at"},
    ),
    "transactions": _m(
        kind="entity",
        entity_type="Transaction",
        id_field="record_id",
        fields={
            "amount": "amount",
            "currency": "currency",
            "occurred_at": "occurred_at",
            "reference": "reference",
            "channel": "channel",
        },
    ),
}
_REL = dict(
    kind="relationship",
    id_field="rel_id",
    rel_type_field="rel_type",
    source_ref_field="source_ref",
    target_ref_field="target_ref",
    valid_from_field="valid_from",
    valid_to_field="valid_to",
    recorded_at_field="reported_at",
    claim_status_field="claim_status",
    property_fields={
        "share_pct": "share_pct",
        "title": "title",
        "commodity": "commodity",
        "volume": "volume",
        "role": "role",
    },
)
SYNTH_REL_MAPPINGS: dict[str, SourceMapping] = {
    "ownership_filings": _m(**_REL),
    "operations_feed": _m(**_REL),
    "events:location_links": _m(
        kind="relationship",
        id_field="record_id",
        rel_type="LOCATED_AT",
        source_ref_field="record_id",
        target_ref_field="location_ref",
        recorded_at_field="reported_at",
    ),
}
SYNTH_DOC_MAPPING = _m(
    kind="document", id_field="record_id", title_field="title", text_field="text", published_field="published_at"
)


@dataclass
class JobSpec:
    job_id: str
    file: Path
    fmt: str
    truth: bool


def plan_synthetic(
    db: Session, settings: Settings, cfg: SynthConfig, *, user_id: str | None, dataset_name: str = "synthetic-core"
) -> tuple[list[JobSpec], dict[str, Any]]:
    """Generate the world to disk and create (QUEUED) jobs in dependency order: entities → relationships → documents."""
    world = generate(cfg)
    out = Path(settings.data_dir) / "synthetic" / f"seed{cfg.seed}-persons{cfg.n_persons}-orgs{cfg.n_orgs}"
    manifest = write_world(world, out)
    ds = get_or_create_dataset(
        db,
        dataset_name,
        origin="SYNTHETIC",
        owner_id=user_id,
        description="SYNTHETIC data generated by atlas.synth — fictional entities",
    )
    specs: list[JobSpec] = []

    def add(src_name: str, file_key: str, mapping: SourceMapping, truth: bool) -> None:
        fname, fmt = FILES[file_key]
        src = get_or_create_source(
            db,
            f"synthetic/{src_name}",
            "SYNTHETIC",
            uri=str(out / fname),
            config={"format": fmt, "synthetic": True, "seed": cfg.seed},
        )
        job = create_job(
            db,
            source=src,
            dataset=ds,
            mapping=mapping,
            created_by=user_id,
            extra={"synthetic": True, "file": fname, "seed": cfg.seed},
        )
        specs.append(JobSpec(job.id, out / fname, fmt, truth))

    for name, mp in SYNTH_MAPPINGS.items():
        add(name, name, mp, True)
    for name, mp in SYNTH_REL_MAPPINGS.items():
        add(name, name.split(":")[0], mp, False)
    add("documents", "documents", SYNTH_DOC_MAPPING, False)
    return specs, manifest


def run_plan(sf: sessionmaker[Session], settings: Settings, specs: list[JobSpec]) -> None:
    truth: dict[str, str] | None = None
    for spec in specs:
        if spec.truth and truth is None:
            truth = json.loads((spec.file.parent / "truth.json").read_text())["record_truth"]
        fn: Callable[[], Iterator[ParsedRow]] = lambda s=spec: iter_file(s.file, s.fmt)  # type: ignore[misc]  # noqa: E731
        run_job(sf, settings, spec.job_id, fn, truth=truth if spec.truth else None)
    _store_planted(sf, specs)


def _store_planted(sf: sessionmaker[Session], specs: list[JobSpec]) -> None:
    """Keep the planted-anomaly ground truth with the dataset so detection can be evaluated later (SYNTHETIC data only)."""
    from atlas.db.models import IngestionJob, ModelEvaluation

    if not specs:
        return
    planted = json.loads((specs[0].file.parent / "truth.json").read_text()).get("planted_anomalies", [])
    with sf() as db:
        job = db.get(IngestionJob, specs[0].job_id)
        if job is None:
            return
        db.add(
            ModelEvaluation(
                model="synthetic-ground-truth",
                version="1",
                metric="planted_anomalies",
                value=float(len(planted)),
                dataset=job.dataset_id,
                detail={"planted": planted},
            )
        )
        db.commit()
