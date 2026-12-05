"""Explicit sports paper experiments using fresh evidence and the canonical ledger.

These are user-directed taker experiments, never promoted model recommendations.
A preview is single-use, expires, and sets a hard adverse-price collar. Submission
re-fetches the official book, then locks, rechecks risk and atomically books a fill.
"""

import math
import uuid
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.alpha.feed import digest
from app.alpha.orders import order_transition
from app.clients.polymarket import get_client
from app.config import settings
from app.copying.risk import CopyPolicy, size_budget
from app.copying.service import fetch_execution_data, lock
from app.copying.simulator import evidence_time, simulate_fill
from app.db.alpha import AlphaDecision, AlphaOrder
from app.db.base import utcnow
from app.db.evidence import CopyAudit, CopyFill, CopyPosition, CopySignal, DataState, Follower
from app.db.models import Market
from app.db.session import SessionLocal
from app.scoring.skill import utc
from app.services.portfolio import portfolio_view

WALLET = "alpha:paper-lab"
TTL = 60


async def official_quote(asset, market_id):
    contract = await get_client().get_resolution(market_id)
    if (
        contract.get("condition_id") != market_id
        or contract.get("active") is not True
        or contract.get("closed") is not False
        or contract.get("accepting_orders") is not True
        or asset not in {str(t.get("token_id")) for t in contract.get("tokens", [])}
    ):
        raise ValueError("Official market is closed, unavailable or does not match this outcome")
    book, fee = await fetch_execution_data(SimpleNamespace(asset=asset, condition_id=market_id))
    if fee is None or book.get("accepting_orders") is not True:
        raise ValueError("Current fee or order-acceptance data unavailable")
    if book.get("asset_id") != asset or book.get("market") != market_id:
        raise ValueError("Official book does not match the selected outcome")
    minimum = float(contract["minimum_order_size"])
    if not math.isfinite(minimum) or minimum <= 0:
        raise ValueError("Official minimum order size unavailable")
    book = {**book, "min_order_size": minimum}
    return book, fee


def simulate(book, fee, policy, side, budget, shares, limit, now):
    bid = max(float(x["price"]) for x in book["bids"])
    ask = min(float(x["price"]) for x in book["asks"])
    if ask - bid > policy.max_spread:
        raise ValueError("Spread exceeds the account limit")
    fill = simulate_fill(
        book,
        side=side,
        budget=budget,
        shares_limit=shares,
        limit_price=limit,
        fee=fee,
        execution_at=now,
        max_age=policy.max_quote_age_seconds,
        participation=policy.depth_participation,
        slippage_bps=policy.slippage_buffer_bps,
    )
    if not fill.shares:
        raise ValueError(fill.reason)
    return fill


async def preview(follower_id, *, asset=None, budget=10, position_id=None):
    async with SessionLocal() as session:
        f = await session.get(Follower, follower_id)
        if f is None:
            raise ValueError("Initialize paper capital in Settings")
        policy = CopyPolicy(**f.policy)
        position = await session.get(CopyPosition, position_id) if position_id else None
        if position_id and (
            position is None
            or position.follower_id != f.id
            or position.wallet != WALLET
            or position.shares <= 0
        ):
            raise ValueError("Open paper-experiment position not found")
        if position:
            asset, market_id, side = position.asset, position.condition_id, "SELL"
        else:
            if not asset or not math.isfinite(budget) or budget <= 0:
                raise ValueError("Select an outcome and a positive paper budget")
            markets = list(
                (
                    await session.execute(
                        select(Market).where(
                            Market.category == "Sports",
                            Market.active.is_(True),
                            Market.closed.is_(False),
                        )
                    )
                ).scalars()
            )
            market_id = next((m.condition_id for m in markets if asset in m.clob_token_ids), None)
            side = "BUY"
        market = await session.get(Market, market_id) if market_id else None
        if market is None or market.category != "Sports":
            raise ValueError("Paper experiments currently support verified sports markets")
        outcome = market.outcomes[market.clob_token_ids.index(asset)]
        shares = position.shares if position else 1e9
        budget = min(budget, policy.max_trade_usd) if not position else 0
    book, fee = await official_quote(asset, market_id)
    now = utcnow()
    touch = (
        min(float(x["price"]) for x in book["asks"])
        if side == "BUY"
        else max(float(x["price"]) for x in book["bids"])
    )
    limit = (
        min(0.999999, touch * (1 + policy.max_slippage_fraction))
        if side == "BUY"
        else max(0.000001, touch * (1 - policy.max_slippage_fraction))
    )
    fill = simulate(book, fee, policy, side, budget, shares, limit, now)
    ticket_id = uuid.uuid4().hex
    data = dict(
        id=ticket_id,
        follower_id=follower_id,
        asset=asset,
        market=market_id,
        title=market.question,
        outcome=outcome,
        side=side,
        budget=budget,
        shares=fill.shares,
        position_id=position_id,
        limit_price=limit,
        at=now.isoformat(),
        expires_at=(now + timedelta(seconds=TTL)).isoformat(),
        quote_verified_at=evidence_time(book).isoformat(),
        book=book,
        fee=asdict(fee),
        fill=asdict(fill),
        reference_price=touch,
        strategy="MANUAL_PAPER_EXPERIMENT",
        recommendation=False,
        note=(
            "Exploratory paper trade; the research model has not demonstrated an edge. "
            "Exit manually from Portfolio. A fresh submission may partially fill or reject."
        ),
    )
    async with SessionLocal() as session:
        session.add(DataState(key="paper-ticket:" + ticket_id, value=data, updated_at=now))
        await session.commit()
    return {k: v for k, v in data.items() if k not in ("book", "follower_id")}


