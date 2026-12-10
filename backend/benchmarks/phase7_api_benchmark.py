"""Phase 7 API latency benchmark against an already-populated database (run phase2_benchmark.py first).

Usage: python benchmarks/phase7_api_benchmark.py --db postgresql+psycopg://... --out api_bench.json [--reps 15]

In-process (Starlette TestClient): measures application + database time, NOT network, TLS or a production ASGI server.
Entity ids are discovered from the data (top hub, a person, a pair for paths) — nothing is hard-coded.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from atlas.api.app import create_app
from atlas.core.config import Settings
from atlas.db.models import Dataset, Entity, User
from atlas.db.session import make_engine
from atlas.security.passwords import hash_password

PW = "bench-pass-123"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--out", default="api_bench.json")
    ap.add_argument("--reps", type=int, default=15)
    a = ap.parse_args()
    s = Settings(
        env="test",
        database_url=a.db,
        log_json=False,
        log_level="ERROR",
        rate_limit_per_minute=10**6,
        login_rate_limit_per_minute=10**6,
    )
    eng = make_engine(a.db)
    with sessionmaker(bind=eng)() as db:
        if db.execute(select(User).where(User.username == "bench_admin")).scalar_one_or_none() is None:
            db.add(User(username="bench_admin", role="admin", password_hash=hash_password(PW)))
            db.commit()
        ds = db.execute(select(Dataset).order_by(Dataset.created_at)).scalars().first()
        assert ds is not None, "database has no dataset"
        ents = (
            db.execute(select(Entity.id).where(Entity.dataset_id == ds.id, Entity.merged_into_id.is_(None)).limit(2))
            .scalars()
            .all()
        )
    with TestClient(create_app(s, eng)) as c:
        tok = c.post("/api/v1/auth/login", data={"username": "bench_admin", "password": PW}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        hub = c.get("/api/v1/graph/hubs?limit=1", headers=h).json()["items"][0]
        probes: dict[str, str] = {
            "GET /entities?q=a (search)": "/entities?q=a&limit=25",
            "GET /graph/hubs": "/graph/hubs?limit=15",
            "GET /graph/neighbourhood (top hub, depth 1)": f"/graph/neighbourhood?entity_id={hub['id']}&depth=1",
            "GET /graph/neighbourhood (top hub, depth 2)": f"/graph/neighbourhood?entity_id={hub['id']}&depth=2",
            "GET /graph/path": f"/graph/path?source={hub['id']}&target={ents[1]}",
            "GET /graph/stats": "/graph/stats",
            "GET /map/features": "/map/features?limit=5000",
            "GET /anomalies": "/anomalies?limit=50",
            "GET /discovery/evaluation": "/discovery/evaluation",
            "GET /reasoning/sources": "/reasoning/sources",
            "GET /observatory/queues": "/observatory/queues",
        }
        out: dict[str, Any] = {
            "machine": {"python": platform.python_version(), "platform": platform.platform()},
            "db": a.db.split("://")[0],
            "reps": a.reps,
            "endpoints": {},
        }
        with sessionmaker(bind=eng)() as db:
            out["entities"] = db.query(Entity).count()
        for name, path in probes.items():
            r0 = c.get("/api/v1" + path, headers=h)  # warm-up + status
            ts = []
            for _ in range(a.reps):
                t = time.perf_counter()
                c.get("/api/v1" + path, headers=h)
                ts.append((time.perf_counter() - t) * 1000)
            ts.sort()
            out["endpoints"][name] = {
                "status": r0.status_code,
                "bytes": len(r0.content),
                "p50_ms": round(statistics.median(ts), 1),
                "p95_ms": round(ts[int(0.95 * (len(ts) - 1))], 1),
                "max_ms": round(ts[-1], 1),
            }
            print(
                f"{name:55s} {r0.status_code} {len(r0.content):>9}B  p50 {out['endpoints'][name]['p50_ms']:>8} ms  p95 {out['endpoints'][name]['p95_ms']:>8} ms"
            )
    Path(a.out).write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
