"""Canonical copy signal lifecycle; also used by isolated research replays.

No exchange orders. Detection is at-least-once; terminal decisions and fills are
atomic under a database lock. SQLite BEGIN IMMEDIATE / Postgres advisory lock
serialize decisions and controls across processes, not just asyncio tasks.
"""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from dataclasses import asdict

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.clients.polymarket import get_client
from app.config import settings
from app.copying.risk import CopyPolicy, size_budget
from app.copying.simulator import FeeSchedule, book_time, copyability, evidence_time, simulate_fill
from app.db.base import utcnow
from app.db.evidence import (
    CopyAudit,
    CopyFill,
    CopyPosition,
    CopySignal,
    DataState,
    Follower,
    SkillSnapshot,
)
from app.db.models import Market
from app.db.product import EquityPoint, LeaderEvent, ObservedQuote, TraderAllocation
from app.scoring.skill import utc

TERMINAL = {"FILLED", "PARTIALLY_FILLED", "SKIPPED", "FAILED", "EXPIRED", "CANCELLED"}
TRANSITIONS = {
    "DETECTED": {"VALIDATED", "EXPIRED", "CANCELLED", "FAILED"},
    "VALIDATED": {"ELIGIBLE", "SKIPPED", "EXPIRED", "CANCELLED", "FAILED"},
    "ELIGIBLE": {"EXECUTION_ATTEMPT", "SKIPPED"},
    "EXECUTION_ATTEMPT": {"FILLED", "PARTIALLY_FILLED", "FAILED"},
}


async def lock(session):
    if session.in_transaction():
        raise RuntimeError("Copy transaction must begin before any database read")
    if session.bind.dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))
    else:
        await session.execute(text("SELECT pg_advisory_xact_lock(7270461)"))


def transition(session, signal, state, **detail):
    if state not in TRANSITIONS.get(signal.state, set()):
        raise ValueError(f"invalid transition {signal.state} -> {state}")
    session.add(
        CopyAudit(
            follower_id=signal.follower_id,
            signal_id=signal.id,
            action=state,
            detail={"from": signal.state, **detail},
        )
    )
    signal.state = state
    signal.decision = {**signal.decision, **detail}


async def detect(session, follower: Follower, trade: dict) -> str | None:
    """Natural-key dedupe is best effort: public fills lack log_index.

    Full raw fingerprint is retained; same transaction can contain multiple fills.
    If transaction/timestamp/side is missing, never guess a leader event.
    """
    required = ("wallet", "asset", "condition_id", "tx_hash", "timestamp", "side")
    if any(not trade.get(k) for k in required) or trade["side"] not in ("BUY", "SELL"):
        return None
    wallet = trade["wallet"].lower()
    if wallet not in CopyPolicy(**follower.policy).leaders:
        return None
    event = utc(trade["timestamp"])
    if event < utc(follower.created_at):
        return None  # do not replay pre-subscription trades on startup
    natural = {k: trade.get(k) for k in (*required, "price", "size")}
    natural["timestamp"] = event.isoformat()
    natural["wallet"] = wallet
    natural["tx_hash"] = str(natural["tx_hash"]).lower()
    try:
        natural["price"], natural["size"] = float(trade["price"]), float(trade["size"])
        if (
            not 0 < natural["price"] < 1
            or not math.isfinite(natural["size"])
            or natural["size"] <= 0
        ):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    allocation = (
        await session.execute(
            select(TraderAllocation).where(
                TraderAllocation.follower_id == follower.id, TraderAllocation.wallet == wallet
            )
        )
    ).scalar_one_or_none()
    if allocation and event < utc(allocation.started_at):
        return None
    key = hashlib.sha256(
        (follower.id + json.dumps(natural, sort_keys=True, default=str)).encode()
    ).hexdigest()
    insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
    result = await session.execute(
        insert(CopySignal)
        .values(
            id=key,
            follower_id=follower.id,
            wallet=wallet,
            asset=trade["asset"],
            condition_id=trade["condition_id"],
            side=trade["side"],
            leader_price=trade["price"],
            leader_size=trade["size"],
            event_at=event,
            state="DETECTED",
            decision={
                "source": "polymarket_public_trade",
                "raw": natural,
                "leader_event_id": trade.get("event_id"),
                "outcome": trade.get("outcome"),
                "title": trade.get("title"),
                "detection_latency_seconds": (utcnow() - event).total_seconds(),
            },
            detected_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["id"])
    )
    if result.rowcount:
        session.add(
            CopyAudit(
                follower_id=follower.id,
                signal_id=key,
                action="DETECTED",
                detail={"identity": "public trade fingerprint"},
            )
        )
    return key