async def execute(ticket_id, follower_id):
    key = "paper-ticket:" + ticket_id
    decision_id = digest(["paper-lab", follower_id, ticket_id])
    async with SessionLocal() as session:
        previous = (
            await session.execute(select(AlphaOrder).where(AlphaOrder.decision_id == decision_id))
        ).scalar_one_or_none()
        if previous:
            return {"state": previous.state, "duplicate": True, "order_id": previous.id}
        ticket = await session.get(DataState, key)
        if not ticket or ticket.value.get("follower_id") != follower_id:
            raise ValueError("Preview not found for this account")
        t = ticket.value
        if not 0 <= (utcnow() - utc(t["at"])).total_seconds() <= TTL:
            raise ValueError("Preview expired. Request a fresh quote")
    # The ticket cannot turn its stored quote into a fill: refresh independently.
    book, fee = await official_quote(t["asset"], t["market"])
    async with SessionLocal() as session:
        await lock(session)
        previous = (
            await session.execute(select(AlphaOrder).where(AlphaOrder.decision_id == decision_id))
        ).scalar_one_or_none()
        if previous:
            result = {"state": previous.state, "duplicate": True, "order_id": previous.id}
            await session.rollback()
            return result
        now = utcnow()
        f = await session.get(Follower, follower_id)
        if f is None:
            raise ValueError("Paper account unavailable")
        policy = CopyPolicy(**f.policy)
        decision = AlphaDecision(
            id=decision_id,
            at=now,
            market=t["market"],
            asset=t["asset"],
            strategy="MANUAL_PAPER_EXPERIMENT",
            action="TAKE",
            status="PAPER EXPERIMENT",
            net_edge=None,
            detail={
                "title": t["title"],
                "outcome": t["outcome"],
                "reason": "User-directed paper experiment; no validated edge claim",
                "preview_id": ticket_id,
                "recommendation": False,
                "side": t["side"],
                "exit_plan": "Manual close from Portfolio; no model holding-period claim",
            },
        )
        session.add(decision)
        await session.flush()
        order = AlphaOrder(
            id=digest(["paper-order", decision_id]),
            decision_id=decision_id,
            follower_id=f.id,
            state="CREATED",
            mode="paper",
            detail={"transitions": []},
        )
        session.add(order)

        async def reject(reason):
            order_transition(order, "REJECTED", now, reason=reason)
            decision.action, decision.status = "SKIP", "REJECTED"
            decision.detail = {**decision.detail, "reason": reason}
            session.add(
                CopyAudit(
                    follower_id=f.id,
                    action="PAPER_EXPERIMENT_REJECTED",
                    detail={"decision_id": decision_id, "reason": reason},
                )
            )
            await session.commit()
            return {"state": "REJECTED", "reason": reason, "order_id": order.id}

        control = await session.get(DataState, "copy_control")
        if (
            not settings.alpha_paper_execute
            or policy.paused
            or not control
            or control.value.get("paused", True)
        ):
            return await reject("Paper execution is paused. Resume in Settings, then preview again")
        if not 0 <= (now - utc(t["at"])).total_seconds() <= TTL:
            return await reject("Preview expired during quote refresh")
        if t["market"] in policy.disabled_markets:
            return await reject("Market disabled by account policy")
        if (
            await session.execute(
                select(AlphaOrder.id).where(
                    AlphaOrder.follower_id == f.id,
                    AlphaOrder.state.in_(
                        ("UNKNOWN", "SUBMITTED", "ACKNOWLEDGED", "CANCEL_PENDING", "PARTIAL_FILL")
                    ),
                )
            )
        ).first():
            return await reject("Resolve pending or uncertain orders before starting an experiment")
        lots = list(
            (
                await session.execute(
                    select(CopyPosition).where(
                        CopyPosition.follower_id == f.id, CopyPosition.shares > 0
                    )
                )
            ).scalars()
        )
        owned = (
            next((p for p in lots if p.id == t["position_id"]), None)
            if t["side"] == "SELL"
            else next((p for p in lots if p.wallet == WALLET and p.asset == t["asset"]), None)
        )
        budget = t["budget"]
        shares = t["shares"]
        view = await portfolio_view(session, f.id, now=now)
        if not view["reconciled"]:
            return await reject("Portfolio reconciliation failed")
        if t["side"] == "BUY":
            if view["equity"] is None:
                return await reject("Portfolio valuation is stale; wait for current marks")
            if view["drawdown"] is not None and view["drawdown"] >= policy.max_drawdown_fraction:
                return await reject("Portfolio drawdown limit")
            if (
                view["today_pnl"] is not None
                and view["today_pnl"] <= -f.initial_cash * policy.max_daily_loss_fraction
            ):
                return await reject("Daily loss limit")
            budget = min(
                budget,
                size_budget(
                    policy,
                    cash=f.cash,
                    equity=min(f.initial_cash, view["equity"]),
                    positions=[
                        {k: getattr(p, k) for k in ("cost", "wallet", "condition_id", "category")}
                        for p in lots
                    ],
                    wallet=WALLET,
                    market=t["market"],
                    category="Sports",
                    confidence=1,
                ),
                max(
                    0,
                    min(f.initial_cash, view["equity"]) * policy.max_correlated_fraction
                    - sum(p.cost for p in lots),
                ),
            )
            if budget < 1:
                return await reject("No remaining account or correlated-exposure budget")
        elif owned is None or owned.wallet != WALLET or owned.asset != t["asset"]:
            return await reject("This paper position is already closed or unavailable")
        else:
            shares = min(shares, owned.shares)
        # Repeated refreshes of the same unchanged book do not replenish its depth.
        usage_key = (
            "lab-used:"
            + digest([t["asset"], t["side"], book.get("timestamp"), book.get("hash")])[:48]
        )
        if await session.get(DataState, usage_key):
            return await reject(
                "This book's paper depth was already consumed; wait for a book change"
            )
        try:
            touch = (
                min(float(x["price"]) for x in book["asks"])
                if t["side"] == "BUY"
                else max(float(x["price"]) for x in book["bids"])
            )
            current_limit = (
                min(0.999999, touch * (1 + policy.max_slippage_fraction))
                if t["side"] == "BUY"
                else max(0.000001, touch * (1 - policy.max_slippage_fraction))
            )
            limit = (
                min(t["limit_price"], current_limit)
                if t["side"] == "BUY"
                else max(t["limit_price"], current_limit)
            )
            fill = simulate(book, fee, policy, t["side"], budget, shares, limit, now)
        except (ValueError, KeyError, TypeError) as exc:
            return await reject(str(exc))
        order_transition(order, "VALIDATED", now, budget=budget, limit_price=limit)
        order_transition(order, "SUBMITTED", now, provider="observed_depth_paper_experiment")
        order_transition(order, "ACKNOWLEDGED", now)
        signal = CopySignal(
            id=decision_id,
            follower_id=f.id,
            wallet=WALLET,
            asset=t["asset"],
            condition_id=t["market"],
            side=t["side"],
            leader_price=t["reference_price"],
            leader_size=t["shares"],
            event_at=utc(t["at"]),
            detected_at=now,
            state="FILLED",
            decision={
                **decision.detail,
                "book": book,
                "fee": asdict(fee),
                "fill": asdict(fill),
                "reference_price_kind": "preview touch; no leader",
                "research_only": True,
            },
        )
        session.add(signal)
        await session.flush()
        realized = 0
        if t["side"] == "BUY":
            if owned is None:
                owned = CopyPosition(
                    follower_id=f.id,
                    wallet=WALLET,
                    asset=t["asset"],
                    condition_id=t["market"],
                    category="Sports",
                    shares=0,
                    cost=0,
                )
                session.add(owned)
            cost = fill.notional + fill.fees
            owned.shares += fill.shares
            owned.cost += cost
            f.cash -= cost
        else:
            basis = owned.cost * fill.shares / owned.shares
            realized = fill.notional - fill.fees - basis
            owned.shares = max(0, owned.shares - fill.shares)
            owned.cost = max(0, owned.cost - basis)
            f.cash += fill.notional - fill.fees
        session.add(
            CopyFill(
                signal_id=signal.id,
                follower_id=f.id,
                asset=t["asset"],
                side=t["side"],
                shares=fill.shares,
                notional=fill.notional,
                fees=fill.fees,
                price=fill.price,
                realized_pnl=realized,
                filled_at=now,
            )
        )
        session.add(DataState(key=usage_key, value={"order_id": order.id}, updated_at=now))
        partial = fill.shares < shares - 1e-5
        if partial:
            signal.state = "PARTIALLY_FILLED"
            order_transition(order, "PARTIAL_FILL", now, fill=asdict(fill))
            order_transition(order, "CANCEL_PENDING", now, reason="Paper IOC unfilled remainder")
            order_transition(
                order,
                "CANCELLED",
                now,
                reason="Unfilled remainder cancelled; partial fill retained",
            )
        else:
            order_transition(order, "FILLED", now, fill=asdict(fill))
        session.add(
            CopyAudit(
                follower_id=f.id,
                signal_id=signal.id,
                action="PAPER_EXPERIMENT_FILLED",
                detail={
                    "order_id": order.id,
                    "paper": True,
                    "fill": asdict(fill),
                    "realized_pnl": realized,
                    "partial": partial,
                },
            )
        )
        await session.commit()
        return {
            "state": order.state,
            "order_id": order.id,
            "fill": asdict(fill),
            "realized_pnl": realized,
            "partial": partial,
            "paper": True,
        }
