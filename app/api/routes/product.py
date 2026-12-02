"""Focused copy-product API: discovery, one canonical account, allocations and audit trail."""

import secrets
from datetime import timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select

from app.config import settings
from app.copying.risk import CopyPolicy
from app.copying.service import TERMINAL, lock, transition
from app.db.base import utcnow
from app.db.evidence import CopyAudit, CopyFill, CopyPosition, CopySignal, DataState, Follower
from app.db.models import Trader
from app.db.product import EquityPoint, TrackedTrader, TraderAllocation
from app.db.session import SessionLocal, get_session
from app.scoring.skill import MODEL_VERSION, utc
from app.services.discovery import discovery_rows, trader_detail
from app.services.health import feed_view
from app.services.portfolio import portfolio_view

router = APIRouter(prefix="/product", tags=["copy product"])


async def access(request: Request):
    supplied = request.headers.get("authorization", "")
    if settings.operator_token and secrets.compare_digest(
        supplied.encode(), ("Bearer " + settings.operator_token).encode()
    ):
        return
    # Local PAPER development only. Host and Origin checks prevent DNS rebinding/CSRF.
    local = request.client and request.client.host in ("127.0.0.1", "::1")
    host = request.url.hostname in ("localhost", "127.0.0.1", "::1")
    origin = request.headers.get("origin")
    same_origin = not origin or origin == str(request.base_url).rstrip("/")
    if (
        settings.local_paper_access
        and settings.env != "production"
        and local
        and host
        and same_origin
        and request.headers.get("sec-fetch-site") != "cross-site"
    ):
        return
    raise HTTPException(
        401,
        (
            "Open the local paper app on localhost, or configure "
            "POLYFLOW_OPERATOR_TOKEN on the server and connect in "
            "Settings."
        ),
    )


async def canonical(session):
    state = await session.get(DataState, "canonical_portfolio")
    if state:
        return await session.get(Follower, state.value["id"])
    # Adopt the existing server ledger without changing balances. Never import browser demo P&L.
    return (
        await session.execute(select(Follower).order_by(Follower.created_at, Follower.id).limit(1))
    ).scalar_one_or_none()


@router.get("/status")
async def status(session=Depends(get_session)):
    names = {
        "alpha_market": 30,
        "alpha_rest": 20,
        "alpha_router": 90,
        "alpha_definitions": 300,
        "history": settings.history_refresh_minutes * 60 * 2,
        "tracking": max(30, settings.copy_poll_seconds * 3),
        "quotes": 30,
        "execution": 60,
        "valuation": settings.mark_refresh_seconds * 3,
        "discovery": settings.sync_traders_minutes * 120,
    }
    feeds = {
        name: feed_view(await session.get(DataState, "feed:" + name), age)
        for name, age in names.items()
    }
    control = await session.get(DataState, "copy_control")
    synced = (
        await session.execute(
            select(func.count())
            .select_from(TrackedTrader)
            .where(TrackedTrader.history_at.is_not(None))
        )
    ).scalar()
    return {
        "mode": "PAPER",
        "detection": "POLLING",
        "poll_seconds": settings.copy_poll_seconds,
        "copy_enabled": settings.copy_enabled,
        "worker_in_api": settings.run_worker_in_api,
        "fixtures": settings.use_fixtures,
        "global_paused": not control or bool(control.value.get("paused", True)),
        "manual_paper_enabled": settings.alpha_paper_execute,
        "feeds": feeds,
        "history_wallets_synced": synced,
        "operator_token_configured": bool(settings.operator_token),
        "local_paper_access": settings.local_paper_access,
        "live_operational": False,
        "live_setup": [
            "The copy engine currently supports paper execution only.",
            (
                "Keep live execution disabled; the retained legacy adapter "
                "is not connected to this ledger."
            ),
            (
                "Before enabling live: implement and validate signed order "
                "submission, account verification, order reconciliation and "
                "unknown-state recovery."
            ),
            (
                "Wallet signing and ownership verification are not implemented. "
                "Do not enter wallet keys into this research application."
            ),
        ],
        "paper_setup": [
            "Run bash run.sh and open the displayed localhost URL.",
            "Initialize simulated capital once in Settings.",
            (
                "Open Find markets; search a team, review an outcome "
                "and preview a small paper trade."
            ),
            (
                "Resume paper execution in Settings, submit the fresh preview, "
                "then use Portfolio to close your experiment. Research shows the trained "
                "model and its baseline comparison."
            ),
        ],
        "as_of": utcnow().isoformat(),
    }


