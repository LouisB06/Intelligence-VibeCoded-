"""SQLAlchemy models — see docs/DATABASE_SCHEMA.md.

Conventions
* ids are opaque 32-char hex strings (portable across dialects)
* every timestamp is tz-aware UTC
* epistemic columns are constrained at the database level
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from atlas.core.ids import new_id, utcnow
from atlas.db.base import Base
from atlas.db.types import JSONType, UTCDateTime

EPISTEMIC = ("VERIFIED", "INFERRED", "HYPOTHESIS", "UNKNOWN")
ORIGINS = ("SOURCE", "SYNTHETIC", "SIMULATED")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def _pk() -> Mapped[str]:
    return mapped_column(String(32), primary_key=True, default=new_id)


def _ts(**kw: Any) -> Mapped[datetime]:
    return mapped_column(UTCDateTime, default=utcnow, **kw)


# ----------------------------------------------------------------- governance
class User(Base):
    __tablename__ = "app_user"
    __table_args__ = (CheckConstraint(_in("role", ("admin", "analyst", "reviewer", "viewer")), name="role"),)

    id: Mapped[str] = _pk()
    username: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="viewer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _ts()


class Dataset(Base):
    __tablename__ = "dataset"
    __table_args__ = (CheckConstraint(_in("origin", ORIGINS), name="origin"),)

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")
    classification: Mapped[str] = mapped_column(String(32), default="UNCLASSIFIED")
    created_at: Mapped[datetime] = _ts()


class DatasetPermission(Base):
    __tablename__ = "dataset_permission"
    __table_args__ = (CheckConstraint(_in("level", ("READ", "WRITE", "ADMIN")), name="level"),)

    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    level: Mapped[str] = mapped_column(String(8), default="READ")


class DataSource(Base):
    __tablename__ = "data_source"
    __table_args__ = (
        CheckConstraint(_in("kind", ("CSV", "JSON", "XML", "PDF", "REST", "DB", "SYNTHETIC")), name="kind"),
        CheckConstraint("reliability_alpha > 0 AND reliability_beta > 0", name="beta_prior_positive"),
    )

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(128), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    uri: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    # Beta(alpha, beta) prior over the probability this source's assertions are correct.
    reliability_alpha: Mapped[float] = mapped_column(Float, default=1.0)
    reliability_beta: Mapped[float] = mapped_column(Float, default=1.0)
    created_at: Mapped[datetime] = _ts()


class IngestionJob(Base):
    __tablename__ = "ingestion_job"
    __table_args__ = (
        CheckConstraint(_in("status", ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED")), name="status"),
    )

    id: Mapped[str] = _pk()
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"))
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", index=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    records_total: Mapped[int] = mapped_column(Integer, default=0)
    records_accepted: Mapped[int] = mapped_column(Integer, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, default=0)
    records_duplicate: Mapped[int] = mapped_column(Integer, default=0)  # exact re-ingest of an identical record
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # mapping used (reproducibility)
    created_by: Mapped[str | None] = mapped_column(String(64))
    quality_score: Mapped[float | None] = mapped_column(Float)
    schema_fingerprint: Mapped[str | None] = mapped_column(String(64))
    error_summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()


class IngestionError(Base):
    __tablename__ = "ingestion_error"

    id: Mapped[str] = _pk()
    job_id: Mapped[str] = mapped_column(ForeignKey("ingestion_job.id", ondelete="CASCADE"), index=True)
    row_ref: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    raw_excerpt: Mapped[str | None] = mapped_column(Text)


class RawRecord(Base):
    """Immutable ingested record. Source + ingestion timestamp are mandatory (NOT NULL)."""

    __tablename__ = "raw_record"
    __table_args__ = (UniqueConstraint("source_id", "content_hash", name="uq_raw_record_source_hash"),)

    id: Mapped[str] = _pk()
    job_id: Mapped[str] = mapped_column(ForeignKey("ingestion_job.id"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    external_id: Mapped[str | None] = mapped_column(String(128), index=True)  # id within the source system
    content_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)
    normalized: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    quality_score: Mapped[float | None] = mapped_column(Float)


class AuditLog(Base):
    """Append-only, hash-chained. ``hash = sha256(prev_hash || canonical(entry))``."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    actor_id: Mapped[str | None] = mapped_column(String(32))
    actor_name: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str | None] = mapped_column(String(64))
    target_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    request_id: Mapped[str | None] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


