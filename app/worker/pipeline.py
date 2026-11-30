"""Pipeline job functions shared by the scheduler, the CLI and tests.

Each job opens its own session so it can run standalone or on a timer. The
functions are deliberately small orchestrators over the ingestion + scoring
modules so they can be composed (``run_full_cycle``) or triggered individually.
"""

from __future__ import annotations

import asyncio

from app.config import settings
from app.db.session import SessionLocal
from app.ingestion.history import sync_history
from app.ingestion.markets import sync_markets
from app.ingestion.traders import sync_traders
from app.ingestion.trades import sync_trades
from app.logging import get_logger
from app.scoring.evidence import run_skill_scoring
from app.scoring.ranking import run_scoring
from app.services.health import feed_update

log = get_logger(__name__)

# The most recently tracked outcome-token ids (refreshed on each market sync).
_tracked_tokens: list[str] = []


def tracked_tokens() -> list[str]:
    return list(_tracked_tokens)


async def job_sync_markets() -> list[str]:
    global _tracked_tokens
    async with SessionLocal() as session:
        _tracked_tokens = await sync_markets(session)
    return _tracked_tokens


async def job_sync_trades() -> int:
    async with SessionLocal() as session:
        return await sync_trades(session)


async def job_sync_traders() -> int:
    from app.ingestion.traders import PartialDiscoveryError

    await feed_update("discovery", status="SYNCING", source="polymarket_holders_and_trades")
    try:
        async with SessionLocal() as session:
            count = await sync_traders(session)
        await feed_update(
            "discovery", status="COMPLETE", source="polymarket_holders_and_trades", wallets=count
        )
        return count
    except PartialDiscoveryError as exc:
        await feed_update(
            "discovery",
            status="PARTIAL" if exc.synced else "API ERROR",
            source="polymarket_holders_and_trades",
            error=str(exc),
            wallets=exc.synced,
            failed_wallets=exc.failures,
            candidates=exc.total,
        )
        return exc.synced
    except Exception as exc:
        await feed_update(
            "discovery",
            status="API ERROR",
            source="polymarket_holders_and_trades",
            error=str(exc)[:180],
        )
        raise


async def job_scoring() -> dict[str, int]:
    async with SessionLocal() as session:
        result = await run_scoring(session) if settings.use_fixtures else {}
        result["eligible_skill"] = await run_skill_scoring(session)
        return result


_history_lock = asyncio.Lock()


async def job_history() -> int:
    if _history_lock.locked():
        return 0
    async with _history_lock:
        async with SessionLocal() as session:
            return await sync_history(session)


async def run_full_cycle() -> dict[str, object]:
    """Run the entire pipeline once, in dependency order."""
    tokens = await job_sync_markets()
    trades = await job_sync_trades()
    traders = await job_sync_traders()
    await job_history()
    scoring = await job_scoring()
    result = {
        "markets_tokens": len(tokens),
        "trades_inserted": trades,
        "traders_synced": traders,
        **scoring,
    }
    log.info("run_full_cycle complete: %s", result)
    return result