@router.get("/discover")
async def discover(
    q: str = "",
    status: str = "",
    min_markets: int = 0,
    sort: str = "quant",
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=200),
    session=Depends(get_session),
):
    rows = await discovery_rows(session)
    rows = [
        r
        for r in rows
        if q.lower() in (r["wallet"] + " " + (r["name"] or "")).lower()
        and (not status or r["status"] == status)
        and r["markets"] >= min_markets
    ]
    key = {"quant": "quant_score", "copyability": "copyability_score", "markets": "markets"}.get(
        sort
    )
    if key:
        rows.sort(key=lambda r: (r[key] is None, -(r[key] or 0), r["wallet"]))
    return {
        "items": rows[offset : offset + limit],
        "total": len(rows),
        "offset": offset,
        "limit": limit,
        "source": "SYNTHETIC TEST FIXTURES" if settings.use_fixtures else "POLYMARKET OBSERVATIONS",
        "ranking_method": MODEL_VERSION,
        "expected_return_status": "NOT VALIDATED",
    }


@router.get("/traders/{wallet}")
async def detail(wallet: str, session=Depends(get_session)):
    row = await trader_detail(session, wallet.lower())
    if row is None:
        raise HTTPException(404, "Trader not discovered. Add a public wallet in Discover.")
    return row


async def sync_wallet(wallet):
    from app.ingestion.history import sync_history

    async with SessionLocal() as session:
        await sync_history(session, [wallet])


class WalletInput(BaseModel):
    wallet: str = Field(pattern=r"^0x[0-9a-fA-F]{40}$")


@router.post("/track", dependencies=[Depends(access)])
async def track(body: WalletInput, tasks: BackgroundTasks, session=Depends(get_session)):
    wallet = body.wallet.lower()
    if await session.get(Trader, wallet) is None:
        session.add(Trader(proxy_wallet=wallet))
    if await session.get(TrackedTrader, wallet) is None:
        session.add(TrackedTrader(wallet=wallet, enabled=False, detail={}))
    await session.commit()
    tasks.add_task(sync_wallet, wallet)
    return {"wallet": wallet, "status": "DATA SYNCING"}


@router.post("/traders/{wallet}/sync", dependencies=[Depends(access)])
async def sync(wallet: str, tasks: BackgroundTasks, session=Depends(get_session)):
    if await session.get(Trader, wallet.lower()) is None:
        raise HTTPException(404, "Trader not found")
    tasks.add_task(sync_wallet, wallet.lower())
    return {"status": "DATA SYNCING"}


@router.get("/portfolio", dependencies=[Depends(access)])
async def portfolio(session=Depends(get_session)):
    follower = await canonical(session)
    return (
        await portfolio_view(session, follower.id)
        if follower
        else {"setup_required": True, "mode": "PAPER"}
    )


