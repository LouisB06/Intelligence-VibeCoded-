from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from atlas.api.deps import DbSession, Principal, require
from atlas.core.errors import NotFoundError, ValidationFailure
from atlas.db.models import SimulationRun, SimulationScenario
from atlas.security.audit import write_audit
from atlas.sim import engine

router = APIRouter(prefix="/sim", tags=["simulation"])


class Disruption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str
    p_fail: float = Field(1.0, ge=0, le=1)


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int = 0
    tiers: list[int] | None = None


class NewScenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=255)
    network: dict[str, Any] | None = Field(
        None, description="hypothetical network {nodes:[{id,name,p_fail,recovery_days,needs}], edges:[[from,to]]}"
    )
    generate: Generate | None = None
    disruptions: list[Disruption] = []
    seed: int = 0


def _summ(s: SimulationScenario) -> dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "seed": s.seed,
        "disruptions": s.disruptions,
        "nodes": len(s.network["nodes"]),
        "origin": "SIMULATED",
        "banner": engine.BANNER,
    }


@router.post("/scenarios")
def create(body: NewScenario, db: DbSession, user: Principal = Depends(require("sim:run"))) -> dict[str, Any]:
    if (body.network is None) == (body.generate is None):
        raise ValidationFailure("give exactly one of `network` or `generate`")
    try:
        net = body.network if body.network is not None else engine.generate(body.generate.seed, body.generate.tiers)  # type: ignore[union-attr]
        engine.validate(net)
        ids = {n["id"] for n in net["nodes"]}
        bad = [d.node_id for d in body.disruptions if d.node_id not in ids]
        if bad:
            raise engine.NetworkError(f"disruption targets unknown node(s) {bad}")
    except (engine.NetworkError, KeyError, TypeError, ValueError) as e:
        raise ValidationFailure(f"invalid network: {e}") from e
    sc = SimulationScenario(
        name=body.name,
        network=net,
        disruptions=[d.model_dump() for d in body.disruptions],
        seed=body.seed,
        created_by=user.id,
    )
    db.add(sc)
    db.flush()
    write_audit(
        db,
        action="sim.scenario_create",
        actor_id=user.id,
        actor_name=user.username,
        target_type="scenario",
        target_id=sc.id,
        detail={"nodes": len(net["nodes"])},
    )
    return {**_summ(sc), "network": net}


@router.get("/scenarios")
def list_(db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    return {
        "items": [
            _summ(s)
            for s in db.execute(select(SimulationScenario).order_by(SimulationScenario.created_at.desc())).scalars()
        ]
    }


@router.get("/scenarios/{sid}")
def get(sid: str, db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    s = db.get(SimulationScenario, sid)
    if s is None:
        raise NotFoundError("scenario not found")
    return {**_summ(s), "network": s.network}


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trials: int = Field(5000, ge=100, le=engine.MAX_TRIALS)
    sensitivity: bool = True


@router.post("/scenarios/{sid}/run")
def run(sid: str, body: RunBody, db: DbSession, user: Principal = Depends(require("sim:run"))) -> dict[str, Any]:
    s = db.get(SimulationScenario, sid)
    if s is None:
        raise NotFoundError("scenario not found")
    t0 = time.perf_counter()
    try:
        res = engine.run(s.network, s.disruptions, s.seed, body.trials, body.sensitivity)
    except engine.NetworkError as e:
        raise ValidationFailure(str(e)) from e
    r = SimulationRun(
        scenario_id=s.id,
        results=res,
        simulated=True,
        params_hash=engine.params_hash(s.network, s.disruptions, s.seed, body.trials),
        duration_ms=round((time.perf_counter() - t0) * 1000, 1),
    )
    db.add(r)
    db.flush()
    write_audit(
        db,
        action="sim.run",
        actor_id=user.id,
        actor_name=user.username,
        target_type="simulation_run",
        target_id=r.id,
        detail={"scenario": s.id, "trials": body.trials},
    )
    return {
        "id": r.id,
        "scenario": _summ(s),
        "params_hash": r.params_hash,
        "duration_ms": r.duration_ms,
        "results": res,
    }


@router.get("/runs/{rid}")
def get_run(rid: str, db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    r = db.get(SimulationRun, rid)
    if r is None:
        raise NotFoundError("run not found")
    s = db.get(SimulationScenario, r.scenario_id)
    return {
        "id": r.id,
        "scenario": _summ(s) if s else None,
        "params_hash": r.params_hash,
        "duration_ms": r.duration_ms,
        "results": r.results,
    }


class Compare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] = Field(min_length=2, max_length=5)


@router.post("/compare")
def compare(body: Compare, db: DbSession, _: Principal = Depends(require("entity:read"))) -> dict[str, Any]:
    rows, nets = [], set()
    for rid in body.run_ids:
        r = db.get(SimulationRun, rid)
        s = db.get(SimulationScenario, r.scenario_id) if r else None
        if r is None or s is None:
            raise NotFoundError(f"run {rid} not found")
        import json

        nets.add(json.dumps(s.network, sort_keys=True))
        d = r.results["delivery_fraction"]
        rows.append(
            {
                "run_id": r.id,
                "scenario": s.name,
                "seed": r.results["seed"],
                "trials": r.results["trials"],
                "scenario_mean": d["scenario_mean"],
                "delta_vs_baseline": d["delta_mean"],
                "delta_ci95": d["delta_ci95"],
                "median_restoration_days": r.results["restoration_days"]["median_given_down"],
            }
        )
    return {
        "simulated": True,
        "banner": engine.BANNER,
        "rows": rows,
        "comparable": len(nets) == 1,
        "caveat": None if len(nets) == 1 else "these runs use different networks; deltas are not directly comparable",
    }
