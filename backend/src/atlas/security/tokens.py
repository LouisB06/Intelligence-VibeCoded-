from __future__ import annotations

from datetime import timedelta
from typing import Any

import jwt

from atlas.core.config import Settings
from atlas.core.errors import AuthenticationError
from atlas.core.ids import utcnow


def create_access_token(settings: Settings, *, user_id: str, username: str, role: str) -> tuple[str, int]:
    now = utcnow()
    ttl = timedelta(minutes=settings.access_token_minutes)
    claims = {"sub": user_id, "usr": username, "role": role, "iat": now, "exp": now + ttl, "iss": "atlas"}
    token = jwt.encode(claims, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm)
    return token, int(ttl.total_seconds())


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer="atlas",
            options={"require": ["exp", "sub", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("invalid or expired token") from exc
