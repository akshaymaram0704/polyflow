"""Canonical follower valuations. No browser balances and no cost-as-market-price fallback."""

import math
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select

from app.copying.risk import CopyPolicy
from app.copying.simulator import FeeSchedule, evidence_time
from app.db.base import utcnow
from app.db.evidence import CopyFill, CopyPosition, CopySignal, Follower
from app.db.models import Market
from app.db.product import EquityPoint, ObservedQuote, TraderAllocation
from app.scoring.skill import utc


def liquidation_value(position, quote, now, max_age=30):
    if quote is None:
        return None, "STALE OR MISSING QUOTE"
    try:
        age = (now - evidence_time(quote.book)).total_seconds()
    except (ValueError, KeyError, TypeError):
        return None, "INVALID QUOTE PROVENANCE"
    if not 0 <= age <= max_age:
        return None, "STALE OR MISSING QUOTE"
    if not quote.fee:
        return None, "FEE DATA UNAVAILABLE"
    fee = FeeSchedule(**quote.fee)
    remaining, value = position.shares, 0.0
    for level in sorted(quote.book.get("bids", []), key=lambda x: float(x["price"]), reverse=True):
        p, size = float(level["price"]), float(level["size"])
        if not (math.isfinite(p) and math.isfinite(size) and 0 < p < 1 and size >= 0):
            return None, "INVALID BOOK"
        amount = min(remaining, size)
        value += amount * (p - fee.per_share(p))
        remaining -= amount
        if remaining < 1e-6:
            return value, "OBSERVED BID DEPTH"
    return None, "INSUFFICIENT LIQUIDATION DEPTH"


