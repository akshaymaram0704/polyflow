"""Incremental, revision-preserving history with per-wallet freshness and visible failures."""

import asyncio
import hashlib
import json
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.clients.polymarket import _as_dt, _as_float, get_client
from app.config import settings
from app.db.base import utcnow
from app.db.evidence import RealizedObservation, SkillSnapshot
from app.db.models import Trader
from app.db.product import TrackedTrader
from app.scoring.skill import skill_score, utc
from app.services.health import feed_update


async def sync_history(session, wallets=None) -> int:
    if settings.use_fixtures:
        return 0
    now = utcnow()
    if wallets is None:
        candidates = (
            await session.execute(
                select(Trader.proxy_wallet, TrackedTrader)
                .outerjoin(TrackedTrader, Trader.proxy_wallet == TrackedTrader.wallet)
                .order_by(TrackedTrader.history_at.asc().nullsfirst(), Trader.proxy_wallet)
            )
        ).all()
        wallets = [
            wallet
            for wallet, tracked in candidates
            if not tracked
            or not tracked.history_at
            or utc(tracked.history_at) < now - timedelta(minutes=settings.history_refresh_minutes)
        ][: settings.history_batch_size]
    if not wallets:
        return 0
    for wallet in wallets:
        tracked = await session.get(TrackedTrader, wallet)
        if tracked is None:
            tracked = TrackedTrader(wallet=wallet, enabled=False, detail={})
            session.add(tracked)
        tracked.history_attempt_at = now
        tracked.status = "DATA SYNCING"
    await session.commit()
    await feed_update(
        "history", status="SYNCING", source="polymarket_closed_positions", batch_size=len(wallets)
    )
    client = get_client()
    sem = asyncio.Semaphore(settings.http_concurrency)

    async def fetch(wallet):
        async with sem:
            try:
                return wallet, await client.get_closed_positions(wallet), None
            except Exception as exc:
                return wallet, [], f"{type(exc).__name__}: {str(exc)[:180]}"

    inserted = failures = 0
    insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
    # Process completed requests immediately; one slow wallet does not hide all results.
    for future in asyncio.as_completed([fetch(w) for w in wallets]):
        wallet, raw_rows, error = await future
        tracked = await session.get(TrackedTrader, wallet)
        if error:
            failures += 1
            tracked.status = "API ERROR"
            tracked.detail = {**tracked.detail, "history_error": error}
            await session.commit()
            continue
        known = utcnow()
        rows = []
        for raw in raw_rows:
            event = _as_dt(raw.get("timestamp"))
            if not event or not raw.get("asset") or not raw.get("conditionId"):
                continue
            canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"))
            rows.append(
                {
                    "fingerprint": hashlib.sha256((wallet + canonical).encode()).hexdigest(),
                    "wallet": wallet,
                    "asset": str(raw["asset"]),
                    "condition_id": raw["conditionId"],
                    "event_at": event,
                    "known_at": known,
                    "cost": _as_float(raw.get("avgPrice")) * _as_float(raw.get("totalBought")),
                    "pnl": _as_float(raw.get("realizedPnl")),
                    "source": "polymarket_closed_positions",
                    "raw": raw,
                }
            )
        for start in range(0, len(rows), 50):
            result = await session.execute(
                insert(RealizedObservation)
                .values(rows[start : start + 50])
                .on_conflict_do_nothing(index_elements=["fingerprint"])
            )
            inserted += result.rowcount
        observations = (
            (
                await session.execute(
                    select(RealizedObservation).where(RealizedObservation.wallet == wallet)
                )
            )
            .scalars()
            .all()
        )
        score = skill_score(
            [
                {
                    k: getattr(r, k)
                    for k in ("event_at", "known_at", "condition_id", "asset", "cost", "pnl")
                }
                for r in observations
            ],
            known,
        )
        session.add(
            SkillSnapshot(
                wallet=wallet,
                as_of=known,
                model_version=score["model_version"],
                score=score["score"],
                eligible=score["eligible"],
                evidence=score,
            )
        )
        tracked.history_at = known
        tracked.status = "WATCH" if score["eligible"] else "INSUFFICIENT DATA"
        tracked.detail = {
            **tracked.detail,
            "history_error": None,
            "history_rows": len(rows),
            "history_bounded": len(raw_rows) >= settings.history_positions_limit,
            "quant_score": score["score"],
            "history_source": "polymarket_closed_positions",
        }
        await session.commit()
    await feed_update(
        "history",
        status="API ERROR" if failures else "COMPLETE",
        source="polymarket_closed_positions",
        rows_inserted=inserted,
        batch_size=len(wallets),
        failures=failures,
        error=f"{failures} wallet requests failed; per-wallet details retained"
        if failures
        else None,
    )
    return inserted
