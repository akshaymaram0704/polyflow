"""Conservative resting-order observations, independent of financial ledger fills."""

import math
from datetime import timedelta

from sqlalchemy import select

from app.db.alpha import MarketSample, MarkoutAnchor, PaperOrderObservation, TapeEvent
from app.db.base import utcnow
from app.scoring.skill import utc

ORDER_TRANSITIONS = {
    "CREATED": {"VALIDATED", "REJECTED"},
    "VALIDATED": {"SUBMITTED", "REJECTED"},
    "SUBMITTED": {"ACKNOWLEDGED", "REJECTED", "UNKNOWN"},
    "ACKNOWLEDGED": {"PARTIAL_FILL", "FILLED", "CANCEL_PENDING", "FAILED", "UNKNOWN"},
    "PARTIAL_FILL": {"PARTIAL_FILL", "FILLED", "CANCEL_PENDING", "UNKNOWN"},
    "CANCEL_PENDING": {"CANCELLED", "FILLED", "PARTIAL_FILL", "UNKNOWN"},
    "UNKNOWN": set(),
    "FILLED": set(),
    "CANCELLED": set(),
    "REJECTED": set(),
    "FAILED": set(),
}


def order_transition(order, state, at, **detail):
    if state not in ORDER_TRANSITIONS.get(order.state, set()):
        raise ValueError(f"invalid order transition {order.state} -> {state}")
    order.detail = {
        **order.detail,
        "transitions": order.detail.get("transitions", [])
        + [{"from": order.state, "to": state, "at": at.isoformat(), **detail}],
    }
    order.state = state


def conservative_queue(order, events):
    """Only opposite aggressor trades at exactly the limit consume visible queue.

    Cancellations never advance our assumed queue. Hidden liquidity, other new orders,
    omitted/duplicated prints and venue priority remain unknown: label is SIMULATED.
    Strictly earlier than entry prints cannot fill the order.
    """
    eligible = []
    for event in events:
        if event.kind != "last_trade_price" or not event.valid:
            continue
        if not utc(order.placed_at) < utc(event.source_at) <= utc(order.expires_at):
            continue
        if utc(event.received_at) > utc(order.expires_at) + timedelta(seconds=2):
            continue
        raw = event.raw
        if raw.get("side") != ("SELL" if order.side == "BUY" else "BUY"):
            continue
        if abs(float(raw.get("price", -1)) - order.limit_price) > 1e-8:
            continue
        size = float(raw.get("size", 0))
        if math.isfinite(size) and size > 0:
            eligible.append((utc(event.source_at), size))
    eligible.sort()
    remaining, filled, first = order.queue_ahead, 0.0, None
    for at, size in eligible:
        available = max(0, size - remaining)
        remaining = max(0, remaining - size)
        qty = min(order.shares - filled, available)
        if qty > 0 and first is None:
            first = at
        filled += qty
    return dict(
        simulated_shares=filled,
        queue_remaining=remaining,
        first_fill_at=first.isoformat() if first else None,
        source="SIMULATED_PUBLIC_TRADE_QUEUE",
        live_calibrated=False,
    )


async def observe_orders(session, now=None):
    now = utc(now or utcnow())
    orders = list(
        (
            await session.execute(
                select(PaperOrderObservation)
                .where(
                    PaperOrderObservation.state == "OBSERVING",
                    PaperOrderObservation.expires_at <= now - timedelta(seconds=2),
                )
                .limit(500)
            )
        ).scalars()
    )
    for order in orders:
        events = list(
            (
                await session.execute(
                    select(TapeEvent)
                    .where(
                        TapeEvent.asset == order.asset,
                        TapeEvent.kind != "rest_book",
                        TapeEvent.source_at > order.placed_at,
                        TapeEvent.source_at <= order.expires_at,
                    )
                    .order_by(TapeEvent.source_at)
                )
            ).scalars()
        )
        samples = list(
            (
                await session.execute(
                    select(MarketSample)
                    .where(
                        MarketSample.asset == order.asset,
                        MarketSample.connection != "rest-confirmation",
                        MarketSample.received_at >= order.placed_at,
                        MarketSample.received_at <= order.expires_at,
                    )
                    .order_by(MarketSample.received_at)
                )
            ).scalars()
        )
        connection = order.detail["connection"]
        # This verifies observed coverage, not a guarantee of venue sequence completeness.
        times = (
            [utc(order.placed_at)] + [utc(s.received_at) for s in samples] + [utc(order.expires_at)]
        )
        coverage = bool(samples) and all(s.connection == connection for s in samples)
        coverage = coverage and all(
            (b - a).total_seconds() <= 5 for a, b in zip(times, times[1:], strict=False)
        )
        coverage = coverage and all(e.connection == connection for e in events)
        result = (
            conservative_queue(order, events)
            if coverage
            else {"simulated_shares": None, "source": "SIMULATED_PUBLIC_TRADE_QUEUE"}
        )
        order.state = (
            "SIMULATED_FILLED"
            if coverage and result["simulated_shares"] >= order.shares
            else "SIMULATED_PARTIAL"
            if coverage and result["simulated_shares"] > 0
            else "SIMULATED_UNFILLED"
            if coverage
            else "UNKNOWN_COVERAGE"
        )
        result["coverage_verified"] = coverage
        result["observed_at"] = now.isoformat()
        result["fills_by_horizon"] = {}
        if coverage:
            from types import SimpleNamespace

            for h in (1, 5, 30):
                view = SimpleNamespace(
                    placed_at=order.placed_at,
                    expires_at=utc(order.placed_at) + timedelta(seconds=h),
                    side=order.side,
                    limit_price=order.limit_price,
                    queue_ahead=order.queue_ahead,
                    shares=order.shares,
                )
                result["fills_by_horizon"][str(h)] = (
                    conservative_queue(view, events)["simulated_shares"] / order.shares
                )
        order.detail = {**order.detail, "result": result}
        if coverage and result.get("first_fill_at"):
            source = order.detail["market"]
            session.add(
                MarkoutAnchor(
                    id="maker:" + order.id,
                    kind="SIMULATED_MAKER_FILL",
                    asset=order.asset,
                    market=source,
                    category=order.detail["category"],
                    side=order.side,
                    event_at=utc(result["first_fill_at"]),
                    known_at=now,
                    price=order.limit_price,
                    features={
                        "order_id": order.id,
                        "simulation": True,
                        "features": order.detail["features"],
                    },
                )
            )
    return len(orders)
