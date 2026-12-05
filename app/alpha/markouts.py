"""Forward-only labels for trades, predictions, skips and paper order fills."""

from datetime import timedelta

from sqlalchemy import and_, exists, or_, select

from app.db.alpha import MarketSample, Markout, MarkoutAnchor
from app.db.base import utcnow
from app.db.evidence import MarketResolution
from app.db.models import Market
from app.db.product import LeaderEvent
from app.db.session import SessionLocal
from app.scoring.skill import utc

HORIZONS = (1, 5, 15, 30, 60, 300, 900, 1800, 3600)


def tolerance(horizon):
    return max(0.5, min(5, horizon * 0.1))


async def anchor_trades():
    async with SessionLocal() as session:
        events = list(
            (
                await session.execute(
                    select(LeaderEvent)
                    .where(
                        ~exists(
                            select(MarkoutAnchor.id).where(
                                MarkoutAnchor.id == "trade:" + LeaderEvent.id
                            )
                        )
                    )
                    .order_by(LeaderEvent.detected_at.desc())
                    .limit(500)
                )
            ).scalars()
        )
        for e in events:
            # Features must have actually been persisted by the decision/detection time.
            sample = (
                await session.execute(
                    select(MarketSample)
                    .where(
                        MarketSample.asset == e.asset,
                        MarketSample.persisted_at <= e.detected_at,
                        MarketSample.source_at <= e.detected_at,
                        MarketSample.received_at >= utc(e.detected_at) - timedelta(seconds=10),
                    )
                    .order_by(MarketSample.received_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            market = await session.get(Market, e.condition_id)
            session.add(
                MarkoutAnchor(
                    id="trade:" + e.id,
                    kind="TRADER_TRADE",
                    asset=e.asset,
                    market=e.condition_id,
                    wallet=e.wallet,
                    category=market.category or "unknown" if market else "unknown",
                    side=e.side,
                    event_at=e.event_at,
                    known_at=e.detected_at,
                    price=e.price,
                    features={
                        "sample_id": sample.id if sample else None,
                        "microstructure": sample.features if sample else None,
                        "size": e.size,
                        "outcome": e.outcome,
                        "missing_contemporaneous_features": sample is None,
                    },
                )
            )
        await session.commit()
    return len(events)


async def generate_markouts(now=None):
    now = utc(now or utcnow())
    counts = {"OBSERVED": 0, "MISSING_COVERAGE": 0, "RESOLVED": 0}
    for h in HORIZONS:
        async with SessionLocal() as session:
            anchors = list(
                (
                    await session.execute(
                        select(MarkoutAnchor)
                        .where(
                            MarkoutAnchor.event_at <= now - timedelta(seconds=h + tolerance(h)),
                            ~exists(
                                select(Markout.id).where(
                                    Markout.anchor_id == MarkoutAnchor.id, Markout.horizon == h
                                )
                            ),
                        )
                        .order_by(MarkoutAnchor.event_at.desc())
                        .limit(400)
                    )
                ).scalars()
            )
            for a in anchors:
                target = utc(a.event_at) + timedelta(seconds=h)
                sample = (
                    await session.execute(
                        select(MarketSample)
                        .where(
                            MarketSample.asset == a.asset,
                            MarketSample.received_at >= target,
                            MarketSample.received_at <= target + timedelta(seconds=tolerance(h)),
                            or_(
                                MarketSample.source_at >= target - timedelta(seconds=2),
                                and_(
                                    MarketSample.connection == "rest-confirmation",
                                    MarketSample.book["verification_source"].as_string()
                                    == "official_clob_rest",
                                ),
                            ),
                            MarketSample.source_at <= MarketSample.received_at,
                            MarketSample.persisted_at <= now,
                        )
                        .order_by(MarketSample.received_at)
                        .limit(1)
                    )
                ).scalar_one_or_none()
                direction = 1 if a.side == "BUY" else -1
                status = "OBSERVED" if sample else "MISSING_COVERAGE"
                counts[status] += 1
                session.add(
                    Markout(
                        anchor_id=a.id,
                        horizon=h,
                        target_at=target,
                        known_at=now,
                        status=status,
                        value=direction * (sample.midpoint - a.price) if sample else None,
                        executable_value=direction
                        * ((sample.bid if a.side == "BUY" else sample.ask) - a.price)
                        if sample
                        else None,
                        sample_id=sample.id if sample else None,
                        detail={
                            "definition": "Signed midpoint change; exit touch BEFORE fees/depth",
                            "reference_price": a.price,
                            "reference_kind": a.kind,
                            "actual_seconds": (
                                utc(sample.received_at) - utc(a.event_at)
                            ).total_seconds()
                            if sample
                            else None,
                            "source_at": utc(sample.source_at).isoformat() if sample else None,
                            "received_at": utc(sample.received_at).isoformat() if sample else None,
                            "tolerance_seconds": tolerance(h),
                        },
                    )
                )
            await session.commit()
    async with SessionLocal() as session:
        pairs = (
            await session.execute(
                select(MarkoutAnchor, MarketResolution)
                .join(MarketResolution, MarkoutAnchor.market == MarketResolution.condition_id)
                .where(
                    MarketResolution.observed_at <= now,
                    ~exists(
                        select(Markout.id).where(
                            Markout.anchor_id == MarkoutAnchor.id, Markout.horizon == -1
                        )
                    ),
                )
                .limit(1000)
            )
        ).all()
        for a, resolution in pairs:
            value = (1 if a.side == "BUY" else -1) * (
                float(a.asset == resolution.winning_asset) - a.price
            )
            session.add(
                Markout(
                    anchor_id=a.id,
                    horizon=-1,
                    target_at=resolution.observed_at,
                    known_at=now,
                    status="RESOLVED",
                    value=value,
                    executable_value=None,
                    detail={"source": resolution.source, "official_resolution": resolution.raw},
                )
            )
            counts["RESOLVED"] += 1
        await session.commit()
    return counts
