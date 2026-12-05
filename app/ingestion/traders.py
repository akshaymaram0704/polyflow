"""Trader discovery + position ingestion.

We discover candidate traders from the *holders* of the highest-volume markets
(robust and key-less), then snapshot each trader's positions + PnL from the Data
API. Positions are stored as a fresh snapshot per sync (old rows for the trader
are replaced), since Polymarket's ``/positions`` already returns current state.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.polymarket import get_client
from app.config import settings
from app.db.base import utcnow
from app.db.models import Market, Trade, Trader, TraderPosition
from app.logging import get_logger

log = get_logger(__name__)


class PartialDiscoveryError(RuntimeError):
    def __init__(self, failures, total, synced):
        self.failures, self.total, self.synced = failures, total, synced
        super().__init__(
            f"Public position sync failed for {failures}/{total} wallets; "
            f"{synced} successful snapshots retained"
        )


async def _discover_wallets(session: AsyncSession, top_markets: int) -> list[str]:
    """Aggregate holders across the top markets, ranked by total holding size."""
    client = get_client()
    result = await session.execute(
        select(Market.condition_id)
        .where(Market.active.is_(True))
        .order_by(Market.volume.desc())
        .limit(top_markets)
    )
    condition_ids = [row[0] for row in result.all()]

    totals: dict[str, float] = {}

    async def _collect(cid: str) -> None:
        for h in await client.get_holders(cid, limit=settings.holders_per_market):
            w = h.get("wallet")
            if w:
                totals[w] = totals.get(w, 0.0) + h.get("amount", 0.0)

    # Bounded concurrency across markets.
    sem = asyncio.Semaphore(settings.http_concurrency)

    async def _guarded(cid: str) -> None:
        async with sem:
            await _collect(cid)

    await asyncio.gather(*(_guarded(cid) for cid in condition_ids))

    # Fallback / augmentation: also seed candidates from wallets seen in recent
    # trades. Robust when /holders is empty or its shape has drifted.
    trade_wallets = await session.execute(
        select(Trade.wallet).where(Trade.wallet.is_not(None)).distinct()
    )
    for (w,) in trade_wallets.all():
        totals.setdefault(w, 0.0)

    ranked = sorted(totals, key=lambda w: totals[w], reverse=True)
    if ranked:
        log.info("_discover_wallets: %d candidate wallets", len(ranked))
    return ranked[: settings.top_traders]


async def sync_traders(session: AsyncSession, top_markets: int = 150) -> int:
    """Discover top traders and snapshot their positions. Returns traders synced."""
    client = get_client()
    wallets = await _discover_wallets(session, top_markets)

    sem = asyncio.Semaphore(min(settings.http_concurrency, 5))
    failures = 0

    async def _fetch(wallet: str) -> tuple[str, list[dict] | None]:
        nonlocal failures
        async with sem:
            try:
                positions = await client.get_positions(wallet, limit=200)
                await asyncio.sleep(0.05)  # gentle pacing for the Data API
                return wallet, positions
            except Exception:  # noqa: BLE001 - skip a wallet, never crash the batch
                failures += 1
                return wallet, None

    results = await asyncio.gather(*(_fetch(w) for w in wallets))
    if failures:
        log.warning(
            "sync_traders: %d/%d position fetches failed (likely rate limits) — "
            "lower POLYFLOW_TOP_TRADERS or POLYFLOW_HTTP_CONCURRENCY if persistent",
            failures,
            len(wallets),
        )

    now = utcnow()
    synced = 0
    valid_markets = set((await session.execute(select(Market.condition_id))).scalars())
    for wallet, positions in results:
        if positions is None:
            continue
        trader = await session.get(Trader, wallet)
        if trader is None:
            trader = Trader(proxy_wallet=wallet, first_seen=now)
            session.add(trader)
        trader.last_seen = now
        trader.username = (positions[0].get("username") if positions else None) or trader.username
        trader.total_pnl = sum(
            p.get("cash_pnl", 0.0) + p.get("realized_pnl", 0.0) for p in positions
        )
        trader.total_volume = sum(p.get("initial_value", 0.0) for p in positions)
        trader.position_count = len(positions)

        # Replace the position snapshot for this trader.
        await session.execute(delete(TraderPosition).where(TraderPosition.proxy_wallet == wallet))
        await session.flush()  # parent must exist before inserting positions
        seen_assets = set()
        position_rows = []
        for p in positions:
            if not p.get("asset") or p["asset"] in seen_assets:
                continue
            seen_assets.add(p["asset"])
            position_rows.append(
                dict(
                    proxy_wallet=wallet,
                    condition_id=p.get("condition_id")
                    if p.get("condition_id") in valid_markets
                    else None,
                    asset=p["asset"],
                    outcome=p.get("outcome"),
                    size=p.get("size", 0.0),
                    avg_price=p.get("avg_price", 0.0),
                    cur_price=p.get("cur_price", 0.0),
                    initial_value=p.get("initial_value", 0.0),
                    current_value=p.get("current_value", 0.0),
                    cash_pnl=p.get("cash_pnl", 0.0),
                    percent_pnl=p.get("percent_pnl", 0.0),
                    realized_pnl=p.get("realized_pnl", 0.0),
                    redeemable=p.get("redeemable", False),
                    fetched_at=now,
                )
            )
        if position_rows:
            await session.execute(insert(TraderPosition), position_rows)
        synced += 1
        # One wallet per transaction: research must not monopolize SQLite's writer lock.
        await session.commit()

    await session.commit()
    log.info("sync_traders: synced %d traders (from %d candidates)", synced, len(wallets))
    if failures:
        raise PartialDiscoveryError(failures, len(wallets), synced)
    return synced
