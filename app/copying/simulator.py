"""Finite-depth taker simulation. A quote is evidence, not a guarantee of filling."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from app.scoring.skill import utc


@dataclass(frozen=True)
class FeeSchedule:
    rate: float
    exponent: float = 1
    source: str = "observed_clob_market_info"

    def per_share(self, price: float) -> float:
        if not all(math.isfinite(x) for x in (self.rate, self.exponent, price)):
            raise ValueError("nonfinite fee input")
        if not 0 <= self.rate <= 1 or not 0 < self.exponent <= 3 or not 0 < price < 1:
            raise ValueError("unsupported fee schedule")
        return self.rate * (price * (1 - price)) ** self.exponent


@dataclass
class FillResult:
    shares: float = 0
    notional: float = 0
    fees: float = 0
    price: float = 0
    capacity_usd: float = 0
    reason: str = "no executable depth"
    levels: list[dict] = field(default_factory=list)


def book_time(book: dict) -> datetime:
    value = float(book["timestamp"])
    if value > 1e11:
        value /= 1000
    from datetime import UTC

    return datetime.fromtimestamp(value, UTC)


def evidence_time(book: dict) -> datetime:
    """Fresh HTTP confirmation is distinct from the last book-change timestamp.

    Only the backend's official REST reader supplies this provenance. Raw WS/replay
    books keep their source-time rule. Never rewrite the provider's timestamp.
    """
    source = book_time(book)
    if book.get("verification_source") == "official_clob_rest":
        observed = utc(book["verified_at"])
        if (source - observed).total_seconds() > 1:
            raise ValueError("future source relative to REST confirmation")
        return observed
    return source


def simulate_fill(
    book: dict,
    *,
    side: str,
    budget: float,
    shares_limit: float,
    limit_price: float,
    fee: FeeSchedule,
    execution_at: datetime,
    max_age: float,
    participation: float,
    slippage_bps: float = 0,
) -> FillResult:
    """Buy budget includes costs; sell bounded by owned shares, never synthetic shorts.

    Quotes must precede execution and be fresh. Replay callers must select quotes
    at/before the delayed execution time; no nearest/future quote substitution.
    Participation and extra adverse price buffer are assumptions reported in fills.
    """
    result = FillResult()
    try:
        age = (utc(execution_at) - evidence_time(book)).total_seconds()
        if age < 0 or age > max_age:
            result.reason = "future or stale quote"
            return result
        if side not in ("BUY", "SELL"):
            raise ValueError("unsupported side")
        if not all(
            math.isfinite(x)
            for x in (budget, shares_limit, limit_price, participation, slippage_bps)
        ):
            raise ValueError("nonfinite sizing input")
        if not 0 < participation <= 1 or budget < 0 or shares_limit < 0:
            raise ValueError("invalid sizing input")
        bids = sorted([(float(x["price"]), float(x["size"])) for x in book["bids"]], reverse=True)
        asks = sorted([(float(x["price"]), float(x["size"])) for x in book["asks"]])
        levels = asks if side == "BUY" else bids
        if not bids or not asks or bids[0][0] >= asks[0][0]:
            result.reason = "missing or crossed book"
            return result
        for p, size in bids + asks:
            if not math.isfinite(p) or not math.isfinite(size) or not 0 < p < 1 or size < 0:
                raise ValueError("invalid book level")
        for raw_price, size in levels:
            price = raw_price * (1 + slippage_bps / 10000 * (1 if side == "BUY" else -1))
            if not 0 < price < 1:
                continue
            if side == "BUY" and price > limit_price or side == "SELL" and price < limit_price:
                continue
            fee_share = fee.per_share(price)
            available = size * participation
            result.capacity_usd += available * price
            remaining = max(0, shares_limit - result.shares)
            if side == "BUY":
                remaining = min(
                    remaining, max(0, budget - result.notional - result.fees) / (price + fee_share)
                )
            amount = math.floor(min(available, remaining) * 1e6) / 1e6
            if amount <= 0:
                continue
            result.shares += amount
            result.notional += amount * price
            result.fees += amount * fee_share
            result.levels.append({"price": price, "raw_price": raw_price, "shares": amount})
        if result.shares < float(book.get("min_order_size", 0)):
            return FillResult(capacity_usd=result.capacity_usd, reason="below minimum order size")
        if result.shares:
            result.price = result.notional / result.shares
            result.reason = "simulated from observed depth"
        return result
    except (ValueError, KeyError, TypeError, OverflowError):
        return FillResult(reason="invalid book or fee data")


def copyability(attempts: list[dict], minimum: int = 20) -> dict:
    """95% Wilson lower bound on adequate paper execution, not alpha capture.

    Success: >=80% of requested dollars filled within configured price limit.
    Requires >=20 execution attempts; policy rejects are not execution failures.
    """
    n = len(attempts)
    k = sum(x.get("fill_fraction", 0) >= 0.8 for x in attempts)
    if n < minimum:
        return {"score": None, "attempts": n, "definition": "paper_fill_reliability_v1"}
    z = 1.96
    p = k / n
    lower = (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (
        1 + z * z / n
    )
    return {"score": 100 * lower, "attempts": n, "definition": "paper_fill_reliability_v1"}
