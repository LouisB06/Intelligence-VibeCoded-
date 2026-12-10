"""Persistence for ontology versions."""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from atlas.core.errors import NotFoundError, ValidationFailure
from atlas.db.models import OntologyVersion
from atlas.ontology.default_ontology import DEFAULT_ONTOLOGY
from atlas.ontology.models import Ontology
from atlas.ontology.validation import check_version_bump, ontology_hash


def ensure_default_ontology(db: Session) -> OntologyVersion:
    active = db.execute(select(OntologyVersion).where(OntologyVersion.is_active)).scalar_one_or_none()
    if active:
        return active
    row = OntologyVersion(
        version=DEFAULT_ONTOLOGY.version,
        is_active=True,
        created_by="system",
        changelog=DEFAULT_ONTOLOGY.changelog,
        definition=DEFAULT_ONTOLOGY.model_dump(mode="json"),
        content_hash=ontology_hash(DEFAULT_ONTOLOGY),
    )
    db.add(row)
    db.flush()
    return row


def load_active(db: Session) -> tuple[OntologyVersion, Ontology]:
    row = ensure_default_ontology(db)
    return row, Ontology.model_validate(row.definition)


def publish_version(db: Session, new: Ontology, *, created_by: str) -> OntologyVersion:
    """Create and activate a new ontology version, enforcing semver rules. Old versions are immutable."""
    row, current = load_active(db)
    if db.execute(select(OntologyVersion).where(OntologyVersion.version == new.version)).scalar_one_or_none():
        raise ValidationFailure(f"ontology version {new.version} already exists")
    issues = check_version_bump(current, new)
    if issues:
        raise ValidationFailure("invalid ontology version", errors=[i.as_dict() for i in issues])
    db.execute(update(OntologyVersion).values(is_active=False))
    created = OntologyVersion(
        version=new.version,
        is_active=True,
        created_by=created_by,
        changelog=new.changelog,
        definition=new.model_dump(mode="json"),
        content_hash=ontology_hash(new),
    )
    db.add(created)
    db.flush()
    return created


def get_version(db: Session, version: str) -> OntologyVersion:
    row = db.execute(select(OntologyVersion).where(OntologyVersion.version == version)).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"ontology version {version} not found")
    return row
