"""Paper cash settlement only from explicit exchange resolution, never a 99c quote."""

import hashlib

from sqlalchemy import select

from app.clients.polymarket import get_client
from app.config import settings
from app.copying.service import lock
from app.db.base import utcnow
from app.db.evidence import (
    CopyAudit,
    CopyFill,
    CopyPosition,
    CopySignal,
    Follower,
    MarketResolution,
)
from app.db.models import Market, Order
from app.db.session import SessionLocal


async def settle_portfolio(session, follower_id):
    await lock(session)
    follower = await session.get(Follower, follower_id)
    if follower is None:
        await session.rollback()
        return 0
    rows = (
        await session.execute(
            select(CopyPosition, MarketResolution)
            .join(MarketResolution, MarketResolution.condition_id == CopyPosition.condition_id)
            .where(CopyPosition.follower_id == follower_id, CopyPosition.shares > 0)
        )
    ).all()
    count = 0
    for pos, resolution in rows:
        key = hashlib.sha256(
            f"settle:{follower_id}:{pos.id}:{resolution.winning_asset}".encode()
        ).hexdigest()
        if await session.get(CopySignal, key):
            continue
        price = float(pos.asset == resolution.winning_asset)
        payoff = pos.shares * price
        signal = CopySignal(
            id=key,
            follower_id=follower_id,
            wallet=pos.wallet,
            asset=pos.asset,
            condition_id=pos.condition_id,
            side="SELL",
            leader_price=price,
            leader_size=0,
            event_at=resolution.observed_at,
            detected_at=resolution.observed_at,
            state="FILLED",
            decision={
                "reason": "official resolution",
                "source": resolution.source,
                "resolution": resolution.raw,
                "mode": "paper",
            },
        )
        session.add(signal)
        await session.flush()
        session.add(
            CopyFill(
                signal_id=key,
                follower_id=follower_id,
                asset=pos.asset,
                side="SELL",
                shares=pos.shares,
                notional=payoff,
                fees=0,
                price=price,
                realized_pnl=payoff - pos.cost,
                filled_at=resolution.observed_at,
            )
        )
        follower.cash += payoff
        pos.shares = pos.cost = 0
        session.add(
            CopyAudit(
                follower_id=follower_id,
                signal_id=key,
                action="SETTLEMENT",
                detail={"payoff": payoff, "resolution_source": resolution.source},
            )
        )
        count += 1
    await session.commit()
    return count


async def reconcile_paper():
    if settings.use_fixtures:
        return
    async with SessionLocal() as session:
        cids = set(
            (
                await session.execute(
                    select(CopyPosition.condition_id).where(CopyPosition.shares > 0)
                )
            ).scalars()
        )
        cids.update(
            (
                await session.execute(select(Order.condition_id).where(Order.status == "filled"))
            ).scalars()
        )
        followers = list((await session.execute(select(Follower.id))).scalars())
    for cid in sorted(c for c in cids if c):
        try:
            raw = await get_client().get_resolution(cid)
        except Exception:
            continue
        winners = [str(t["token_id"]) for t in raw.get("tokens", []) if t.get("winner") is True]
        if raw.get("condition_id") != cid or raw.get("closed") is not True or len(winners) != 1:
            continue
        async with SessionLocal() as session:
            if await session.get(MarketResolution, cid) is None:
                session.add(
                    MarketResolution(
                        condition_id=cid, winning_asset=winners[0], observed_at=utcnow(), raw=raw
                    )
                )
            market = await session.get(Market, cid)
            if market:
                market.closed, market.active = True, False
            await session.commit()
    for follower_id in followers:
        async with SessionLocal() as session:
            await settle_portfolio(session, follower_id)
