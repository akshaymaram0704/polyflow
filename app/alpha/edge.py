"""Comparable dollar/share economics; no arbitrary composite opportunity score."""

import math
from dataclasses import asdict

from app.copying.simulator import FeeSchedule, evidence_time, simulate_fill
from app.scoring.skill import utc


def directional_edge(sample, prediction, fee, *, shares=10, buffer=0.002):
    if prediction.get("status") != "VALIDATED" or fee is None:
        return {
            "status": "INSUFFICIENT DATA",
            "net_edge": None,
            "fair_value": None,
            "reason": "validated horizon model and observed fee schedule required",
        }
    mean, uncertainty = prediction["mean"], prediction["uncertainty"]
    future_mid = sample.midpoint + mean
    if not 0 < future_mid < 1:
        return {"status": "OUT OF RANGE", "net_edge": None, "fair_value": None}
    direction = "BUY" if mean > 0 else "SELL"
    sign = 1 if direction == "BUY" else -1
    touch = sample.ask if direction == "BUY" else sample.bid
    fill = simulate_fill(
        sample.book,
        side=direction,
        budget=shares * (touch + fee.per_share(touch)) * 1.02,
        shares_limit=shares,
        limit_price=min(0.999999, touch * 1.02)
        if direction == "BUY"
        else max(0.000001, touch * 0.98),
        fee=fee,
        execution_at=utc(sample.received_at),
        max_age=10,
        participation=0.1,
        slippage_bps=10,
    )
    if fill.shares < shares - 1e-6:
        return {
            "status": "INSUFFICIENT DEPTH",
            "net_edge": None,
            "fair_value": None,
            "reason": "requested directional size cannot fill within observed depth",
        }
    # Future half-spread is an explicitly logged persistence assumption, not an ML estimate.
    exit_half_spread = (sample.ask - sample.bid) / 2
    gross = sign * (future_mid - fill.price)
    fees = fill.fees / fill.shares + fee.per_share(future_mid)
    net = gross - fees - exit_half_spread - buffer - uncertainty
    return dict(
        status="EVALUATED",
        side=direction,
        gross_edge=gross,
        expected_fees=fees,
        executable_price=fill.price,
        expected_entry_slippage=sign * (fill.price - touch),
        capacity=fill.capacity_usd,
        entry_spread_already_in_touch=True,
        assumed_exit_half_spread=exit_half_spread,
        execution_buffer=buffer,
        uncertainty_penalty=uncertainty,
        net_edge=net,
        expected_profit=net * shares,
        expected_price=future_mid,
        fair_value=None,
        horizon=prediction["horizon"],
        shares=shares,
        reason="horizon price forecast; not a resolution probability",
    )


