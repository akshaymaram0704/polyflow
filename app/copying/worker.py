"""Near-real-time PUBLIC WALLET POLLING, independent of browser pages and history jobs."""

import asyncio
import hashlib
import json
import math
import time
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.clients.polymarket import get_client
from app.config import settings
from app.copying.risk import CopyPolicy
from app.copying.service import TERMINAL, detect, execute_signal, fetch_execution_data
from app.db.base import utcnow
from app.db.evidence import CopyAudit, CopyPosition, CopySignal, Follower, SkillSnapshot
from app.db.models import Market
from app.db.product import (
    EquityPoint,
    LeaderEvent,
    ShadowObservation,
    TrackedTrader,
    TraderAllocation,
)
from app.db.session import SessionLocal
from app.scoring.skill import utc
from app.services.health import feed_update


def event_identity(trade):
    required = ("wallet", "asset", "condition_id", "tx_hash", "timestamp", "side", "price", "size")
    if any(trade.get(k) is None or trade.get(k) == "" for k in required):
        raise ValueError("incomplete leader identity")
    raw = {k: trade[k] for k in required}
    raw["wallet"], raw["tx_hash"] = raw["wallet"].lower(), raw["tx_hash"].lower()
    raw["timestamp"] = utc(raw["timestamp"]).isoformat()
    raw["price"], raw["size"] = float(raw["price"]), float(raw["size"])
    if (
        raw["side"] not in ("BUY", "SELL")
        or not 0 < raw["price"] < 1
        or not math.isfinite(raw["size"])
        or raw["size"] <= 0
    ):
        raise ValueError("invalid trade values")
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest(), raw


async def refresh_tracking():
    async with SessionLocal() as session:
        allocations = (await session.execute(select(TraderAllocation))).scalars().all()
        inventory = set(
            (
                await session.execute(select(CopyPosition.wallet).where(CopyPosition.shares > 0))
            ).scalars()
        )
        latest = (
            select(SkillSnapshot.wallet, func.max(SkillSnapshot.id).label("id"))
            .group_by(SkillSnapshot.wallet)
            .subquery()
        )
        scores = (
            (
                await session.execute(
                    select(SkillSnapshot)
                    .join(latest, SkillSnapshot.id == latest.c.id)
                    .where(SkillSnapshot.eligible.is_(True))
                    .order_by(SkillSnapshot.score.desc())
                    .limit(settings.tracked_research_wallets)
                )
            )
            .scalars()
            .all()
        )
        priorities = {s.wallet: 100 for s in scores}
        for a in allocations:
            if a.status != "STOPPED" or a.wallet in inventory:
                priorities[a.wallet] = 0
        # Compatibility: the same canonical follower ledger may have pre-rebuild subscriptions.
        for f in (await session.execute(select(Follower))).scalars():
            for w in CopyPolicy(**f.policy).leaders:
                if (
                    w not in {a.wallet for a in allocations if a.status == "STOPPED"}
                    or w in inventory
                ):
                    priorities[w] = 0
        existing = {t.wallet: t for t in (await session.execute(select(TrackedTrader))).scalars()}
        for wallet, row in existing.items():
            row.enabled = wallet in priorities
        for wallet, priority in priorities.items():
            row = existing.get(wallet)
            if not row:
                row = TrackedTrader(wallet=wallet, detail={})
                session.add(row)
            row.enabled, row.priority = True, priority
        await session.commit()


async def ensure_market(condition_id):
    # Refresh metadata for every detected trade; do not trust an old active flag.
    market = await get_client().get_market(condition_id)
    if market is None:
        raise ValueError("Market metadata unavailable")
    async with SessionLocal() as session:
        await session.merge(Market(**market, updated_at=utcnow()))
        await session.commit()


