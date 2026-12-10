"""Structured domain errors, rendered as RFC 7807 problem+json by the API layer."""

from __future__ import annotations

from typing import Any


class AtlasError(Exception):
    status = 500
    title = "Internal error"

    def __init__(self, detail: str, *, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = errors


class NotFoundError(AtlasError):
    status = 404
    title = "Not found"


class ValidationFailure(AtlasError):
    status = 422
    title = "Validation failed"


class ConflictError(AtlasError):
    status = 409
    title = "Conflict"


class AuthenticationError(AtlasError):
    status = 401
    title = "Authentication required"


class PermissionDeniedError(AtlasError):
    status = 403
    title = "Permission denied"


class RateLimitedError(AtlasError):
    status = 429
    title = "Rate limit exceeded"
