"""Role → permission mapping (see docs/API_CONTRACTS.md)."""

from __future__ import annotations

_VIEWER = frozenset({"dataset:read", "entity:read", "ontology:read", "search:read"})
_ANALYST = _VIEWER | {
    "investigation:write",
    "entity:resolve",
    "ingest:run",
    "anomaly:review",
    "sim:run",
}
_REVIEWER = _ANALYST | {"entity:merge:approve", "agent:approve", "report:approve"}
_ADMIN = _REVIEWER | {"ontology:write", "audit:read", "system:read", "user:admin"}

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset(_VIEWER),
    "analyst": frozenset(_ANALYST),
    "reviewer": frozenset(_REVIEWER),
    "admin": frozenset(_ADMIN),
}


def permissions_for(role: str) -> frozenset[str]:
    return ROLE_PERMISSIONS.get(role, frozenset())


def has_permission(role: str, permission: str) -> bool:
    return permission in permissions_for(role)