async def process_pending():
    async with SessionLocal() as session:
        pending = list(
            (
                await session.execute(
                    select(CopySignal)
                    .where(CopySignal.state.notin_(TERMINAL))
                    .order_by(CopySignal.event_at, CopySignal.id)
                    .limit(200)
                )
            ).scalars()
        )
    for signal in pending:
        if settings.alpha_enabled and settings.alpha_router_owns_entries and signal.side == "BUY":
            from app.copying.service import lock, transition

            async with SessionLocal() as session:
                await lock(session)
                current = await session.get(CopySignal, signal.id)
                if current.state == "DETECTED":
                    transition(
                        session, current, "VALIDATED", execution_mode="observational copy baseline"
                    )
                if current.state == "VALIDATED":
                    transition(
                        session,
                        current,
                        "SKIPPED",
                        reason="Alpha router owns entries; wallet trade retained as evidence",
                    )
                await session.commit()
            continue
        unavailable = False
        try:
            await ensure_market(signal.condition_id)
            book, fee = await fetch_execution_data(signal)
            await feed_update(
                "quotes",
                status="CONNECTED",
                source="polymarket_clob_rest",
                quote_at=str(book.get("timestamp")),
            )
        except Exception as exc:
            book, fee, unavailable = {}, None, True
            await feed_update(
                "quotes",
                status="API ERROR",
                source="polymarket_clob_rest",
                error=f"{type(exc).__name__}: {str(exc)[:180]}",
            )
        async with SessionLocal() as session:
            await execute_signal(
                session, signal.id, book=book, fee=fee, data_unavailable=unavailable
            )
    return len(pending)


async def poll_copy_signals() -> dict:
    if not settings.copy_enabled or settings.use_fixtures:
        return {"enabled": False}
    start = time.monotonic()
    await refresh_tracking()
    async with SessionLocal() as session:
        tracked = list(
            (
                await session.execute(
                    select(TrackedTrader)
                    .where(TrackedTrader.enabled.is_(True))
                    .order_by(TrackedTrader.priority, TrackedTrader.poll_at)
                )
            ).scalars()
        )
        followers = list((await session.execute(select(Follower))).scalars())
    sem = asyncio.Semaphore(settings.tracking_concurrency)

    async def fetch(row):
        async with sem:
            attempt = time.monotonic()
            try:
                since = (
                    utc(row.last_trade_at) - timedelta(seconds=120)
                    if row.last_trade_at
                    else utcnow() - timedelta(seconds=120)
                )
                trades = await get_client().get_recent_trades(row.wallet, int(since.timestamp()))
                return row.wallet, trades, None, time.monotonic() - attempt
            except Exception as exc:
                return (
                    row.wallet,
                    [],
                    f"{type(exc).__name__}: {str(exc)[:180]}",
                    time.monotonic() - attempt,
                )

    detected, failures, latencies = 0, 0, []
    for future in asyncio.as_completed([fetch(row) for row in tracked]):
        wallet, trades, error, request_seconds = await future
        async with SessionLocal() as session:
            row = await session.get(TrackedTrader, wallet)
            now = utcnow()
            row.detail = {
                **row.detail,
                "poll_error": error,
                "last_poll_attempt": now.isoformat(),
                "request_seconds": request_seconds,
            }
            if error:
                failures += 1
                row.status = "API ERROR"
                session.add(
                    CopyAudit(
                        action="DETECTION_UNAVAILABLE", detail={"wallet": wallet, "error": error}
                    )
                )
            else:
                row.poll_at = now
                insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
                for trade in sorted(trades, key=lambda t: str(t.get("timestamp") or "")):
                    if str(trade.get("wallet", "")).lower() != wallet:
                        continue
                    try:
                        event_id, raw = event_identity(trade)
                    except (ValueError, TypeError):
                        session.add(
                            CopyAudit(action="INVALID_LEADER_EVENT", detail={"wallet": wallet})
                        )
                        continue
                    event_at = utc(trade["timestamp"])
                    if event_at > now + timedelta(seconds=2):
                        continue
                    result = await session.execute(
                        insert(LeaderEvent)
                        .values(
                            id=event_id,
                            wallet=wallet,
                            asset=trade["asset"],
                            condition_id=trade["condition_id"],
                            title=trade.get("title", ""),
                            outcome=trade.get("outcome") or "",
                            side=trade["side"],
                            price=trade["price"],
                            size=trade["size"],
                            event_at=event_at,
                            detected_at=now,
                            raw=raw,
                        )
                        .on_conflict_do_nothing(index_elements=["id"])
                    )
                    if result.rowcount:
                        detected += 1
                        latencies.append(max(0, (now - event_at).total_seconds()))
                    row.last_trade_at = max(
                        utc(row.last_trade_at) if row.last_trade_at else event_at, event_at
                    )
                    for follower in followers:
                        await detect(session, follower, {**trade, "event_id": event_id})
            await session.commit()
    processed = await process_pending()
    elapsed = time.monotonic() - start
    await feed_update(
        "tracking",
        status="API ERROR" if failures else "CONNECTED" if tracked else "IDLE",
        source="polymarket_data_api_polling",
        wallets=len(tracked),
        events=detected,
        failures=failures,
        poll_seconds=settings.copy_poll_seconds,
        cycle_seconds=elapsed,
        latency_samples=latencies[-100:],
        error=f"{failures} wallet polls failed" if failures else None,
        latency_note=(
            "event timestamp to first observation, including upstream "
            "publication delay; not order latency"
        ),
    )
    await feed_update(
        "execution",
        status="CONNECTED" if processed else "IDLE",
        source="paper_observed_depth",
        processed=processed,
    )
    return {"enabled": True, "events": detected, "processed": processed, "cycle_seconds": elapsed}


