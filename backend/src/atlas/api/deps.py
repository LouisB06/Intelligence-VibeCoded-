"""FastAPI dependencies: settings, DB session, authentication, RBAC."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from atlas.core.config import Settings
from atlas.core.errors import AuthenticationError, PermissionDeniedError
from atlas.db.models import User
from atlas.security.rbac import has_permission
from atlas.security.tokens import decode_access_token

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_db(request: Request):  # type: ignore[no-untyped-def]
    factory = request.app.state.session_factory
    with factory() as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


DbSession = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]


@dataclass(frozen=True)
class Principal:
    id: str
    username: str
    role: str


def get_principal(
    request: Request, db: DbSession, settings: SettingsDep, token: Annotated[str | None, Depends(oauth2)]
) -> Principal:
    if not token:
        raise AuthenticationError("missing bearer token")
    claims = decode_access_token(settings, token)
    user = db.get(User, claims["sub"])
    if user is None or not user.is_active:  # re-check on every request: revocation without token blacklist
        raise AuthenticationError("account not found or disabled")
    request.state.principal = Principal(user.id, user.username, user.role)
    return request.state.principal  # type: ignore[no-any-return]


CurrentUser = Annotated[Principal, Depends(get_principal)]


def require(permission: str) -> Callable[..., Principal]:
    def dep(user: CurrentUser) -> Principal:
        if not has_permission(user.role, permission):
            raise PermissionDeniedError(f"role {user.role!r} lacks permission {permission!r}")
        return user

    return dep
