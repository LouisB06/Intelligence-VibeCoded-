from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from atlas.core.config import Settings
from atlas.core.errors import AuthenticationError
from atlas.db.models import AuditLog
from atlas.security.audit import verify_chain, write_audit
from atlas.security.passwords import hash_password, verify_password
from atlas.security.ratelimit import InMemoryRateLimiter
from atlas.security.rbac import has_permission, permissions_for
from atlas.security.tokens import create_access_token, decode_access_token


def test_password_roundtrip() -> None:
    h = hash_password("s3cret-pass")
    assert verify_password("s3cret-pass", h) and not verify_password("nope", h)
    assert not verify_password("x", "not-a-hash")


def test_token_roundtrip_and_tamper() -> None:
    s = Settings(env="test")
    tok, ttl = create_access_token(s, user_id="u1", username="a", role="analyst")
    assert ttl == 3600 and decode_access_token(s, tok)["role"] == "analyst"
    with pytest.raises(AuthenticationError):
        decode_access_token(s, tok[:-2] + "xx")
    with pytest.raises(AuthenticationError):
        decode_access_token(Settings(env="test", jwt_secret="another-secret-0123456789abcdef0123"), tok)  # type: ignore[arg-type]


def test_production_rejects_default_secret() -> None:
    with pytest.raises(ValueError):
        Settings(env="production")


def test_rbac_is_monotonic() -> None:
    assert (
        permissions_for("viewer") < permissions_for("analyst") < permissions_for("reviewer") < permissions_for("admin")
    )
    assert has_permission("admin", "ontology:write") and not has_permission("analyst", "ontology:write")
    assert permissions_for("unknown-role") == frozenset()


def test_rate_limiter_refills() -> None:
    now = [0.0]
    rl = InMemoryRateLimiter(60, clock=lambda: now[0])  # 1 token/s, burst 60
    assert all(rl.allow("k")[0] for _ in range(60))
    ok, retry = rl.allow("k")
    assert not ok and 0 < retry <= 1.0
    assert rl.allow("other")[0]  # keys are independent
    now[0] += 2.0
    assert rl.allow("k")[0]


def test_audit_chain_valid_and_tamper_detected(db: Session) -> None:
    for i in range(5):
        write_audit(db, action="test.event", actor_name="t", detail={"i": i})
    db.commit()
    assert verify_chain(db).ok and verify_chain(db).checked == 5

    row = db.get(AuditLog, 3)
    assert row is not None
    row.detail = {"i": 999}
    db.commit()
    res = verify_chain(db)
    assert not res.ok and res.first_bad_id == 3