# ------------------------------------------------------------------- ontology
class OntologyVersion(Base):
    __tablename__ = "ontology_version"

    id: Mapped[str] = _pk()
    version: Mapped[str] = mapped_column(String(32), unique=True)
    created_at: Mapped[datetime] = _ts()
    created_by: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    changelog: Mapped[str] = mapped_column(Text, default="")
    definition: Mapped[dict[str, Any]] = mapped_column(JSONType)
    content_hash: Mapped[str] = mapped_column(String(64))


# ------------------------------------------------------------ entities & facts
class Entity(Base):
    __tablename__ = "entity"
    __table_args__ = (
        CheckConstraint(_in("epistemic_status", EPISTEMIC), name="epistemic"),
        CheckConstraint(_in("origin", ORIGINS), name="origin"),
        Index("ix_entity_type_name", "entity_type", "canonical_name"),
    )

    id: Mapped[str] = _pk()
    entity_type: Mapped[str] = mapped_column(String(32), index=True)
    canonical_name: Mapped[str] = mapped_column(String(255))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"), index=True)
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")
    epistemic_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    ontology_version_id: Mapped[str | None] = mapped_column(ForeignKey("ontology_version.id"))
    merged_into_id: Mapped[str | None] = mapped_column(ForeignKey("entity.id"))
    created_at: Mapped[datetime] = _ts()


class EntityMention(Base):
    __tablename__ = "entity_mention"

    id: Mapped[str] = _pk()
    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id", ondelete="CASCADE"), index=True)
    raw_record_id: Mapped[str] = mapped_column(ForeignKey("raw_record.id"))
    name_as_written: Mapped[str] = mapped_column(String(255))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    extraction_method: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        CheckConstraint(_in("kind", ("RECORD", "DOCUMENT", "OBSERVATION", "DERIVATION", "ANALYST")), name="kind"),
    )

    id: Mapped[str] = _pk()
    kind: Mapped[str] = mapped_column(String(16))
    raw_record_id: Mapped[str | None] = mapped_column(ForeignKey("raw_record.id"))
    source_id: Mapped[str | None] = mapped_column(ForeignKey("data_source.id"))
    excerpt: Mapped[str] = mapped_column(Text, default="")
    reliability: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = _ts()
    created_by: Mapped[str | None] = mapped_column(String(64))


class Relationship(Base):
    """Bitemporal, immutable. Corrections set ``superseded_at`` and insert a new row."""

    __tablename__ = "relationship"
    __table_args__ = (
        CheckConstraint(_in("epistemic_status", EPISTEMIC), name="epistemic"),
        CheckConstraint(_in("origin", ORIGINS), name="origin"),
        CheckConstraint("valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from", name="valid_range"),
        CheckConstraint("confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"),
        CheckConstraint("confidence IS NULL OR confidence_method IS NOT NULL", name="confidence_has_method"),
        CheckConstraint("superseded_at IS NULL OR superseded_at >= recorded_at", name="tx_range"),
        Index(
            "ix_rel_current",
            "source_entity_id",
            "target_entity_id",
            sqlite_where=text("superseded_at IS NULL"),
            postgresql_where=text("superseded_at IS NULL"),
        ),
        Index("ix_rel_type_valid", "rel_type", "valid_from"),
    )

    id: Mapped[str] = _pk()
    rel_type: Mapped[str] = mapped_column(String(32))
    source_entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    target_entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    properties: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    valid_from: Mapped[datetime | None] = mapped_column(UTCDateTime)
    valid_to: Mapped[datetime | None] = mapped_column(UTCDateTime)
    recorded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("relationship.id"))
    confidence: Mapped[float | None] = mapped_column(Float)
    confidence_method: Mapped[str | None] = mapped_column(String(64))
    epistemic_status: Mapped[str] = mapped_column(String(16), default="UNKNOWN")
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")
    source_id: Mapped[str | None] = mapped_column(ForeignKey("data_source.id"))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"))


