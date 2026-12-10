from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, require
from atlas.api.schemas import ValidateEntityRequest, ValidateRelationshipRequest, ValidationResponse
from atlas.core.errors import ValidationFailure
from atlas.db.models import OntologyVersion
from atlas.ontology import Ontology, OntologyValidator
from atlas.ontology.service import get_version, load_active, publish_version
from atlas.security.audit import write_audit

router = APIRouter(prefix="/ontology", tags=["ontology"])


def _summary(v: OntologyVersion) -> dict[str, Any]:
    return {
        "version": v.version,
        "is_active": v.is_active,
        "created_at": v.created_at,
        "created_by": v.created_by,
        "changelog": v.changelog,
        "content_hash": v.content_hash,
    }


@router.get("")
def active(db: DbSession, _: Principal = Depends(require("ontology:read"))) -> dict[str, Any]:
    row, onto = load_active(db)
    return {**_summary(row), "definition": onto.model_dump(mode="json")}


@router.get("/versions")
def versions(db: DbSession, _: Principal = Depends(require("ontology:read"))) -> list[dict[str, Any]]:
    rows = db.execute(select(OntologyVersion).order_by(OntologyVersion.created_at.desc())).scalars()
    return [_summary(v) for v in rows]


@router.get("/versions/{version}")
def one_version(version: str, db: DbSession, _: Principal = Depends(require("ontology:read"))) -> dict[str, Any]:
    row = get_version(db, version)
    return {**_summary(row), "definition": row.definition}


@router.post("/versions", status_code=201)
def create_version(
    body: dict[str, Any], request: Request, db: DbSession, user: Principal = Depends(require("ontology:write"))
) -> dict[str, Any]:
    try:
        new = Ontology.model_validate(body)
    except ValueError as exc:
        raise ValidationFailure("ontology definition is invalid", errors=[{"message": str(exc)}]) from exc
    row = publish_version(db, new, created_by=user.username)
    write_audit(
        db,
        action="ontology.publish",
        actor_id=user.id,
        actor_name=user.username,
        target_type="ontology_version",
        target_id=row.id,
        detail={"version": row.version, "hash": row.content_hash},
        request_id=getattr(request.state, "request_id", None),
    )
    return _summary(row)


@router.post("/validate/entity", response_model=ValidationResponse)
def validate_entity(
    body: ValidateEntityRequest, db: DbSession, _: Principal = Depends(require("ontology:read"))
) -> ValidationResponse:
    row, onto = load_active(db)
    issues = OntologyValidator(onto).validate_entity(body.entity_type, body.properties)
    return ValidationResponse(valid=not issues, ontology_version=row.version, issues=[i.as_dict() for i in issues])


@router.post("/validate/relationship", response_model=ValidationResponse)
def validate_relationship(
    body: ValidateRelationshipRequest, db: DbSession, _: Principal = Depends(require("ontology:read"))
) -> ValidationResponse:
    row, onto = load_active(db)
    issues = OntologyValidator(onto).validate_relationship(**body.model_dump())
    return ValidationResponse(valid=not issues, ontology_version=row.version, issues=[i.as_dict() for i in issues])
