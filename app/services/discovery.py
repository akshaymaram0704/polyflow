"""Explainable discovery from realized evidence and observed follower executions."""

import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import func, select

from app.copying.simulator import copyability
from app.db.base import utcnow
from app.db.evidence import CopySignal, RealizedObservation, SkillSnapshot
from app.db.models import Market, Trade, Trader, TraderPosition
from app.db.product import LeaderEvent, ShadowObservation, TrackedTrader, TraderAllocation
from app.scoring.skill import utc


async def discovery_rows(session):
    latest = (
        select(SkillSnapshot.wallet, func.max(SkillSnapshot.id).label("id"))
        .group_by(SkillSnapshot.wallet)
        .subquery()
    )
    scores = {
        s.wallet: s
        for s in (
            await session.execute(
                select(SkillSnapshot).join(latest, SkillSnapshot.id == latest.c.id)
            )
        ).scalars()
    }
    tracked = {t.wallet: t for t in (await session.execute(select(TrackedTrader))).scalars()}
    attempts = defaultdict(list)
    for signal in (
        await session.execute(
            select(CopySignal).where(
                CopySignal.state.in_(("FILLED", "PARTIALLY_FILLED", "FAILED", "SKIPPED"))
            )
        )
    ).scalars():
        if "fill_fraction" in signal.decision:
            attempts[signal.wallet].append(signal.decision)
    followers = defaultdict(int)
    for a in (
        await session.execute(select(TraderAllocation).where(TraderAllocation.status == "ACTIVE"))
    ).scalars():
        followers[a.wallet] += 1
    now, rows = utcnow(), []
    for trader in (await session.execute(select(Trader))).scalars():
        wallet = trader.proxy_wallet
        score, tracking = scores.get(wallet), tracked.get(wallet)
        evidence = score.evidence if score else {}
        cp = copyability(attempts[wallet])
        fresh = bool(
            tracking
            and tracking.history_at
            and now - utc(tracking.history_at) < timedelta(minutes=90)
        )
        status = "INSUFFICIENT DATA"
        strengths, weaknesses = [], []
        if not tracking or not tracking.history_at:
            status = (
                tracking.status if tracking and tracking.status == "API ERROR" else "DATA SYNCING"
            )
        elif score and score.eligible:
            status = "WATCH"
            strengths += [
                f"{evidence.get('markets', 0)} distinct completed markets",
                f"{evidence.get('active_days', 0)} observed active days",
            ]
            if evidence.get("lower_bound_log_return", 0) > 0:
                strengths.append("positive conservative bound on historical opportunity returns")
            if cp["score"] is not None and cp["score"] >= 50 and fresh:
                status = "COPYABLE"
            if (
                evidence.get("concentration_hhi", 0) > 0.5
                or evidence.get("worst_opportunity_return", 0) <= -0.9
            ):
                status = "HIGH RISK"
                weaknesses.append("concentrated history or a near-total opportunity loss")
        if not fresh:
            weaknesses.append("history syncing, failed, or older than 90 minutes")
            if status == "COPYABLE":
                status = "WATCH"
        capacities = [a.get("capacity_usd", a.get("capacity")) for a in attempts[wallet]]
        capacities = [c for c in capacities if c is not None]
        if capacities and statistics.median(capacities) < 5:
            status = "LOW LIQUIDITY"
        if tracking and tracking.detail.get("history_error"):
            status = "API ERROR"
        if cp["score"] is None:
            weaknesses.append("fewer than 20 measured paper execution attempts")
        weaknesses += [
            "expected follower return is not validated",
            "closed positions do not establish portfolio drawdown",
        ]
        rows.append(
            {
                "wallet": wallet,
                "name": trader.username,
                "quant_score": score.score if score and tracking and tracking.history_at else None,
                "model_version": score.model_version if score else None,
                "model_status": "UNVALIDATED",
                "copyability_score": cp["score"],
                "copyability": cp,
                "expected_copy_return": None,
                "follower_simulation_return": None,
                "trader_return": evidence.get("roi"),
                "capture_ratio": None,
                "max_drawdown": None,
                "consistency": evidence.get("median_return"),
                "sample_confidence": evidence.get("confidence_weight")
                if evidence.get("eligible")
                else None,
                "markets": evidence.get("markets", 0),
                "active_days": evidence.get("active_days", 0),
                "span_days": evidence.get("span_days", 0),
                "capacity": statistics.median(capacities) if capacities else None,
                "followers": followers[wallet],
                "status": status,
                "history_at": utc(tracking.history_at).isoformat()
                if tracking and tracking.history_at
                else None,
                "history_error": tracking.detail.get("history_error") if tracking else None,
                "history_bounded": tracking.detail.get("history_bounded") if tracking else None,
                "tracking": bool(tracking and tracking.enabled),
                "last_trade_seen": utc(tracking.last_trade_at).isoformat()
                if tracking and tracking.last_trade_at
                else None,
                "strengths": strengths,
                "weaknesses": weaknesses,
                "evidence": evidence,
            }
        )
    return sorted(
        rows, key=lambda r: (r["quant_score"] is None, -(r["quant_score"] or 0), r["wallet"])
    )


