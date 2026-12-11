"""Central operator-configured risk controls, shared by paper and replay."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CopyPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    paused: bool = True
    copy_new_positions: bool = True
    copy_exits: bool = True
    auto_execute: bool = True
    max_slippage_fraction: float = Field(0.02, ge=0, le=0.2)
    max_trader_drawdown_fraction: float = Field(0.1, gt=0, le=1)
    leaders: list[str] = Field(default_factory=list, max_length=50)
    disabled_markets: list[str] = Field(default_factory=list, max_length=1000)
    max_trade_usd: float = Field(25, gt=0, le=100000)
    max_trader_fraction: float = Field(0.1, gt=0, le=1)
    max_market_fraction: float = Field(0.05, gt=0, le=1)
    max_category_fraction: float = Field(0.2, gt=0, le=1)
    max_total_fraction: float = Field(0.5, gt=0, le=1)
    max_correlated_fraction: float = Field(0.2, gt=0, le=1)
    overlap_threshold: float = Field(0.6, ge=0, le=1)
    trade_fraction: float = Field(0.01, gt=0, le=0.1)
    max_daily_loss_fraction: float = Field(0.02, gt=0, le=1)
    max_open_risk_fraction: float = Field(0.02, gt=0, le=1)
    max_drawdown_fraction: float = Field(0.1, gt=0, le=1)
    min_skill: float = Field(50, ge=0, le=100)
    min_copyability: float = Field(50, ge=0, le=100)
    require_positive_edge: bool = True
    max_signal_age_seconds: float = Field(60, gt=0, le=3600)
    processing_delay_seconds: float = Field(1, ge=0, le=300)
    max_quote_age_seconds: float = Field(10, gt=0, le=60)
    max_price_deviation: float = Field(0.02, ge=0, le=0.2)  # price points, NOT percent ROI
    max_spread: float = Field(0.03, ge=0, le=0.3)
    depth_participation: float = Field(0.1, gt=0, le=0.25)
    min_capacity_usd: float = Field(5, ge=0, le=100000)
    slippage_buffer_bps: float = Field(10, ge=0, le=1000)

    @model_validator(mode="before")
    @classmethod
    def preserve_existing_open_cap(cls, data):
        # Old policies used daily loss as an open-capital bound. Preserve that
        # cap when reading them, while allowing the two controls to diverge.
        if isinstance(data, dict) and "max_open_risk_fraction" not in data:
            return {**data, "max_open_risk_fraction": data.get("max_daily_loss_fraction", 0.02)}
        return data

    @field_validator("leaders")
    @classmethod
    def valid_wallets(cls, wallets):
        if any(not re.fullmatch(r"0x[0-9a-fA-F]{40}", w) for w in wallets):
            raise ValueError("Leaders must be 0x-prefixed wallet addresses")
        return sorted(set(w.lower() for w in wallets))


def size_budget(
    policy: CopyPolicy,
    *,
    cash: float,
    equity: float,
    positions: list[dict],
    wallet: str,
    market: str,
    category: str,
    confidence: float,
) -> float:
    """No leverage/Kelly. Risk budget shrinks with evidence confidence.

    Exposure uses all follower lots, including overlapping leaders on one market.
    Unknown categories share a single conservative bucket. Spend includes fees.
    """
    base = min(equity, cash + sum(p["cost"] for p in positions))

    def exposure(key, value):
        return sum(p["cost"] for p in positions if p[key] == value)

    return max(
        0.0,
        min(
            cash,
            policy.max_trade_usd,
            base * policy.trade_fraction * confidence,
            base * policy.max_trader_fraction - exposure("wallet", wallet),
            base * policy.max_market_fraction - exposure("condition_id", market),
            base * policy.max_category_fraction - exposure("category", category),
            base * policy.max_total_fraction - sum(p["cost"] for p in positions),
            base * policy.max_open_risk_fraction - sum(p["cost"] for p in positions),
        ),
    )