class RelationshipEvidence(Base):
    __tablename__ = "relationship_evidence"

    relationship_id: Mapped[str] = mapped_column(ForeignKey("relationship.id", ondelete="CASCADE"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"), primary_key=True)
    supports: Mapped[bool] = mapped_column(Boolean, default=True)  # False = contradicting
    weight: Mapped[float | None] = mapped_column(Float)


class Event(Base):
    __tablename__ = "event"
    __table_args__ = (CheckConstraint(_in("origin", ORIGINS), name="origin"),)

    id: Mapped[str] = _pk()
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    occurred_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)  # valid time
    recorded_at: Mapped[datetime] = _ts()  # transaction time
    location_entity_id: Mapped[str | None] = mapped_column(ForeignKey("entity.id"))
    description: Mapped[str] = mapped_column(Text, default="")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"))


class Document(Base):
    __tablename__ = "document"
    __table_args__ = (CheckConstraint(_in("origin", ORIGINS), name="origin"),)

    id: Mapped[str] = _pk()
    title: Mapped[str] = mapped_column(String(512))
    text: Mapped[str] = mapped_column(Text, default="")
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"))
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ingested_at: Mapped[datetime] = _ts()
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")
    content_hash: Mapped[str] = mapped_column(String(64))


class SyntheticTruth(Base):
    """Ground-truth label for synthetic entities (never consulted by ER itself; used only for evaluation)."""

    __tablename__ = "synthetic_truth"

    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id", ondelete="CASCADE"), primary_key=True)
    true_id: Mapped[str] = mapped_column(String(32), index=True)


# ---------------------------------------------------------- entity resolution
class ERCandidate(Base):
    __tablename__ = "er_candidate"
    __table_args__ = (
        CheckConstraint(_in("status", ("PENDING", "CONFIRMED", "REJECTED", "DEFERRED")), name="status"),
        CheckConstraint("entity_a_id < entity_b_id", name="ordered_pair"),
        UniqueConstraint("entity_a_id", "entity_b_id", "model_version", name="uq_er_pair"),
        Index("ix_er_status_score", "status", "score"),
    )

    id: Mapped[str] = _pk()
    entity_a_id: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    entity_b_id: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    score: Mapped[float] = mapped_column(Float)  # summed log2 likelihood ratio
    posterior: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    model_version: Mapped[str] = mapped_column(String(64))
    explanation: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    decision_note: Mapped[str | None] = mapped_column(Text)


class ERRun(Base):
    """One execution of the entity-resolution engine (runs in the background; the UI polls this row)."""

    __tablename__ = "er_run"
    __table_args__ = (CheckConstraint(_in("status", ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED")), name="status"),)

    id: Mapped[str] = _pk()
    status: Mapped[str] = mapped_column(String(16), default="QUEUED")
    dataset_id: Mapped[str] = mapped_column(ForeignKey("dataset.id"))
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(Text)


class ERMerge(Base):
    __tablename__ = "er_merge"

    id: Mapped[str] = _pk()
    survivor_id: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    merged_id: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    candidate_id: Mapped[str | None] = mapped_column(ForeignKey("er_candidate.id"))
    created_at: Mapped[datetime] = _ts()
    created_by: Mapped[str | None] = mapped_column(String(64))
    reverted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# -------------------------------------------------------------------- anomaly
class Anomaly(Base):
    __tablename__ = "anomaly"
    __table_args__ = (
        CheckConstraint(_in("severity", ("LOW", "MEDIUM", "HIGH", "CRITICAL")), name="severity"),
        CheckConstraint(_in("status", ("NEW", "INVESTIGATING", "DISMISSED", "ESCALATED")), name="status"),
    )

    id: Mapped[str] = _pk()
    method: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    confidence: Mapped[float | None] = mapped_column(Float)
    confidence_method: Mapped[str | None] = mapped_column(String(128))
    explanation: Mapped[str] = mapped_column(Text)
    entities: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    observations: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    detected_at: Mapped[datetime] = _ts()
    status: Mapped[str] = mapped_column(String(16), default="NEW")
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16), default="SOURCE")


# --------------------------------------------------------------- investigations
class Investigation(Base):
    __tablename__ = "investigation"
    __table_args__ = (
        CheckConstraint(
            _in("status", ("DRAFT", "RUNNING", "AWAITING_APPROVAL", "COMPLETED", "FAILED", "CANCELLED")),
            name="status",
        ),
    )

    id: Mapped[str] = _pk()
    title: Mapped[str] = mapped_column(String(255))
    objective: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="DRAFT")
    created_by: Mapped[str] = mapped_column(ForeignKey("app_user.id"))
    created_at: Mapped[datetime] = _ts()
    dataset_scope: Mapped[list[Any]] = mapped_column(JSONType, default=list)


class InvestigationMember(Base):
    __tablename__ = "investigation_member"

    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), default="MEMBER")


