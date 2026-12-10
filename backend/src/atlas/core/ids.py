"""Identifiers and clock (injectable for deterministic tests)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime


def new_id() -> str:
    """Opaque 32-char hex id; portable across Postgres and SQLite."""
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)