def complete_set(samples, definition, *, now, budget=25, participation=0.1, buffer=0.002):
    """BUY the two complementary outcome tokens of one officially verified condition.

    No naked short complete set and no fuzzy cross-market relation. Coupled fills are
    observed-depth research only: sequential live leg risk cannot be removed by arithmetic.
    """
    out = {
        "status": "UNVERIFIED",
        "net_edge": None,
        "theoretical_edge": None,
        "execution_eligible": False,
        "strategy": "ARBITRAGE",
        "legs": [],
        "reason": "official complementary token/fee proof required",
    }
    if not definition or len(samples) != 2:
        return out
    proof = definition.proof
    contract, info = proof.get("contract", {}), proof.get("fee", {})
    tokens = contract.get("tokens", [])
    if (
        len(tokens) != 2
        or {str(t.get("token_id")) for t in tokens} != {s.asset for s in samples}
        or len({s.market for s in samples}) != 1
        or contract.get("condition_id") != samples[0].market
        or contract.get("closed") is not False
        or contract.get("active") is not True
        or contract.get("accepting_orders") is not True
        or info.get("ao") is not True
    ):
        return out
    # A same-condition binary YES/NO pair has the standard complete-set payoff,
    # including on the neg-risk exchange. We do not invoke cross-condition NO->YES
    # conversions. Official CTF/neg-risk documentation distinguishes those operations.
    out["contract_type"] = (
        "negative-risk binary pair" if contract.get("neg_risk") else "binary pair"
    )
    out["conversion_required"] = False
    if not 0 <= (now - utc(definition.observed_at)).total_seconds() <= 300:
        out["reason"] = "stale contract/fee proof"
        return out
    try:
        fresh = all(
            0 <= (now - evidence_time(s.book)).total_seconds() <= 10 and utc(s.received_at) <= now
            for s in samples
        )
    except (ValueError, KeyError, TypeError, OverflowError):
        fresh = False
    if not fresh:
        out["reason"] = "stale book"
        return out
    try:
        fee = FeeSchedule(float(info["fd"]["r"]), float(info["fd"]["e"]))
        theoretical = 1 - sum(s.ask for s in samples)
        minimum = max(float(contract.get("minimum_order_size", 0)), 1e-6)
        touch_cost = sum(
            s.ask * 1.001 + fee.per_share(s.ask * 1.001) for s in samples if 0 < s.ask * 1.001 < 1
        )
        # Enumerate joint depth breakpoints; do not extrapolate small capital linearly.
        candidates = {minimum, math.floor(budget / max(0.000001, touch_cost) * 1e6) / 1e6}
        for s in samples:
            cumulative = 0
            for level in s.book["asks"]:
                cumulative += float(level["size"]) * participation
                candidates.add(cumulative)
        best = None
        minimum = max(float(contract.get("minimum_order_size", 0)), 1e-6)
        for q in sorted(candidates):
            if q < minimum:
                continue
            fills = [
                simulate_fill(
                    s.book,
                    side="BUY",
                    budget=budget,
                    shares_limit=q,
                    limit_price=0.999999,
                    fee=fee,
                    execution_at=now,
                    max_age=10,
                    participation=participation,
                    slippage_bps=10,
                )
                for s in samples
            ]
            if any(f.shares < q - 1e-5 for f in fills):
                continue
            cost = sum(f.notional + f.fees for f in fills)
            if cost > budget:
                continue
            profit = q - cost - 2 * buffer * q
            option = {
                "shares": q,
                "capital_required": cost,
                "expected_profit": profit,
                "net_edge": profit / q,
                "return_on_capital": profit / cost if cost else None,
                "capacity": cost,
                "legs": [
                    {"asset": s.asset, "outcome": s.outcome, "fill": asdict(f)}
                    for s, f in zip(samples, fills, strict=True)
                ],
            }
            if best is None or profit > best["expected_profit"]:
                best = option
        out.update(
            status="EVALUATED",
            theoretical_edge=theoretical,
            reason="no profitable finite-depth size",
            proof_at=utc(definition.observed_at).isoformat(),
            fees=asdict(fee),
            leg_risk="non-atomic legs; no live simultaneous-fill guarantee",
            payout_per_complete_set=1,
            horizon="resolution or verified merge",
            requires_atomic_execution=True,
        )
        if best:
            out.update(best)
            out["status"] = "PAPER CANDIDATE" if best["expected_profit"] > 0 else "NO NET EDGE"
            out["reason"] = "joint observed depth after fees and per-leg buffers"
        return out
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        out["reason"] = "unsupported contract/fees/book"
        return out


def route_options(taker, maker=None, wait=None):
    """Compare dollar EV only when supported; missing fill EV never becomes zero cost."""
    values = {"TAKER": taker, "MAKER": maker, "WAIT": wait}
    supported = {k: v for k, v in values.items() if v is not None and math.isfinite(v)}
    winner = max(supported, key=supported.get) if supported else "SKIP"
    if not supported or supported[winner] <= 0:
        winner = "SKIP"
    return {
        "choice": winner,
        "expected_dollar_values": values,
        "missing_models": [k for k, v in values.items() if v is None],
    }


def fractional_kelly(probability, uncertainty, cost, fraction=0.1):
    """Research only. Binary terminal payoff, per-share all-in cost; no leverage."""
    if not all(math.isfinite(x) for x in (probability, uncertainty, cost, fraction)):
        raise ValueError("nonfinite Kelly input")
    if not 0 <= probability <= 1 or uncertainty < 0 or not 0 < cost < 1 or not 0 < fraction <= 0.5:
        raise ValueError("invalid Kelly input")
    p_lower = max(0, probability - uncertainty)
    return fraction * max(0, (p_lower - cost) / (1 - cost))