async def portfolio_view(session, follower_id, *, now=None):
    now = utc(now or utcnow())
    follower = await session.get(Follower, follower_id)
    if follower is None:
        return None
    lots = list(
        (
            await session.execute(
                select(CopyPosition).where(
                    CopyPosition.follower_id == follower_id, CopyPosition.shares > 1e-8
                )
            )
        ).scalars()
    )
    fills = list(
        (
            await session.execute(select(CopyFill).where(CopyFill.follower_id == follower_id))
        ).scalars()
    )
    signals = list(
        (
            await session.execute(
                select(CopySignal)
                .where(CopySignal.follower_id == follower_id)
                .order_by(CopySignal.detected_at.desc())
            )
        ).scalars()
    )
    by_signal = {s.id: s for s in signals}
    allocations = list(
        (
            await session.execute(
                select(TraderAllocation).where(TraderAllocation.follower_id == follower_id)
            )
        ).scalars()
    )
    points = list(
        (
            await session.execute(
                select(EquityPoint)
                .where(EquityPoint.follower_id == follower_id, EquityPoint.at <= now)
                .order_by(EquityPoint.at)
            )
        ).scalars()
    )
    wallet_metrics = defaultdict(
        lambda: {
            "realized_pnl": 0,
            "unrealized_pnl": 0,
            "exposure": 0,
            "positions": 0,
            "fees": 0,
            "copied": 0,
            "skipped": 0,
            "slippage": [],
        }
    )
    for f in fills:
        signal = by_signal.get(f.signal_id)
        if signal:
            w = wallet_metrics[signal.wallet]
            w["realized_pnl"] += f.realized_pnl
            w["fees"] += f.fees
            if signal.decision.get("reason") != "official resolution":
                w["copied"] += 1
                w["slippage"].append(
                    (f.price - signal.leader_price) * (1 if f.side == "BUY" else -1)
                )
    for signal in signals:
        if signal.state in ("SKIPPED", "EXPIRED", "CANCELLED", "FAILED"):
            wallet_metrics[signal.wallet]["skipped"] += 1
    positions, marked_total, complete = [], 0.0, True
    for p in lots:
        quote = (
            await session.execute(
                select(ObservedQuote)
                .where(ObservedQuote.asset == p.asset, ObservedQuote.observed_at <= now)
                .order_by(ObservedQuote.observed_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        value, state = liquidation_value(p, quote, now)
        complete &= value is not None
        marked_total += value or 0
        market = await session.get(Market, p.condition_id)
        outcome = None
        if market and p.asset in market.clob_token_ids:
            index = market.clob_token_ids.index(p.asset)
            outcome = market.outcomes[index] if index < len(market.outcomes) else None
        if not outcome:
            outcome = next((s.decision.get("outcome") for s in signals if s.asset == p.asset), None)
        unrealized = value - p.cost if value is not None else None
        positions.append(
            {
                "wallet": p.wallet,
                "id": p.id,
                "asset": p.asset,
                "condition_id": p.condition_id,
                "title": market.question if market else p.condition_id,
                "outcome": outcome,
                "category": p.category,
                "shares": p.shares,
                "cost": p.cost,
                "average_price_with_fees": p.cost / p.shares,
                "value": value,
                "unrealized_pnl": unrealized,
                "mark_status": state,
                "quote_at": utc(quote.quote_at).isoformat() if quote else None,
                "verified_at": quote.book.get("verified_at") if quote else None,
            }
        )
        w = wallet_metrics[p.wallet]
        w["exposure"] += p.cost
        w["positions"] += 1
        if unrealized is None:
            w["unrealized_pnl"] = None
        elif w["unrealized_pnl"] is not None:
            w["unrealized_pnl"] += unrealized
    realized = sum(f.realized_pnl for f in fills)
    cost = sum(p.cost for p in lots)
    ledger_error = follower.cash + cost - follower.initial_cash - realized
    reconciled = abs(ledger_error) < 0.00001 and follower.cash >= -0.000001
    equity = follower.cash + marked_total if complete and reconciled else None
    valid_points = [p for p in points if p.equity is not None]
    peak = max(
        [follower.initial_cash]
        + [p.equity for p in valid_points]
        + ([equity] if equity is not None else [])
    )
    running_peak, max_dd = follower.initial_cash, 0.0
    for val in [p.equity for p in valid_points] + ([equity] if equity is not None else []):
        running_peak = max(running_peak, val)
        max_dd = max(max_dd, 1 - val / running_peak)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_baseline = next((p.equity for p in reversed(valid_points) if utc(p.at) <= midnight), None)
    if utc(follower.created_at) >= midnight:
        day_baseline = follower.initial_cash
    before30 = next(
        (p.equity for p in reversed(valid_points) if utc(p.at) <= now - timedelta(days=30)), None
    )
    traders = []
    for allocation in allocations:
        w = wallet_metrics[allocation.wallet]
        pnl = w["realized_pnl"] + w["unrealized_pnl"] if w["unrealized_pnl"] is not None else None
        old = next(
            (
                p.detail.get("wallet_pnl", {}).get(allocation.wallet)
                for p in reversed(valid_points)
                if utc(p.at) <= midnight
            ),
            None,
        )
        if utc(allocation.started_at) >= midnight:
            old = 0
        traders.append(
            {
                "id": allocation.id,
                "wallet": allocation.wallet,
                "capital": allocation.capital,
                "status": allocation.status,
                "policy": allocation.policy,
                "started_at": utc(allocation.started_at).isoformat(),
                **w,
                "total_pnl": pnl,
                "today_pnl": pnl - old if pnl is not None and old is not None else None,
                "follower_return": pnl / allocation.capital
                if pnl is not None and allocation.capital
                else None,
                "average_slippage": sum(w["slippage"]) / len(w["slippage"])
                if w["slippage"]
                else None,
                "capture_ratio": None,
                "trader_return": None,
            }
        )
    peak_for_curve = follower.initial_cash
    equity_curve = []
    for point in points:
        if point.equity is not None:
            peak_for_curve = max(peak_for_curve, point.equity)
        equity_curve.append(
            {
                "at": utc(point.at).isoformat(),
                "equity": point.equity,
                "drawdown": 1 - point.equity / peak_for_curve if point.equity is not None else None,
            }
        )
    genuine = [s for s in signals if s.decision.get("reason") != "official resolution"]
    trading_fills = [f for f in fills if f.signal_id in {s.id for s in genuine}]
    exits = [f for f in fills if f.side == "SELL"]
    wins, losses = (
        [f.realized_pnl for f in exits if f.realized_pnl > 0],
        [f.realized_pnl for f in exits if f.realized_pnl < 0],
    )
    latencies = [s.decision.get("detection_latency_seconds") for s in genuine]
    latencies = [x for x in latencies if x is not None and x >= 0]
    execution_delays = [
        (utc(f.filled_at) - utc(by_signal[f.signal_id].detected_at)).total_seconds()
        for f in trading_fills
    ]
    # Attribution is in actual follower dollars; it does not invent leader account ROI.
    movement = slippage_cost = 0.0
    for f in trading_fills:
        sig = by_signal[f.signal_id]
        current = sig.decision.get("current_price")
        if current is not None:
            direction = 1 if f.side == "BUY" else -1
            movement += direction * (current - sig.leader_price) * f.shares
            slippage_cost += direction * (f.price - current) * f.shares
    analytics = {
        "mode": "PAPER",
        "copied": len(trading_fills),
        "skipped": sum(s.state in ("SKIPPED", "EXPIRED", "CANCELLED", "FAILED") for s in genuine),
        "signal_fill_rate": len(trading_fills) / len(genuine) if genuine else None,
        "mean_detection_seconds": sum(latencies) / len(latencies) if latencies else None,
        "mean_execution_seconds": sum(execution_delays) / len(execution_delays)
        if execution_delays
        else None,
        "profitable_traders": sum(
            t["total_pnl"] is not None and t["total_pnl"] > 0 for t in traders
        ),
        "unprofitable_traders": sum(
            t["total_pnl"] is not None and t["total_pnl"] < 0 for t in traders
        ),
        "realized_exit_fill_win_rate": len(wins) / len(exits) if exits else None,
        "realized_exit_fill_profit_factor": sum(wins) / -sum(losses) if losses else None,
        "price_movement_cost": movement if trading_fills else None,
        "execution_slippage_cost": slippage_cost if trading_fills else None,
        "execution_fees": sum(f.fees for f in trading_fills),
        "risk_adjusted_return": None,
        "expected_vs_realized_return": None,
        "capture_ratio": None,
        "note": "Exit-fill statistics include partial exits. Signal fill rate uses detected "
        "eligible-period leader events, not full upstream coverage. Unmatched "
        "leader capital and unvalidated forecasts cannot establish capture or calibration.",
    }
    active_capital = sum(a.capital for a in allocations if a.status != "STOPPED")
    reserved_capital = sum(
        max(a.capital if a.status != "STOPPED" else 0, wallet_metrics[a.wallet]["exposure"])
        for a in allocations
    )
    allocated_wallets = {a.wallet for a in allocations}
    reserved_capital += sum(p.cost for p in lots if p.wallet not in allocated_wallets)
    return {
        "id": follower.id,
        "mode": "PAPER",
        "initial_cash": follower.initial_cash,
        "created_at": utc(follower.created_at).isoformat(),
        "cash": follower.cash,
        "equity": equity,
        "valuation_status": "FRESH" if equity is not None else "UNAVAILABLE",
        "realized_pnl": realized,
        "unrealized_pnl": marked_total - cost if complete else None,
        "total_pnl": equity - follower.initial_cash if equity is not None else None,
        "total_return": equity / follower.initial_cash - 1 if equity is not None else None,
        "today_pnl": equity - day_baseline
        if equity is not None and day_baseline is not None
        else None,
        "return_30d": equity / before30 - 1 if equity is not None and before30 else None,
        "peak_equity": peak,
        "drawdown": 1 - equity / peak if equity is not None else None,
        "max_drawdown": max_dd if equity is not None else None,
        "allocated_capital": active_capital,
        "reserved_capital": reserved_capital,
        "unallocated_capital": max(0, follower.initial_cash - reserved_capital),
        "capital_copying": cost,
        "traders_copying": sum(a.status == "ACTIVE" for a in allocations),
        "fees": sum(f.fees for f in fills),
        "positions": positions,
        "traders": traders,
        "open_positions": len(positions),
        "pending_orders": sum(
            s.state in ("DETECTED", "VALIDATED", "ELIGIBLE", "EXECUTION_ATTEMPT") for s in signals
        ),
        "reconciled": reconciled,
        "ledger_error": ledger_error,
        "equity_curve": equity_curve[-2000:],
        "analytics": analytics,
        "policy": CopyPolicy(**follower.policy).model_dump(),
        "as_of": now.isoformat(),
        "valuation_method": (
            "observed bid depth less liquidation fees; unavailable when stale or insufficient"
        ),
        "metrics_note": (
            "Returns use observed paper equity. Drawdown is sampled. "
            "Capture ratio requires matched leader/follower capital."
        ),
    }