async def mark_portfolios():
    if settings.use_fixtures:
        return
    from app.services.portfolio import portfolio_view

    async with SessionLocal() as session:
        lots = (
            (await session.execute(select(CopyPosition).where(CopyPosition.shares > 0)))
            .scalars()
            .all()
        )
        followers = list((await session.execute(select(Follower.id))).scalars())
    errors = 0
    for asset, cid in sorted({(p.asset, p.condition_id) for p in lots}):
        try:
            await fetch_execution_data(SimpleNamespace(asset=asset, condition_id=cid))
        except Exception:
            errors += 1
    for fid in followers:
        async with SessionLocal() as session:
            view = await portfolio_view(session, fid)
            session.add(
                EquityPoint(
                    follower_id=fid,
                    cash=view["cash"],
                    equity=view["equity"],
                    realized=view["realized_pnl"],
                    detail={
                        "wallet_pnl": {t["wallet"]: t["total_pnl"] for t in view["traders"]},
                        "reconciled": view["reconciled"],
                        "valuation_status": view["valuation_status"],
                    },
                )
            )
            await session.commit()
    await feed_update(
        "valuation",
        status="API ERROR" if errors else "CONNECTED" if lots else "IDLE",
        source="polymarket_clob_bid_depth",
        positions=len(lots),
        errors=errors,
        error=f"{errors} quote refreshes failed" if errors else None,
    )


async def shadow_observations():
    """Observed post-detection markouts, with actual delay recorded; never called alpha."""
    if settings.use_fixtures or (settings.alpha_enabled and settings.alpha_router_owns_entries):
        return
    now = utcnow()
    async with SessionLocal() as session:
        events = (
            (
                await session.execute(
                    select(LeaderEvent)
                    .where(LeaderEvent.detected_at >= now - timedelta(minutes=3))
                    .order_by(LeaderEvent.detected_at)
                    .limit(100)
                )
            )
            .scalars()
            .all()
        )
        existing = set(
            (
                await session.execute(
                    select(ShadowObservation.event_id, ShadowObservation.horizon).where(
                        ShadowObservation.event_id.in_([e.id for e in events])
                    )
                )
            ).all()
        )
    for event in events:
        due = [
            h
            for h in (1, 5, 15, 30, 60)
            if (event.id, h) not in existing and (now - utc(event.detected_at)).total_seconds() >= h
        ]
        if not due:
            continue
        try:
            book, fee = await fetch_execution_data(event)
        except Exception:
            continue
        observed = utcnow()
        detail = {
            "book": book,
            "fee": asdict(fee) if fee else None,
            "delay_from_detection": (observed - utc(event.detected_at)).total_seconds(),
            "delay_from_leader": (observed - utc(event.event_at)).total_seconds(),
            "kind": "observed_quote_markout",
            "realized_return": None,
        }
        # A late first quote must not masquerade as five different measured horizons.
        for h in due:
            actual = detail["delay_from_detection"]
            async with SessionLocal() as session:
                insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
                await session.execute(
                    insert(ShadowObservation)
                    .values(
                        event_id=event.id,
                        horizon=h,
                        observed_at=observed,
                        detail={
                            **detail,
                            "status": "OBSERVED" if actual <= h + 3 else "MISSED_HORIZON",
                        },
                    )
                    .on_conflict_do_nothing(index_elements=["event_id", "horizon"])
                )
                await session.commit()