async def execute_signal(
    session,
    signal_id: str,
    *,
    book: dict,
    fee: FeeSchedule | None,
    now=None,
    data_unavailable=False,
) -> dict:
    now = utc(now or utcnow())
    await lock(session)
    signal = await session.get(CopySignal, signal_id)
    if signal is None:
        await session.rollback()
        return {"state": "MISSING"}
    if signal.state in TERMINAL:
        state = signal.state
        await session.rollback()
        return {"state": state, "duplicate": True}
    follower = await session.get(Follower, signal.follower_id)
    policy = CopyPolicy(**follower.policy)
    allocation = (
        await session.execute(
            select(TraderAllocation).where(
                TraderAllocation.follower_id == follower.id,
                TraderAllocation.wallet == signal.wallet,
            )
        )
    ).scalar_one_or_none()
    if allocation:
        combined = {**policy.model_dump(), **allocation.policy, "leaders": policy.leaders}
        for field in (
            "max_trade_usd",
            "max_trader_fraction",
            "max_correlated_fraction",
            "max_trader_drawdown_fraction",
            "max_market_fraction",
            "max_category_fraction",
            "max_total_fraction",
            "max_open_risk_fraction",
            "max_daily_loss_fraction",
            "max_drawdown_fraction",
            "max_signal_age_seconds",
            "max_quote_age_seconds",
            "max_price_deviation",
            "max_spread",
            "max_slippage_fraction",
            "depth_participation",
        ):
            combined[field] = min(getattr(policy, field), combined[field])
        combined["paused"] = policy.paused or allocation.status == "PAUSED"
        combined["disabled_markets"] = sorted(
            set(policy.disabled_markets + combined["disabled_markets"])
        )
        combined["overlap_threshold"] = min(policy.overlap_threshold, combined["overlap_threshold"])
        policy = CopyPolicy(**combined)
    global_state = await session.get(DataState, "copy_control")

    async def finish(state, reason, **detail):
        transition(session, signal, state, reason=reason, evaluated_at=now.isoformat(), **detail)
        await session.commit()
        return {"state": state, "reason": reason, **detail}

    age = (now - utc(signal.event_at)).total_seconds()
    if age < 0 or age > policy.max_signal_age_seconds:
        return await finish("EXPIRED", "future or stale leader signal")
    if (
        not settings.copy_enabled
        or policy.paused
        or global_state
        and global_state.value.get("paused", False)
        or signal.wallet not in policy.leaders
        or signal.condition_id in policy.disabled_markets
    ):
        return await finish("CANCELLED", "copying paused or leader/market disabled")
    if allocation and allocation.status == "STOPPED" and signal.side == "BUY":
        return await finish("CANCELLED", "stopped copying new entries")
    if not policy.auto_execute and not signal.decision.get("manual_approved"):
        state = signal.state
        await session.rollback()
        return {
            "state": state,
            "reason": "awaiting manual approval; expires at signal age limit",
        }
    if (now - utc(signal.detected_at)).total_seconds() < policy.processing_delay_seconds:
        state = signal.state
        await session.rollback()
        return {"state": state, "reason": "waiting for processing delay"}
    if data_unavailable:
        session.add(
            CopyAudit(
                follower_id=signal.follower_id,
                signal_id=signal.id,
                action="READ_RETRY",
                detail={"reason": "execution data unavailable"},
            )
        )
        state = signal.state
        await session.commit()
        return {"state": state, "reason": "retry safe read on next poll"}
    if signal.state == "DETECTED":
        transition(
            session,
            signal,
            "VALIDATED",
            policy=policy.model_dump(),
            total_latency_seconds=age,
            execution_mode="paper",
        )
    signal.decision = {
        **signal.decision,
        "book": book,
        "quote_at": str(book.get("timestamp")),
        "quote_received_at": book.get("received_at"),
        "leader_price": signal.leader_price,
        "decision_version": "copy-policy-v2",
        "model_version": "realized-nig-v1-unvalidated",
    }
    if signal.side == "BUY" and not policy.copy_new_positions:
        return await finish("SKIPPED", "new positions disabled")
    if signal.side == "SELL" and not policy.copy_exits:
        return await finish("SKIPPED", "copy exits disabled")
    try:
        quote_age = (now - evidence_time(book)).total_seconds()
        bid = max(float(x["price"]) for x in book["bids"])
        ask = min(float(x["price"]) for x in book["asks"])
    except (ValueError, TypeError, KeyError):
        return await finish("SKIPPED", "missing book sides")
    signal.decision = {
        **signal.decision,
        "current_price": ask if signal.side == "BUY" else bid,
        "spread": ask - bid,
        "quote_age_seconds": quote_age,
    }
    if quote_age < 0 or quote_age > policy.max_quote_age_seconds:
        return await finish("SKIPPED", "future or stale quote")
    market = await session.get(Market, signal.condition_id)
    if market is None or not market.active or market.closed:
        return await finish("SKIPPED", "market unavailable or closed")
    if book.get("asset_id") != signal.asset or book.get("market") != signal.condition_id:
        return await finish("SKIPPED", "book does not match signal")
    if book.get("accepting_orders") is False:
        return await finish("SKIPPED", "market not accepting orders")
    if fee is None:
        return await finish("SKIPPED", "fee schedule unavailable")

    lots = list(
        (
            await session.execute(
                select(CopyPosition).where(
                    CopyPosition.follower_id == follower.id, CopyPosition.shares > 0
                )
            )
        ).scalars()
    )
    owned = next((p for p in lots if p.wallet == signal.wallet and p.asset == signal.asset), None)
    # A subsequent observed opposite-side trade invalidates a still-pending entry.
    reversal = (
        await session.execute(
            select(CopySignal.id)
            .where(
                CopySignal.follower_id == follower.id,
                CopySignal.wallet == signal.wallet,
                CopySignal.asset == signal.asset,
                CopySignal.side != signal.side,
                CopySignal.event_at > signal.event_at,
                CopySignal.event_at <= now,
            )
            .limit(1)
        )
    ).scalar()
    if reversal and signal.side == "BUY":
        return await finish("SKIPPED", "leader reversed before execution")

    current_price = ask if signal.side == "BUY" else bid
    deterioration = (current_price - signal.leader_price) * (1 if signal.side == "BUY" else -1)
    if deterioration > policy.max_price_deviation:
        return await finish("SKIPPED", "price moved too far", price_deterioration=deterioration)
    if signal.side == "SELL":
        if owned is None:
            return await finish("SKIPPED", "no copied inventory for this leader")
        budget, shares_limit = 0.0, owned.shares
        # Conservative leader-exit policy: liquidate this leader's copied lot.
        # Does not infer leader portfolio percentages from an incomplete API page.
        price_limit = max(0.000001, signal.leader_price - policy.max_price_deviation)
    else:
        score = (
            await session.execute(
                select(SkillSnapshot)
                .where(SkillSnapshot.wallet == signal.wallet, SkillSnapshot.as_of <= now)
                .order_by(SkillSnapshot.as_of.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        skill = (
            score.score
            if score and (now - utc(score.as_of)).total_seconds() <= settings.score_max_age_seconds
            else None
        )
        attempts = list(
            (
                await session.execute(
                    select(CopySignal).where(
                        CopySignal.wallet == signal.wallet,
                        CopySignal.follower_id == follower.id,
                        CopySignal.state.in_(("FILLED", "PARTIALLY_FILLED", "FAILED", "SKIPPED")),
                        CopySignal.detected_at <= now,
                    )
                )
            ).scalars()
        )
        capture = copyability([s.decision for s in attempts if "fill_fraction" in s.decision])
        signal.decision = {
            **signal.decision,
            "skill_score": skill,
            "copyability": capture,
            "expected_copy_return": None,
            "expected_copy_risk": None,
        }
        if policy.min_skill > 0 and (skill is None or skill < policy.min_skill):
            return await finish("SKIPPED", "skill evidence below threshold or unavailable")
        if policy.min_copyability > 0 and (
            capture["score"] is None or capture["score"] < policy.min_copyability
        ):
            return await finish("SKIPPED", "copyability evidence below threshold or unavailable")
        if score:
            signal.decision = {
                **signal.decision,
                "model_version": score.model_version,
                "score_as_of": utc(score.as_of).isoformat(),
                "score_evidence": score.evidence,
            }
        # No fitted forward model exists. Relaxation is explicit observational paper research.
        signal.decision = {**signal.decision, "research_only": True}
        # Open capital is a separate exposure control, not a realized daily loss.
        cost_open = sum(p.cost for p in lots)
        fills = list(
            (
                await session.execute(select(CopyFill).where(CopyFill.follower_id == follower.id))
            ).scalars()
        )
        realized = sum(f.realized_pnl for f in fills)
        if cost_open >= policy.max_open_risk_fraction * follower.initial_cash:
            return await finish("SKIPPED", "open capital risk limit")
        # Canonical marked equity is required once the follower owns inventory.
        from app.services.portfolio import portfolio_view

        view = await portfolio_view(session, follower.id, now=now)
        if not view["reconciled"]:
            return await finish("SKIPPED", "portfolio reconciliation failed")
        if lots and view["equity"] is None:
            return await finish("SKIPPED", "portfolio risk unknown: stale liquidation marks")
        if view["drawdown"] is not None and view["drawdown"] >= policy.max_drawdown_fraction:
            return await finish("SKIPPED", "maximum portfolio drawdown")
        if (
            view["today_pnl"] is not None
            and view["today_pnl"] <= -policy.max_daily_loss_fraction * follower.initial_cash
        ):
            return await finish("SKIPPED", "maximum daily loss")
        if allocation:
            own_view = next((t for t in view["traders"] if t["wallet"] == signal.wallet), None)
            if own_view and own_view["total_pnl"] is not None:
                past = (
                    (
                        await session.execute(
                            select(EquityPoint).where(EquityPoint.follower_id == follower.id)
                        )
                    )
                    .scalars()
                    .all()
                )
                values = [p.detail.get("wallet_pnl", {}).get(signal.wallet) for p in past]
                peak_pnl = max([0] + [v for v in values if v is not None] + [own_view["total_pnl"]])
                dd = (peak_pnl - own_view["total_pnl"]) / (allocation.capital + peak_pnl)
                if dd >= policy.max_trader_drawdown_fraction:
                    return await finish("SKIPPED", "maximum copied trader drawdown")
        signal.decision = {
            **signal.decision,
            "portfolio_before": {
                "cash": follower.cash,
                "equity": view["equity"],
                "exposure": cost_open,
                "drawdown": view["drawdown"],
                "today_pnl": view["today_pnl"],
            },
        }
        confidence = (
            score.evidence.get("confidence_weight", 0.0) if score and skill is not None else 0.1
        )
        signal.decision = {**signal.decision, "sizing_evidence_weight": confidence}
        budget = size_budget(
            policy,
            cash=follower.cash,
            equity=min(
                follower.initial_cash,
                follower.initial_cash + realized,
                view["equity"] if view["equity"] is not None else follower.initial_cash,
            ),
            positions=[
                {k: getattr(p, k) for k in ("cost", "wallet", "condition_id", "category")}
                for p in lots
            ],
            wallet=signal.wallet,
            market=signal.condition_id,
            category=market.category or "unknown",
            confidence=confidence,
        )
        from datetime import timedelta

        from app.scoring.correlation import overlap

        recent_events = list(
            (
                await session.execute(
                    select(LeaderEvent).where(
                        LeaderEvent.wallet.in_({signal.wallet} | {p.wallet for p in lots}),
                        LeaderEvent.event_at >= now - timedelta(days=30),
                        LeaderEvent.detected_at <= now,
                    )
                )
            ).scalars()
        )
        event_rows = [
            {"wallet": e.wallet, "condition_id": e.condition_id, "asset": e.asset, "side": e.side}
            for e in recent_events
        ]
        leader_rows = [e for e in event_rows if e["wallet"] == signal.wallet]
        cluster = {signal.wallet}
        correlations = []
        for wallet in {p.wallet for p in lots} - {signal.wallet}:
            estimate = overlap(leader_rows, [e for e in event_rows if e["wallet"] == wallet])
            correlations.append({"wallet": wallet, **estimate})
            if (
                estimate["sufficient"]
                and estimate["directional_jaccard"] >= policy.overlap_threshold
            ):
                cluster.add(wallet)
        if len(cluster) > 1:
            cluster_exposure = sum(p.cost for p in lots if p.wallet in cluster)
            budget = min(
                budget,
                max(0, follower.initial_cash * policy.max_correlated_fraction - cluster_exposure),
            )
        signal.decision = {
            **signal.decision,
            "observed_overlap": correlations,
            "correlated_cluster": sorted(cluster),
            "overlap_minimum_opportunities": 10,
        }
        if allocation:
            allocated_exposure = sum(p.cost for p in lots if p.wallet == signal.wallet)
            budget = min(budget, max(0, allocation.capital - allocated_exposure))
        budget = max(
            0, min(budget, policy.max_open_risk_fraction * follower.initial_cash - cost_open)
        )
        if budget < 1:
            return await finish("SKIPPED", "balance or portfolio exposure limit")
        from app.scoring.follower import features, predict

        capacity = sum(
            float(level["price"]) * float(level["size"]) * policy.depth_participation
            for level in book["asks"]
            if float(level["price"]) <= signal.leader_price + policy.max_price_deviation
        )
        values = features(
            score=skill,
            copyability_score=capture["score"],
            leader_price=signal.leader_price,
            current_price=ask,
            spread=ask - bid,
            signal_age=age,
            capacity=capacity,
            order_size=budget,
        )
        model_state = await session.get(DataState, "follower_return_model")
        forecast = predict(model_state.value if model_state else None, values, at=now)
        signal.decision = {
            **signal.decision,
            "forecast": forecast,
            "model_features": values,
            "features_known_at": now.isoformat(),
            "expected_copy_return": forecast["mean"],
            "expected_remaining_edge_lower": forecast["lower"],
            "expected_copy_risk": forecast["risk"],
            "research_only": forecast["lower"] is None or forecast["lower"] <= 0,
        }
        if policy.require_positive_edge:
            if forecast["lower"] is None:
                return await finish("SKIPPED", "no validated estimate of remaining net edge")
            if forecast["lower"] <= 0:
                return await finish(
                    "SKIPPED", "expected remaining net edge is negative after uncertainty"
                )
        shares_limit = budget / max(0.000001, signal.leader_price)
        price_limit = min(0.999999, signal.leader_price + policy.max_price_deviation)

    try:
        spread = min(float(p["price"]) for p in book["asks"]) - max(
            float(p["price"]) for p in book["bids"]
        )
        if spread < 0 or spread > policy.max_spread:
            return await finish("SKIPPED", "spread exceeds limit")
    except (KeyError, TypeError, ValueError):
        return await finish("SKIPPED", "missing book sides")
    # Reserve participation across ALL followers sharing the identical observed
    # book. The database lock serializes consumers across worker processes.
    identity = str(book.get("hash") or book.get("timestamp"))
    book_key = hashlib.sha256((signal.asset + identity).encode()).hexdigest()
    usage = await session.get(DataState, book_key)
    consumed = dict(usage.value.get("consumed", {})) if usage else {}
    executable_book = deepcopy(book)
    for side_key in ("bids", "asks"):
        for level in executable_book[side_key]:
            level_key = side_key + ":" + str(float(level["price"]))
            level["size"] = max(
                0.0,
                float(level["size"]) * policy.depth_participation - consumed.get(level_key, 0.0),
            )
    # The follower must satisfy both a leader-price limit and an execution-slippage limit.
    price_limit = (
        min(price_limit, ask * (1 + policy.max_slippage_fraction))
        if signal.side == "BUY"
        else max(price_limit, bid * (1 - policy.max_slippage_fraction))
    )
    fill = simulate_fill(
        executable_book,
        side=signal.side,
        budget=budget,
        shares_limit=shares_limit,
        limit_price=price_limit,
        fee=fee,
        execution_at=now,
        max_age=policy.max_quote_age_seconds,
        participation=1.0,
        slippage_bps=policy.slippage_buffer_bps,
    )
    if fill.capacity_usd < policy.min_capacity_usd:
        return await finish(
            "SKIPPED",
            "insufficient copy capacity",
            book=book,
            capacity=fill.capacity_usd,
            fill_fraction=0.0,
        )
    transition(session, signal, "ELIGIBLE", requested_usd=budget, book=book, fee=asdict(fee))
    transition(session, signal, "EXECUTION_ATTEMPT", fill=asdict(fill))
    if not fill.shares:
        return await finish("FAILED", fill.reason, fill_fraction=0.0)
    side_key = "asks" if signal.side == "BUY" else "bids"
    for level in fill.levels:
        level_key = side_key + ":" + str(level["raw_price"])
        consumed[level_key] = consumed.get(level_key, 0.0) + level["shares"]
    await session.merge(
        DataState(
            key=book_key,
            value={"kind": "book_usage", "asset": signal.asset, "consumed": consumed},
            updated_at=now,
        )
    )
    realized = 0.0
    if signal.side == "BUY":
        cost = fill.notional + fill.fees
        follower.cash -= cost
        if owned is None:
            owned = CopyPosition(
                follower_id=follower.id,
                wallet=signal.wallet,
                asset=signal.asset,
                condition_id=signal.condition_id,
                category=market.category or "unknown",
                shares=0.0,
                cost=0.0,
            )
            session.add(owned)
        owned.shares += fill.shares
        owned.cost += cost
        fraction = cost / budget
    else:
        basis = owned.cost * fill.shares / owned.shares
        realized = fill.notional - fill.fees - basis
        owned.shares -= fill.shares
        owned.cost -= basis
        follower.cash += fill.notional - fill.fees
        fraction = fill.shares / shares_limit
    session.add(
        CopyFill(
            signal_id=signal.id,
            follower_id=follower.id,
            asset=signal.asset,
            side=signal.side,
            shares=fill.shares,
            notional=fill.notional,
            fees=fill.fees,
            price=fill.price,
            realized_pnl=realized,
            filled_at=now,
        )
    )
    return await finish(
        "FILLED" if fraction >= 0.999 else "PARTIALLY_FILLED",
        fill.reason,
        fill_fraction=min(1.0, fraction),
        slippage=fill.price - signal.leader_price,
        capacity_usd=fill.capacity_usd,
        shares=fill.shares,
        fees_usd=fill.fees,
    )


async def fetch_execution_data(signal):
    client = get_client()
    info = await client.get_fee_info(signal.condition_id)
    details = info.get("fd")
    fee = None
    if isinstance(details, dict) and "r" in details and "e" in details:
        fee = FeeSchedule(float(details["r"]), float(details["e"]))
    else:
        # V1 markets with an explicitly observed zero fee are supported.
        response = await client._get(f"{settings.clob_url}/fee-rate", {"token_id": signal.asset})
        if response.get("base_fee") == 0:
            fee = FeeSchedule(0.0, source="observed_zero_fee")
    # Refresh last: fee/metadata lookups must not age the executable quote.
    book = await client.get_book(signal.asset)
    book["accepting_orders"] = info.get("ao") is True
    book["received_at"] = utcnow().isoformat()
    from app.db.session import SessionLocal

    async with SessionLocal() as quote_session:
        quote_session.add(
            ObservedQuote(
                asset=signal.asset,
                condition_id=signal.condition_id,
                quote_at=book_time(book),
                observed_at=utcnow(),
                book=book,
                bid=max((float(x["price"]) for x in book.get("bids", [])), default=None),
                ask=min((float(x["price"]) for x in book.get("asks", [])), default=None),
                fee=asdict(fee) if fee else None,
            )
        )
        await quote_session.commit()
    from app.services.health import feed_update

    await feed_update(
        "quotes",
        status="CONNECTED",
        source="polymarket_clob_rest",
        quote_at=str(book.get("timestamp")),
        verified_at=book.get("verified_at"),
    )
    return book, fee
