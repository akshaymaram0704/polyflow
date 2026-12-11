"""Current sports quotes for user-directed decisions, never invented model picks."""

import re
from datetime import timedelta

from sqlalchemy import func, select

from app.copying.simulator import FeeSchedule, evidence_time
from app.db.alpha import MarketDefinition, MarketSample
from app.db.evidence import DataState
from app.db.models import Market
from app.scoring.skill import utc


async def sports_quotes(session, now):
    latest = (
        select(MarketSample.asset, func.max(MarketSample.received_at).label("at"))
        .where(
            MarketSample.category == "Sports",
            MarketSample.received_at >= now - timedelta(minutes=5),
        )
        .group_by(MarketSample.asset)
        .subquery()
    )
    pairs = (
        await session.execute(
            select(MarketSample, Market)
            .join(
                latest,
                (MarketSample.asset == latest.c.asset) & (MarketSample.received_at == latest.c.at),
            )
            .join(Market, Market.condition_id == MarketSample.market)
            .where(
                Market.active.is_(True),
                Market.closed.is_(False),
                func.lower(Market.category) == "sports",
            )
            .order_by(MarketSample.persisted_at.desc(), MarketSample.id.desc())
        )
    ).all()
    definitions = {
        m.market: m
        for m in (
            await session.execute(
                select(MarketDefinition).where(
                    MarketDefinition.market.in_({m.condition_id for _, m in pairs})
                )
            )
        ).scalars()
    }
    links = await session.get(DataState, "sports_market_links")
    links = links.value.get("links", {}) if links else {}
    items, seen = [], set()
    for sample, market in pairs:
        if sample.asset in seen:
            continue
        seen.add(sample.asset)
        try:
            observed = evidence_time(sample.book)
            age = (now - observed).total_seconds()
        except (KeyError, ValueError, TypeError, OverflowError):
            observed, age = None, None
        fresh = age is not None and 0 <= age <= 10
        definition = definitions.get(market.condition_id)
        fee = None
        if definition and 0 <= (now - utc(definition.observed_at)).total_seconds() <= 300:
            try:
                fd = definition.proof["fee"]["fd"]
                fee = FeeSchedule(float(fd["r"]), float(fd["e"])).per_share(sample.ask)
            except (KeyError, ValueError, TypeError):
                pass
        slug = links.get(market.condition_id)
        url = (
            f"https://polymarket.com/event/{slug}"
            if isinstance(slug, str) and re.fullmatch(r"[a-zA-Z0-9-]+", slug)
            else None
        )
        cost = sample.ask + fee if fee is not None else None
        items.append(
            dict(
                asset=sample.asset,
                market=sample.market,
                title=market.question,
                outcome=sample.outcome,
                bid=sample.bid,
                ask=sample.ask,
                spread=sample.ask - sample.bid,
                observed_at=utc(sample.received_at),
                quote_verified_at=observed,
                quote_age_seconds=age,
                fresh=fresh,
                quote_status="FRESH" if fresh else "STALE QUOTE",
                quote_source=sample.features.get("source"),
                fee_per_share=fee,
                breakeven_probability=cost,
                profit_if_wins_per_dollar=(1 / cost - 1) if cost and cost > 0 else None,
                market_implied_probability=sample.ask,
                model_probability=None,
                model_edge=None,
                recommendation=False,
                model_status="NO VALIDATED PICK",
                liquidity=market.liquidity,
                polymarket_url=url,
            )
        )
    return sorted(items, key=lambda x: (not x["fresh"], x["spread"], -x["liquidity"], x["asset"]))