async def trader_detail(session, wallet):
    rows = await discovery_rows(session)
    row = next((r for r in rows if r["wallet"] == wallet), None)
    if row is None:
        return None
    raw = (
        await session.execute(
            select(RealizedObservation)
            .where(RealizedObservation.wallet == wallet)
            .order_by(RealizedObservation.known_at)
        )
    ).scalars()
    latest = {}
    for r in raw:
        latest[(r.condition_id, r.asset)] = r
    history = sorted(latest.values(), key=lambda r: utc(r.event_at), reverse=True)
    wins = [r.pnl for r in history if r.pnl > 0]
    losses = [r.pnl for r in history if r.pnl < 0]
    closed = []
    categories = defaultdict(lambda: {"markets": set(), "cost": 0, "pnl": 0})
    for r in history:
        m = await session.get(Market, r.condition_id)
        category = m.category if m and m.category else "Unclassified"
        categories[category]["markets"].add(r.condition_id)
        categories[category]["cost"] += r.cost
        categories[category]["pnl"] += r.pnl
        closed.append(
            {
                "asset": r.asset,
                "condition_id": r.condition_id,
                "title": r.raw.get("title") or (m.question if m else r.condition_id),
                "outcome": r.raw.get("outcome"),
                "event_at": utc(r.event_at).isoformat(),
                "known_at": utc(r.known_at).isoformat(),
                "cost": r.cost,
                "pnl": r.pnl,
                "roi": r.pnl / r.cost if r.cost else None,
            }
        )
    positions = (
        await session.execute(select(TraderPosition).where(TraderPosition.proxy_wallet == wallet))
    ).scalars()
    public_positions = [
        {
            "asset": p.asset,
            "condition_id": p.condition_id,
            "outcome": p.outcome,
            "shares": p.size,
            "average_price": p.avg_price,
            "observed_price": p.cur_price,
            "observed_at": utc(p.fetched_at).isoformat(),
            "pnl": p.cash_pnl,
        }
        for p in positions
        if p.size > 0 and not p.redeemable
    ]
    events = list(
        (
            await session.execute(
                select(LeaderEvent)
                .where(LeaderEvent.wallet == wallet)
                .order_by(LeaderEvent.event_at.desc())
                .limit(100)
            )
        ).scalars()
    )
    trades = [
        {
            "id": e.id,
            "asset": e.asset,
            "title": e.title,
            "outcome": e.outcome,
            "side": e.side,
            "price": e.price,
            "size": e.size,
            "at": utc(e.event_at).isoformat(),
            "detected_at": utc(e.detected_at).isoformat(),
            "source": e.source,
        }
        for e in events
    ]
    if not trades:
        old = (
            await session.execute(
                select(Trade)
                .where(Trade.wallet == wallet)
                .order_by(Trade.timestamp.desc())
                .limit(100)
            )
        ).scalars()
        trades = [
            {
                "id": t.id,
                "asset": t.asset,
                "title": t.condition_id,
                "outcome": t.outcome,
                "side": t.side,
                "price": t.price,
                "size": t.size,
                "at": utc(t.timestamp).isoformat() if t.timestamp else None,
                "detected_at": None,
                "source": "historical_public_trade",
            }
            for t in old
        ]
    shadow = (
        list(
            (
                await session.execute(
                    select(ShadowObservation).where(
                        ShadowObservation.event_id.in_([e.id for e in events])
                    )
                )
            ).scalars()
        )
        if events
        else []
    )
    now = utcnow()
    recent = {}
    for days in (7, 30, 90):
        selected = [r for r in history if utc(r.event_at) >= now - timedelta(days=days)]
        cost = sum(r.cost for r in selected)
        recent[str(days)] = {
            "cost": cost,
            "pnl": sum(r.pnl for r in selected),
            "roi": sum(r.pnl for r in selected) / cost if cost else None,
        }
    # Observed cumulative realized P&L is useful, but explicitly not a trader equity curve.
    cumulative, curve = 0.0, []
    for r in reversed(history):
        cumulative += r.pnl
        curve.append({"at": utc(r.event_at).isoformat(), "realized_pnl": cumulative})
    return {
        **row,
        "historical_positions": closed,
        "recent_trades": trades,
        "public_positions": public_positions,
        "completed_positions": len(history),
        "average_winner": statistics.fmean(wins) if wins else None,
        "average_loser": statistics.fmean(losses) if losses else None,
        "profit_factor": sum(wins) / -sum(losses) if losses else None,
        "win_rate": len(wins) / len(history) if history else None,
        "risk_adjusted_return": None,
        "leader_equity_curve": None,
        "realized_pnl_curve": curve,
        "drawdown_curve": None,
        "recent_returns": recent,
        "category_breakdown": [
            {"category": c, **v, "markets": len(v["markets"])} for c, v in categories.items()
        ],
        "alpha_decay": None,
        "shadow_observations": len(shadow),
        "simulation": {
            "status": "INSUFFICIENT EXECUTION HISTORY",
            "return": None,
            "reason": (
                "Closed-position ROI cannot reconstruct delayed follower "
                "fills, historical books or contemporaneous selection."
            ),
        },
        "metric_definitions": {
            "quant": (
                "Conservative bound on recency-weighted, market-grouped log "
                "opportunity returns; not win probability."
            ),
            "sample_confidence": (
                "Effective likelihood weight / (10 + effective weight), not predictive confidence."
            ),
            "copyability": (
                "95% Wilson lower bound on >=80% paper fill reliability "
                "across at least 20 attempts; not alpha capture."
            ),
            "roi": (
                "Realized P&L / observed cost of closed positions. Excludes "
                "unsold inventory; not account return."
            ),
        },
    }
