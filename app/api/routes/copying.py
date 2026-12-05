"""Authenticated controls for server-owned paper portfolios only."""

from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.auth import require_operator
from app.copying.risk import CopyPolicy
from app.copying.service import TERMINAL, lock, transition
from app.db.base import utcnow
from app.db.evidence import CopyAudit, CopyFill, CopyPosition, CopySignal, DataState, Follower
from app.db.session import get_session
from app.scoring.skill import utc

router = APIRouter(prefix="/copy", tags=["paper copying"], dependencies=[Depends(require_operator)])


class CreateFollower(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    capital: float = Field(1000, ge=10, le=1000000)
    policy: CopyPolicy = Field(default_factory=CopyPolicy)


@router.post("/followers", status_code=201)
async def create_follower(body: CreateFollower, session=Depends(get_session)):
    follower = Follower(
        id=uuid4().hex,
        initial_cash=body.capital,
        cash=body.capital,
        policy=body.policy.model_dump(),
    )
    session.add(follower)
    session.add(
        CopyAudit(follower_id=follower.id, action="CREATE_PAPER_FOLLOWER", detail=body.model_dump())
    )
    await session.commit()
    return {"id": follower.id, "cash": follower.cash, "policy": follower.policy, "mode": "paper"}


@router.get("/followers")
async def followers(session=Depends(get_session)):
    rows = (await session.execute(select(Follower).order_by(Follower.created_at))).scalars()
    return [
        {
            "id": r.id,
            "cash": r.cash,
            "initial_cash": r.initial_cash,
            "policy": r.policy,
            "mode": "paper",
        }
        for r in rows
    ]


@router.put("/followers/{follower_id}/policy")
async def update_policy(follower_id: str, policy: CopyPolicy, session=Depends(get_session)):
    await lock(session)
    follower = await session.get(Follower, follower_id)
    if follower is None:
        raise HTTPException(404, "Follower not found")
    previous = follower.policy
    follower.policy = policy.model_dump()
    session.add(
        CopyAudit(
            follower_id=follower_id,
            action="POLICY_CHANGE",
            detail={"previous": previous, "new": follower.policy},
        )
    )
    await session.commit()
    return follower.policy


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool


@router.post("/pause-all")
async def pause_all(control: Control, session=Depends(get_session)):
    await lock(session)
    await session.merge(
        DataState(key="copy_control", value={"paused": control.paused}, updated_at=utcnow())
    )
    session.add(CopyAudit(action="GLOBAL_PAUSE", detail=control.model_dump()))
    if control.paused:
        pending = (
            await session.execute(select(CopySignal).where(CopySignal.state.notin_(TERMINAL)))
        ).scalars()
        for signal in pending:
            transition(session, signal, "CANCELLED", reason="operator pause all")
    await session.commit()
    return {"paused": control.paused, "mode": "paper", "external_orders_cancelled": 0}


@router.get("/followers/{follower_id}")
async def portfolio(follower_id: str, session=Depends(get_session)):
    follower = await session.get(Follower, follower_id)
    if follower is None:
        raise HTTPException(404, "Follower not found")

    def serialize(row):
        return {
            c.name: utc(value) if isinstance(value := getattr(row, c.name), datetime) else value
            for c in row.__table__.columns
        }

    positions = list(
        (
            await session.execute(
                select(CopyPosition).where(
                    CopyPosition.follower_id == follower_id, CopyPosition.shares > 0
                )
            )
        ).scalars()
    )
    fills = list(
        (
            await session.execute(select(CopyFill).where(CopyFill.follower_id == follower_id))
        ).scalars()
    )
    signals = list(
        (
            await session.execute(
                select(CopySignal)
                .where(CopySignal.follower_id == follower_id)
                .order_by(CopySignal.detected_at.desc())
                .limit(100)
            )
        ).scalars()
    )
    return {
        "id": follower.id,
        "mode": "paper",
        "cash": follower.cash,
        "initial_cash": follower.initial_cash,
        "policy": follower.policy,
        "open_cost_basis": sum(p.cost for p in positions),
        "realized_net_pnl": sum(f.realized_pnl for f in fills),
        "fees_usd": sum(f.fees for f in fills),
        "net_asset_value": None,
        "nav_status": "fresh liquidation marks unavailable",
        "positions": [serialize(p) for p in positions],
        "signals": [serialize(s) for s in signals],
        "fills": [serialize(f) for f in fills],
    }