class InvestigationTask(Base):
    __tablename__ = "investigation_task"
    __table_args__ = (
        CheckConstraint(
            _in("status", ("PENDING", "READY", "RUNNING", "AWAITING_APPROVAL", "SUCCEEDED", "FAILED", "SKIPPED")),
            name="status",
        ),
        CheckConstraint("attempts <= max_attempts", name="attempts_bound"),
    )

    id: Mapped[str] = _pk()
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id", ondelete="CASCADE"), index=True)
    agent: Mapped[str] = mapped_column(String(64))
    tool: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="PENDING")
    depends_on: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    error: Mapped[str | None] = mapped_column(Text)


class InvestigationEvent(Base):
    __tablename__ = "investigation_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = _ts()
    kind: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class Hypothesis(Base):
    __tablename__ = "hypothesis"
    __table_args__ = (
        CheckConstraint(_in("status", ("OPEN", "SUPPORTED", "REFUTED", "INSUFFICIENT_EVIDENCE")), name="status"),
    )

    id: Mapped[str] = _pk()
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id", ondelete="CASCADE"), index=True)
    statement: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="OPEN")
    created_at: Mapped[datetime] = _ts()


class HypothesisEvidence(Base):
    __tablename__ = "hypothesis_evidence"

    hypothesis_id: Mapped[str] = mapped_column(ForeignKey("hypothesis.id", ondelete="CASCADE"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"), primary_key=True)
    supports: Mapped[bool] = mapped_column(Boolean, default=True)


class Note(Base):
    __tablename__ = "note"

    id: Mapped[str] = _pk()
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("app_user.id"))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _ts()


class Report(Base):
    __tablename__ = "report"

    id: Mapped[str] = _pk()
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigation.id"), index=True)
    generated_at: Mapped[datetime] = _ts()
    content: Mapped[dict[str, Any]] = mapped_column(JSONType)
    content_hash: Mapped[str] = mapped_column(String(64))
    inputs_hash: Mapped[str] = mapped_column(String(64))
    generator_version: Mapped[str] = mapped_column(String(32))


# ----------------------------------------------------------- simulation & ML
class SimulationScenario(Base):
    __tablename__ = "simulation_scenario"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(255))
    network: Mapped[dict[str, Any]] = mapped_column(JSONType)
    disruptions: Mapped[list[Any]] = mapped_column(JSONType, default=list)
    seed: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _ts()


class SimulationRun(Base):
    __tablename__ = "simulation_run"
    __table_args__ = (CheckConstraint("simulated IS TRUE", name="always_simulated"),)

    id: Mapped[str] = _pk()
    scenario_id: Mapped[str] = mapped_column(ForeignKey("simulation_scenario.id", ondelete="CASCADE"))
    results: Mapped[dict[str, Any]] = mapped_column(JSONType)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    params_hash: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = _ts()
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)


class ModelEvaluation(Base):
    __tablename__ = "model_evaluation"

    id: Mapped[str] = _pk()
    model: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[str] = mapped_column(String(64))
    metric: Mapped[str] = mapped_column(String(64))
    value: Mapped[float] = mapped_column(Float)
    dataset: Mapped[str] = mapped_column(String(128))
    computed_at: Mapped[datetime] = _ts()
    detail: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)


class Outbox(Base):
    """Transactional outbox feeding the Neo4j/OpenSearch projectors."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = _ts()
    processed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
