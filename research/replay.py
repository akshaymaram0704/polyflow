"""Chronological follower replay over recorded books, signals and resolution proofs.

Input signals must carry a frozen, timestamped selection score produced before the
leader trade. This simulator never derives follower prices from leader returns.
Missing execution evidence returns unavailable metrics, not zero-performance proof.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict
from datetime import timedelta

from app.copying.risk import CopyPolicy, size_budget
from app.copying.simulator import FeeSchedule, book_time, simulate_fill
from app.scoring.skill import utc

STRATEGIES = (
    "top1",
    "top5_equal",
    "top10_equal",
    "quant_weighted",
    "quant_copyability",
    "expected_return_risk",
    "category_capped",
)


def allocation(rankings: list[dict], strategy: str) -> dict[str, float]:
    if strategy not in STRATEGIES:
        raise ValueError("Unknown strategy")
    rows = sorted(rankings, key=lambda r: (-r["skill_score"], r["wallet"]))
    if strategy in ("top1", "top5_equal", "top10_equal"):
        n = {"top1": 1, "top5_equal": 5, "top10_equal": 10}[strategy]
        rows = rows[:n]
        weights = {r["wallet"]: 1.0 for r in rows}
    else:
        rows = rows[:10]
        weights = {}
        for r in rows:
            w = max(0.0, r["skill_score"])
            if strategy in ("quant_copyability", "category_capped"):
                if r.get("copyability") is None:
                    continue
                w *= r["copyability"] / 100
            if strategy == "expected_return_risk":
                if r.get("expected_return") is None or r.get("expected_risk") is None:
                    continue
                w = max(0.0, r["expected_return"]) / max(0.01, r["expected_risk"]) ** 2
            weights[r["wallet"]] = w
    total = sum(weights.values())
    return {w: x / total for w, x in weights.items()} if total else {}


def replay(
    *,
    signals,
    books,
    resolutions,
    rankings,
    strategy="top5_equal",
    latency=15,
    initial_cash=1000.0,
    policy=None,
    timestamp_resolution_seconds=1,
):
    policy = policy or CopyPolicy(
        min_skill=0, min_copyability=0, require_positive_edge=False, max_daily_loss_fraction=0.1
    )
    if latency < timestamp_resolution_seconds:
        return {"status": "unsupported_resolution", "net_return": None}
    if not books or not signals or not rankings:
        return {"status": "insufficient_execution_data", "net_return": None}
    book_map = defaultdict(list)
    for book in books:
        book_map[book["asset_id"]].append(book)
    for rows in book_map.values():
        rows.sort(key=book_time)
    book_times = {asset: [book_time(b) for b in rows] for asset, rows in book_map.items()}
    ranking_runs = sorted(rankings, key=lambda r: utc(r["as_of"]))
    events = [(utc(s["timestamp"]) + timedelta(seconds=latency), "trade", s) for s in signals]
    events += [(utc(r["known_at"]), "resolution", r) for r in resolutions]
    events.sort(key=lambda x: (x[0], 0 if x[1] == "resolution" else 1, str(x[2].get("id", ""))))
    cash = initial_cash
    positions = {}
    decisions, curve = [], [initial_cash]
    fees_total = turnover = realized = 0.0
    peak = initial_cash
    worst_dd = 0.0
    missing = 0
    seen = set()
    closed_markets = set()
    for when, kind, event in events:
        if kind == "resolution":
            # An explicit proof is required. End date or a 99c quote is insufficient.
            if event.get("confirmed") is not True:
                continue
            closed_markets.add(event["condition_id"])
            for key, pos in list(positions.items()):
                if pos["condition_id"] == event["condition_id"]:
                    proceeds = pos["shares"] * float(pos["asset"] == event["winning_asset"])
                    cash += proceeds
                    realized += proceeds - pos["cost"]
                    del positions[key]
        else:
            if not event.get("id") or event["id"] in seen:
                continue
            seen.add(event["id"])
            trade_time = utc(event["timestamp"])
            runs = [r for r in ranking_runs if utc(r["as_of"]) <= trade_time]
            if not runs or event["condition_id"] in closed_markets:
                continue
            weights = allocation(runs[-1]["wallets"], strategy)
            wallet = event["wallet"]
            if wallet not in weights:
                continue
            asset = event["asset"]
            index = bisect_right(book_times.get(asset, []), when) - 1
            if index < 0:
                missing += 1
                decisions.append({"id": event["id"], "reason": "missing prior book"})
                continue
            book = book_map[asset][index]
            schedule = book.get("fee_schedule")
            if not schedule or utc(schedule["known_at"]) > when:
                missing += 1
                continue
            key = (wallet, asset)
            pos = positions.get(key)
            side = event["side"]
            if side == "SELL" and pos is None:
                continue
            confidence = weights[wallet]
            budget = (
                size_budget(
                    policy,
                    cash=cash,
                    equity=min(initial_cash, initial_cash + realized),
                    positions=list(positions.values()),
                    wallet=wallet,
                    market=event["condition_id"],
                    category=event.get("category", "unknown"),
                    confidence=confidence,
                )
                if side == "BUY"
                else 0.0
            )
            limit = event["price"] + policy.max_price_deviation * (1 if side == "BUY" else -1)
            fill = simulate_fill(
                book,
                side=side,
                budget=budget,
                shares_limit=budget / max(0.000001, event["price"])
                if side == "BUY"
                else pos["shares"],
                limit_price=limit,
                fee=FeeSchedule(schedule["rate"], schedule.get("exponent", 1)),
                execution_at=when,
                max_age=policy.max_quote_age_seconds,
                participation=policy.depth_participation,
                slippage_bps=policy.slippage_buffer_bps,
            )
            decisions.append(
                {
                    "id": event["id"],
                    "at": when.isoformat(),
                    "budget": budget,
                    "leader_price": event["price"],
                    "fill": asdict(fill),
                }
            )
            if fill.shares:
                fees_total += fill.fees
                turnover += fill.notional
                if side == "BUY":
                    cash -= fill.notional + fill.fees
                    if pos is None:
                        pos = {
                            "wallet": wallet,
                            "asset": asset,
                            "condition_id": event["condition_id"],
                            "category": event.get("category", "unknown"),
                            "shares": 0.0,
                            "cost": 0.0,
                        }
                        positions[key] = pos
                    pos["shares"] += fill.shares
                    pos["cost"] += fill.notional + fill.fees
                else:
                    basis = pos["cost"] * fill.shares / pos["shares"]
                    cash += fill.notional - fill.fees
                    realized += fill.notional - fill.fees - basis
                    pos["cost"] -= basis
                    pos["shares"] -= fill.shares
                    if pos["shares"] < 1e-6:
                        del positions[key]
        # Drawdown only from observable fresh liquidation bids; never future prices.
        value, valid = cash, True
        for pos in positions.values():
            index = bisect_right(book_times.get(pos["asset"], []), when) - 1
            if index < 0:
                valid = False
                break
            quote = book_map[pos["asset"]][index]
            if (when - book_time(quote)).total_seconds() > policy.max_quote_age_seconds:
                valid = False
                break
            bids = [float(b["price"]) for b in quote.get("bids", [])]
            if not bids:
                valid = False
                break
            value += max(bids) * pos["shares"]
        if valid:
            curve.append(value)
            peak = max(peak, value)
            worst_dd = max(worst_dd, 1 - value / peak)
        else:
            missing += 1
    # Never turn unsold inventory into zero-value losses or cost-valued profits.
    complete = not positions and missing == 0
    returns = [b / a - 1 for a, b in zip(curve, curve[1:], strict=False) if a > 0]
    return {
        "status": "complete_research_replay" if complete else "incomplete_coverage",
        "strategy": strategy,
        "latency_seconds": latency,
        "policy": policy.model_dump(),
        "net_return": cash / initial_cash - 1 if complete else None,
        "realized_pnl": realized,
        "cash": cash,
        "unclosed_lots": len(positions),
        "missing_observations": missing,
        "max_drawdown": worst_dd if complete else None,
        "event_return_volatility": float(np_std(returns)) if complete else None,
        "fees": fees_total,
        "turnover": turnover / initial_cash,
        "decisions": decisions,
        "limitations": [
            "taker depth is not guaranteed fill",
            "top-of-book marks omit liquidation impact",
            "not production risk engine parity",
            "event-clock volatility is not annualized Sharpe",
        ],
    }


def np_std(values):
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
