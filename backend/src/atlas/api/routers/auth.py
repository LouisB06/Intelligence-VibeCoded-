from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from atlas.api.deps import CurrentUser, DbSession, SettingsDep
from atlas.api.schemas import LoginResponse, MeResponse
from atlas.core.errors import AuthenticationError, RateLimitedError
from atlas.db.models import User
from atlas.security.audit import write_audit
from atlas.security.passwords import hash_password, verify_password
from atlas.security.rbac import permissions_for
from atlas.security.tokens import create_access_token

router = APIRouter(prefix="/auth", tags=["auth"])

# Verifying against a fixed hash for unknown users equalises timing (no username oracle).
_DUMMY_HASH = hash_password("atlas-timing-equaliser")


@router.post("/login", response_model=LoginResponse)
def login(
    request: Request, form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession, settings: SettingsDep
) -> LoginResponse:
    client = request.client.host if request.client else "unknown"
    ok, retry = request.app.state.login_limiter.allow(f"{client}:{form.username.lower()}")
    if not ok:
        raise RateLimitedError(f"too many login attempts; retry in {int(retry) + 1}s")
    user = db.execute(select(User).where(User.username == form.username)).scalar_one_or_none()
    valid = verify_password(form.password, user.password_hash if user else _DUMMY_HASH)
    rid = getattr(request.state, "request_id", None)
    if not (user and user.is_active and valid):
        write_audit(
            db, action="auth.login_failed", actor_name=form.username[:64], request_id=rid, detail={"client": client}
        )
        db.commit()  # persist the audit row even though we are about to raise
        raise AuthenticationError("incorrect username or password")
    token, ttl = create_access_token(settings, user_id=user.id, username=user.username, role=user.role)
    write_audit(db, action="auth.login", actor_id=user.id, actor_name=user.username, request_id=rid)
    return LoginResponse(access_token=token, expires_in=ttl)


@router.get("/me", response_model=MeResponse)
def me(user: CurrentUser) -> MeResponse:
    return MeResponse(
        id=user.id, username=user.username, role=user.role, permissions=sorted(permissions_for(user.role))
    )