class Setup(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    capital: float = Field(default=10000, ge=10, le=1000000)


@router.post("/setup", dependencies=[Depends(access)])
async def setup(body: Setup, session=Depends(get_session)):
    await lock(session)
    follower = await canonical(session)
    if follower:
        raise HTTPException(
            409, "A canonical portfolio already exists; its balances will not be reset."
        )
    policy = CopyPolicy(
        paused=False,
        min_skill=0,
        min_copyability=0,
        require_positive_edge=False,
        max_trader_fraction=1,
        max_trade_usd=100,
    )
    follower = Follower(
        id="primary-paper", initial_cash=body.capital, cash=body.capital, policy=policy.model_dump()
    )
    session.add(follower)
    await session.flush()
    session.add(
        EquityPoint(
            follower_id=follower.id,
            cash=body.capital,
            equity=body.capital,
            realized=0,
            detail={"wallet_pnl": {}},
        )
    )
    await session.merge(DataState(key="canonical_portfolio", value={"id": follower.id}))
    # Account setup starts paper trading, but never clears an existing emergency stop.
    if await session.get(DataState, "copy_control") is None:
        session.add(DataState(key="copy_control", value={"paused": False}))
    session.add(
        CopyAudit(
            follower_id=follower.id,
            action="INITIALIZE_PAPER_CAPITAL",
            detail={"capital": body.capital, "mode": "PAPER"},
        )
    )
    await session.commit()
    return {"id": follower.id, "mode": "PAPER", "cash": follower.cash}


class AllocationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    capital: float = Field(500, gt=0, le=1000000)
    policy: CopyPolicy = Field(
        default_factory=lambda: CopyPolicy(paused=False, min_skill=0, min_copyability=0)
    )


@router.put("/allocations/{wallet}", dependencies=[Depends(access)])
async def allocate(wallet: str, body: AllocationInput, session=Depends(get_session)):
    try:
        wallet = WalletInput(wallet=wallet).wallet.lower()
    except ValidationError as exc:
        raise HTTPException(422, "Expected a full 0x-prefixed wallet address.") from exc
    await lock(session)
    f = await canonical(session)
    if f is None:
        raise HTTPException(409, "Initialize your paper portfolio in Settings first.")
    if not settings.copy_enabled:
        raise HTTPException(
            409,
            "Paper worker is disabled. Restart with bash run.sh or set POLYFLOW_COPY_ENABLED=true.",
        )
    if await session.get(Trader, wallet) is None:
        raise HTTPException(404, "Trader not found")
    rows = list(
        (
            await session.execute(
                select(TraderAllocation).where(TraderAllocation.follower_id == f.id)
            )
        ).scalars()
    )
    lots = list(
        (
            await session.execute(
                select(CopyPosition).where(
                    CopyPosition.follower_id == f.id, CopyPosition.shares > 0
                )
            )
        ).scalars()
    )
    exposure = {}
    for p in lots:
        exposure[p.wallet] = exposure.get(p.wallet, 0) + p.cost
    if body.capital + 1e-6 < exposure.get(wallet, 0):
        raise HTTPException(409, "Allocation cannot fall below this trader's existing exposure.")
    # Stopping entries never releases the capital still tied up in open inventory.
    reserved = {
        a.wallet: max(a.capital if a.status != "STOPPED" else 0, exposure.get(a.wallet, 0))
        for a in rows
    }
    for owner, cost in exposure.items():
        reserved[owner] = max(reserved.get(owner, 0), cost)
    other = sum(capital for owner, capital in reserved.items() if owner != wallet)
    if other + body.capital > f.initial_cash:
        raise HTTPException(
            409, "Allocations exceed portfolio capital; reduce another allocation first."
        )
    a = next((a for a in rows if a.wallet == wallet), None)
    if a is None:
        a = TraderAllocation(follower_id=f.id, wallet=wallet, capital=body.capital)
        session.add(a)
    elif a.status == "STOPPED":
        a.started_at = utcnow()
    a.capital, a.policy, a.status, a.updated_at = (
        body.capital,
        body.policy.model_dump(),
        "ACTIVE",
        utcnow(),
    )
    policy = CopyPolicy(**f.policy)
    policy.leaders = sorted(set(policy.leaders + [wallet]))
    f.policy = policy.model_dump()
    tracked = await session.get(TrackedTrader, wallet)
    if tracked is None:
        tracked = TrackedTrader(wallet=wallet, detail={})
        session.add(tracked)
    tracked.enabled, tracked.priority = True, 0
    session.add(
        CopyAudit(
            follower_id=f.id,
            action="CONFIGURE_TRADER",
            detail={"wallet": wallet, **body.model_dump()},
        )
    )
    await session.commit()
    return {"wallet": wallet, "status": a.status, "capital": a.capital, "mode": "PAPER"}


class Action(BaseModel):
    action: str = Field(pattern="^(pause|resume|stop)$")


@router.post("/allocations/{wallet}/control", dependencies=[Depends(access)])
async def allocation_control(wallet: str, body: Action, session=Depends(get_session)):
    await lock(session)
    f = await canonical(session)
    a = (
        await session.execute(
            select(TraderAllocation).where(
                TraderAllocation.follower_id == f.id if f else False,
                TraderAllocation.wallet == wallet.lower(),
            )
        )
    ).scalar_one_or_none()
    if not a:
        raise HTTPException(404, "Allocation not found")
    if body.action != "stop" and a.status == "STOPPED":
        raise HTTPException(409, "Reconfigure a stopped trader to reserve allocation again.")
    a.status = {"pause": "PAUSED", "resume": "ACTIVE", "stop": "STOPPED"}[body.action]
    a.updated_at = utcnow()
    session.add(CopyAudit(follower_id=f.id, action="TRADER_" + a.status, detail={"wallet": wallet}))
    await session.commit()
    return {
        "status": a.status,
        "positions_closed": False,
        "note": (
            "Existing positions remain in the canonical ledger; stop "
            "blocks new entries and retains configured exits."
        ),
    }


class GlobalControl(BaseModel):
    paused: bool


@router.post("/control", dependencies=[Depends(access)])
async def control(body: GlobalControl, session=Depends(get_session)):
    await lock(session)
    await session.merge(
        DataState(key="copy_control", value={"paused": body.paused}, updated_at=utcnow())
    )
    if body.paused:
        for s in (
            await session.execute(select(CopySignal).where(CopySignal.state.notin_(TERMINAL)))
        ).scalars():
            transition(session, s, "CANCELLED", reason="global emergency pause")
    session.add(CopyAudit(action="GLOBAL_PAUSE", detail={"paused": body.paused}))
    await session.commit()
    return {"paused": body.paused, "external_orders": 0}


@router.get("/activity", dependencies=[Depends(access)])
async def activity(
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    state: str = "",
    filled_only: bool = False,
    session=Depends(get_session),
):
    f = await canonical(session)
    if not f:
        return {"items": [], "total": 0, "setup_required": True}
    stmt = select(CopySignal).where(CopySignal.follower_id == f.id)
    if filled_only:
        stmt = stmt.where(CopySignal.state.in_(("FILLED", "PARTIALLY_FILLED")))
    if state:
        stmt = stmt.where(CopySignal.state == state)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar()
    signals = (
        await session.execute(
            stmt.order_by(CopySignal.detected_at.desc()).offset(offset).limit(limit)
        )
    ).scalars()
    items = []
    for s in signals:
        fill = (
            await session.execute(select(CopyFill).where(CopyFill.signal_id == s.id))
        ).scalar_one_or_none()
        events = (
            await session.execute(
                select(CopyAudit).where(CopyAudit.signal_id == s.id).order_by(CopyAudit.at)
            )
        ).scalars()
        items.append(
            {
                "id": s.id,
                "wallet": s.wallet,
                "asset": s.asset,
                "market": s.condition_id,
                "title": s.decision.get("title") or s.condition_id,
                "outcome": s.decision.get("outcome"),
                "side": s.side,
                "leader_price": s.leader_price,
                "leader_size": s.leader_size,
                "event_at": utc(s.event_at).isoformat(),
                "detected_at": utc(s.detected_at).isoformat(),
                "state": s.state,
                "reason": s.decision.get("reason", "Awaiting evaluation"),
                "decision": s.decision,
                "fill": {
                    "price": fill.price,
                    "notional": fill.notional,
                    "shares": fill.shares,
                    "fees": fill.fees,
                    "realized_pnl": fill.realized_pnl,
                    "at": utc(fill.filled_at).isoformat(),
                }
                if fill
                else None,
                "transitions": [
                    {"at": utc(a.at).isoformat(), "state": a.action, "detail": a.detail}
                    for a in events
                ],
            }
        )
    return {"items": items, "total": total}


@router.post("/activity/{signal_id}/approve", dependencies=[Depends(access)])
async def approve(signal_id: str, session=Depends(get_session)):
    await lock(session)
    s = await session.get(CopySignal, signal_id)
    f = await canonical(session)
    if s is None or f is None or s.follower_id != f.id:
        raise HTTPException(404, "Signal not found")
    if s.state != "DETECTED":
        raise HTTPException(409, "Signal is no longer pending")
    s.decision = {**s.decision, "manual_approved": True}
    session.add(
        CopyAudit(
            follower_id=f.id,
            signal_id=s.id,
            action="MANUAL_APPROVAL",
            detail={"fresh_quote_required": True},
        )
    )
    await session.commit()
    return {
        "status": "QUEUED",
        "note": "Approval does not bypass fresh quote, risk or expiry checks.",
    }


@router.get("/prices/{asset}")
async def prices(asset: str):
    from app.clients.polymarket import get_client

    now = utcnow()
    try:
        history = await get_client().get_price_history(
            asset, int((now - timedelta(days=7)).timestamp()), int(now.timestamp())
        )
    except Exception as exc:
        raise HTTPException(502, f"Historical price API unavailable: {type(exc).__name__}") from exc
    return {
        "asset": asset,
        "source": "polymarket_clob_prices_history",
        "resolution": "1 minute requested; actual sampling may vary",
        "history": history,
    }


class RiskInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    max_trade_usd: float = Field(100, gt=0, le=100000)
    max_market_fraction: float = Field(0.05, gt=0, le=1)
    max_category_fraction: float = Field(0.2, gt=0, le=1)
    max_total_fraction: float = Field(0.5, gt=0, le=1)
    max_daily_loss_fraction: float = Field(0.02, gt=0, le=1)
    max_open_risk_fraction: float = Field(0.02, gt=0, le=1)
    max_drawdown_fraction: float = Field(0.1, gt=0, le=1)
    max_correlated_fraction: float = Field(0.2, gt=0, le=1)


@router.put("/risk", dependencies=[Depends(access)])
async def risk_configuration(body: RiskInput, session=Depends(get_session)):
    await lock(session)
    f = await canonical(session)
    if f is None:
        raise HTTPException(409, "Initialize the paper portfolio first.")
    previous = f.policy
    f.policy = CopyPolicy(**{**f.policy, **body.model_dump()}).model_dump()
    session.add(
        CopyAudit(
            follower_id=f.id,
            action="GLOBAL_RISK_CHANGE",
            detail={"previous": previous, "new": f.policy},
        )
    )
    await session.commit()
    return {
        "policy": f.policy,
        "note": "Changes affect new decisions; positions are not force-liquidated.",
    }
