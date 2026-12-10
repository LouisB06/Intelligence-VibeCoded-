"""Request/response DTOs. All inputs forbid unknown fields."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class MeResponse(BaseModel):
    id: str
    username: str
    role: str
    permissions: list[str]


class ValidateEntityRequest(_In):
    entity_type: str = Field(max_length=64)
    properties: dict[str, Any]


class ValidateRelationshipRequest(_In):
    rel_type: str = Field(max_length=64)
    source_type: str = Field(max_length=64)
    target_type: str = Field(max_length=64)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    confidence: float | None = None
    confidence_method: str | None = Field(default=None, max_length=128)
    epistemic_status: str = "UNKNOWN"
    evidence_count: int = Field(default=0, ge=0)
    properties: dict[str, Any] = Field(default_factory=dict)


class ValidationResponse(BaseModel):
    valid: bool
    ontology_version: str
    issues: list[dict[str, str]]


class ProblemDetail(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None
