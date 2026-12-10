from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

import atlas.db.models  # noqa: F401
from atlas.api.app import create_app
from atlas.core.config import Settings
from atlas.db.base import Base
from atlas.db.models import User
from atlas.db.session import make_engine
from atlas.security.passwords import hash_password

PASSWORD = "correct-horse-battery"


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        env="test",
        database_url=os.environ.get("ATLAS_TEST_DATABASE_URL", "sqlite+pysqlite://"),
        log_json=False,
        log_level="WARNING",
        rate_limit_per_minute=10_000,
        login_rate_limit_per_minute=1000,
    )


@pytest.fixture()
def engine(settings: Settings) -> Iterator[Engine]:
    eng = make_engine(settings.database_url)
    Base.metadata.drop_all(eng)  # clean slate (matters for the shared Postgres test DB)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def db(engine: Engine) -> Iterator[Session]:
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


@pytest.fixture()
def client(settings: Settings, engine: Engine) -> Iterator[TestClient]:
    app = create_app(settings, engine)
    with TestClient(app) as c:  # runs lifespan -> bootstrap ontology
        with app.state.session_factory() as s:
            for name, role in (("alice_admin", "admin"), ("bob_analyst", "analyst"), ("vic_viewer", "viewer")):
                s.add(User(username=name, role=role, password_hash=hash_password(PASSWORD)))
            s.commit()
        yield c


def login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def admin(client: TestClient) -> dict[str, str]:
    return login(client, "alice_admin")


@pytest.fixture()
def analyst(client: TestClient) -> dict[str, str]:
    return login(client, "bob_analyst")


@pytest.fixture()
def viewer(client: TestClient) -> dict[str, str]:
    return login(client, "vic_viewer")
