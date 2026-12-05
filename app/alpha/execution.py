"""Atomic conservative PAPER complete-set provider using the canonical ledger.

Atomicity is a database property here, not a claim that live exchange legs are atomic.
Directional/maker submissions remain gated until validated models and exits exist.
"""

from dataclasses import asdict
from types import SimpleNamespace

from sqlalchemy import select

from app.alpha.edge import complete_set
from app.alpha.feed import digest
from app.alpha.orders import order_transition
from app.clients.polymarket import get_client
from app.config import settings
from app.copying.risk import CopyPolicy, size_budget
from app.copying.service import fetch_execution_data, lock
from app.db.alpha import AlphaDecision, AlphaOrder, MarketDefinition
from app.db.base import utcnow
from app.db.evidence import CopyAudit, CopyFill, CopyPosition, CopySignal, DataState, Follower
from app.db.models import Market
from app.db.session import SessionLocal
from app.scoring.skill import utc
from app.services.portfolio import portfolio_view


class PaperExecutionProvider:
    async def execute(self, decision_id, follower_id):
        async with SessionLocal() as session:
            d = await session.get(AlphaDecision, decision_id)
            previous = (
                await session.execute(
                    select(AlphaOrder).where(AlphaOrder.decision_id == decision_id)
                )
            ).scalar_one_or_none()
            if previous:
                return {"state": previous.state, "duplicate": True, "order_id": previous.id}
            if not d or d.strategy != "ARBITRAGE" or d.action != "WAIT":
                return {"state": "REJECTED", "reason": "no eligible arbitrage decision"}
            if d.detail.get("edge", {}).get("expected_profit", 0) <= 0:
                return {"state": "REJECTED", "reason": "nonpositive candidate edge"}
            market = await session.get(Market, d.market)
            if not market or len(market.clob_token_ids) != 2:
                return {"state": "REJECTED", "reason": "unsupported complete set"}
        # Safe data reads outside financial transaction. No order submission here.
        client = get_client()
        try:
            contract = await client.get_resolution(d.market)
            info = await client.get_fee_info(d.market)
            definition = MarketDefinition(
                market=d.market, observed_at=utcnow(), proof={"contract": contract, "fee": info}
            )
            samples = []
            for asset, outcome in zip(market.clob_token_ids, market.outcomes, strict=True):
                book, fee = await fetch_execution_data(
                    SimpleNamespace(asset=asset, condition_id=d.market)
                )
                from app.copying.simulator import book_time

                samples.append(
                    SimpleNamespace(
                        asset=asset,
                        market=d.market,
                        outcome=outcome,
                        book=book,
                        source_at=book_time(book),
                        received_at=utcnow(),
                        ask=min(float(x["price"]) for x in book["asks"]),
                        bid=max(float(x["price"]) for x in book["bids"]),
                    )
                )
        except Exception as exc:
            return {
                "state": "REJECTED",
                "reason": f"fresh execution data unavailable: {type(exc).__name__}",
            }
        async with SessionLocal() as session:
            await lock(session)
            previous = (
                await session.execute(
                    select(AlphaOrder).where(AlphaOrder.decision_id == decision_id)
                )
            ).scalar_one_or_none()
            if previous:
                result = {"state": previous.state, "duplicate": True}
                await session.rollback()
                return result
            now = utcnow()
            order = AlphaOrder(
                id=digest(["paper", decision_id]),
                decision_id=decision_id,
                follower_id=follower_id,
                state="CREATED",
                mode="paper",
                detail={"transitions": []},
            )
            session.add(order)

            async def reject(reason):
                order_transition(order, "REJECTED", now, reason=reason)
                session.add(
                    CopyAudit(
                        follower_id=follower_id,
                        action="ALPHA_REJECTED",
                        detail={"decision_id": decision_id, "reason": reason},
                    )
                )
                await session.commit()
                return {"state": "REJECTED", "reason": reason, "order_id": order.id}

            f = await session.get(Follower, follower_id)
            if f is None:
                await session.rollback()
                return {"state": "REJECTED", "reason": "account missing"}
            policy = CopyPolicy(**f.policy)
            control = await session.get(DataState, "copy_control")
            if (
                not settings.alpha_paper_execute
                or policy.paused
                or not control
                or control.value.get("paused", True)
            ):
                return await reject("global pause or alpha paper execution disabled")
            if not 0 <= (now - utc(d.at)).total_seconds() <= policy.max_signal_age_seconds:
                return await reject("stale opportunity")
            if d.market in policy.disabled_markets:
                return await reject("disabled market")
            view = await portfolio_view(session, f.id, now=now)
            if not view["reconciled"] or view["equity"] is None:
                return await reject("unknown or inconsistent portfolio risk")
            if view["drawdown"] is not None and view["drawdown"] >= policy.max_drawdown_fraction:
                return await reject("portfolio drawdown limit")
            if (
                view["today_pnl"] is not None
                and view["today_pnl"] <= -f.initial_cash * policy.max_daily_loss_fraction
            ):
                return await reject("daily loss limit")
            lots = list(
                (
                    await session.execute(
                        select(CopyPosition).where(
                            CopyPosition.follower_id == f.id, CopyPosition.shares > 0
                        )
                    )
                ).scalars()
            )
            # One common cap across strategies. Same condition shares a risk group.
            wallet = "alpha:arbitrage"
            budget = size_budget(
                policy,
                cash=f.cash,
                equity=min(f.initial_cash, view["equity"]),
                positions=[
                    {k: getattr(p, k) for k in ("cost", "wallet", "condition_id", "category")}
                    for p in lots
                ],
                wallet=wallet,
                market=d.market,
                category=market.category or "unknown",
                confidence=1,
            )
            # Preserve existing conservative capital-at-risk protection; never silently loosen it.
            budget = min(
                budget,
                max(0, f.initial_cash * policy.max_open_risk_fraction - sum(p.cost for p in lots)),
            )
            open_orders = list(
                (
                    await session.execute(
                        select(AlphaOrder).where(
                            AlphaOrder.follower_id == f.id,
                            AlphaOrder.state.in_(
                                (
                                    "SUBMITTED",
                                    "ACKNOWLEDGED",
                                    "PARTIAL_FILL",
                                    "UNKNOWN",
                                    "CANCEL_PENDING",
                                )
                            ),
                        )
                    )
                ).scalars()
            )
            if len(open_orders) >= settings.alpha_max_open_orders or any(
                o.state == "UNKNOWN" for o in open_orders
            ):
                return await reject("open-order cap or unresolved UNKNOWN order")
            if budget < 1:
                return await reject("no remaining common portfolio risk budget")
            # Prevent repeated simulated consumption of the same source book evidence.
            keys = [
                "alpha-used:" + digest([s.asset, s.book.get("timestamp"), s.book.get("hash")])[:48]
                for s in samples
            ]
            if any([await session.get(DataState, k) for k in keys]):
                return await reject("book evidence already consumed; wait for a new book")
            edge = complete_set(
                samples,
                definition,
                now=now,
                budget=budget,
                participation=policy.depth_participation,
                buffer=settings.alpha_risk_buffer_per_share,
            )
            if edge.get("expected_profit", 0) <= settings.alpha_min_profit_usd:
                return await reject("insufficient refreshed net dollar profit")
            if any(s.ask - s.bid > policy.max_spread for s in samples):
                return await reject("spread exceeds risk limit")
            for s, leg in zip(samples, edge["legs"], strict=True):
                if leg["fill"]["price"] > s.ask * (1 + policy.max_slippage_fraction):
                    return await reject("slippage exceeds risk limit")
            order_transition(order, "VALIDATED", now, budget=budget, edge=edge)
            order_transition(order, "SUBMITTED", now, provider="paper_atomic_observed_complete_set")
            order_transition(order, "ACKNOWLEDGED", now)
            for s, leg in zip(samples, edge["legs"], strict=True):
                fill = leg["fill"]
                cost = fill["notional"] + fill["fees"]
                signal_id = digest([order.id, s.asset])
                signal = CopySignal(
                    id=signal_id,
                    follower_id=f.id,
                    wallet=wallet,
                    asset=s.asset,
                    condition_id=d.market,
                    side="BUY",
                    leader_price=s.ask,
                    leader_size=fill["shares"],
                    event_at=d.at,
                    detected_at=now,
                    state="FILLED",
                    decision={
                        "alpha_decision_id": d.id,
                        "strategy": "ARBITRAGE",
                        "outcome": s.outcome,
                        "book": s.book,
                        "fee": asdict(fee),
                        "reference_price_kind": "fresh ask; no leader",
                        "fill": fill,
                        "reason": "paper complete set",
                    },
                )
                session.add(signal)
                await session.flush()
                session.add(
                    CopyFill(
                        signal_id=signal_id,
                        follower_id=f.id,
                        asset=s.asset,
                        side="BUY",
                        shares=fill["shares"],
                        notional=fill["notional"],
                        fees=fill["fees"],
                        price=fill["price"],
                        realized_pnl=0,
                        filled_at=now,
                    )
                )
                lot = next((p for p in lots if p.wallet == wallet and p.asset == s.asset), None)
                if not lot:
                    lot = CopyPosition(
                        follower_id=f.id,
                        wallet=wallet,
                        asset=s.asset,
                        condition_id=d.market,
                        category=market.category or "unknown",
                        shares=0,
                        cost=0,
                    )
                    session.add(lot)
                    lots.append(lot)
                lot.shares += fill["shares"]
                lot.cost += cost
                f.cash -= cost
                session.add(
                    CopyAudit(
                        follower_id=f.id,
                        signal_id=signal_id,
                        action="ALPHA_FILLED",
                        detail={"decision_id": d.id, "paper": True, "fill": fill},
                    )
                )
            for k in keys:
                session.add(DataState(key=k, value={"order_id": order.id}, updated_at=now))
            order_transition(
                order,
                "FILLED",
                now,
                capital=edge["capital_required"],
                expected_profit=edge["expected_profit"],
                live_atomicity=False,
            )
            await session.commit()
            return {"state": "FILLED", "order_id": order.id, "edge": edge}

    async def reconcile(self, order_id):
        async with SessionLocal() as session:
            order = await session.get(AlphaOrder, order_id)
            if not order:
                return {"state": "MISSING"}
            view = await portfolio_view(session, order.follower_id)
            return {"state": order.state, "reconciled": view["reconciled"], "retry_allowed": False}


class ResearchReplayProvider:
    def __init__(self, books):
        self.books = books

    def book_at(self, asset, at, max_age=2):
        eligible = [
            b
            for b in self.books
            if b["asset"] == asset
            and utc(b["persisted_at"]) <= at
            and 0 <= (at - utc(b["source_at"])).total_seconds() <= max_age
        ]
        return max(eligible, key=lambda b: utc(b["received_at"]), default=None)
