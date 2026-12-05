"""Versioned, conservative realized-opportunity evidence. Not calibrated alpha.

Normal/inverse-gamma power-likelihood prior on bounded log opportunity returns.
No portfolio Sharpe/drawdown claims are made from closed-position cross sections.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

MODEL_VERSION = "realized-nig-v2-loss-aware-unvalidated"


@dataclass(frozen=True)
class SkillConfig:
    half_life_days: float = 90
    min_markets: int = 20
    min_span_days: int = 30
    min_cost: float = 10
    min_log_return: float = -2.302585092994046  # log(.1): preserve total losses in raw metrics
    max_log_return: float = 1.3862943611198906  # log(4)
    kappa0: float = 10
    alpha0: float = 3
    beta0: float = 0.25
    bound_z: float = 1.645
    display_scale: float = 0.1


def utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def skill_score(
    observations: list[dict], as_of: datetime, cfg: SkillConfig = SkillConfig()
) -> dict:
    """Only facts actually known by as_of; latest cumulative revision per asset.

    Market grouping makes splitting fills/outcomes within a market unhelpful.
    Distinct correlated markets are still a limitation, disclosed in evidence.
    """
    as_of = utc(as_of)
    latest = {}
    excluded = 0
    for row in observations:
        try:
            event, known = utc(row["event_at"]), utc(row["known_at"])
            cost, pnl = float(row["cost"]), float(row["pnl"])
            if event > as_of or known > as_of:
                continue
            if not math.isfinite(cost) or not math.isfinite(pnl) or cost <= 0:
                excluded += 1
                continue
            key = (row["condition_id"], row["asset"])
            previous = latest.get(key)
            if previous is None or (known, event) > (previous[0], previous[1]):
                latest[key] = (known, event, cost, pnl)
        except (KeyError, TypeError, ValueError, OverflowError):
            excluded += 1
    grouped = {}
    for (market, _), (_, event, cost, pnl) in latest.items():
        prior = grouped.get(market, (event, 0.0, 0.0))
        grouped[market] = (max(event, prior[0]), cost + prior[1], pnl + prior[2])
    points = []
    for market, (event, cost, pnl) in sorted(grouped.items()):
        if cost < cfg.min_cost:
            excluded += 1
            continue
        # Fees and reported basis rounding can produce losses below -100%.
        # Preserve these losses; deleting them would create survivorship bias.
        raw = pnl / cost
        x = max(cfg.min_log_return, min(cfg.max_log_return, math.log(max(0.000001, 1 + raw))))
        weight = 2 ** (-max(0.0, (as_of - event).total_seconds() / 86400) / cfg.half_life_days)
        points.append((market, event, cost, pnl, raw, x, weight))
    n = len(points)
    total_weight = sum(p[6] for p in points)
    span = (
        (max(p[1] for p in points) - min(p[1] for p in points)).total_seconds() / 86400
        if points
        else 0.0
    )
    mean = sum(p[5] * p[6] for p in points) / total_weight if total_weight else 0.0
    kappa = cfg.kappa0 + total_weight
    mu = total_weight * mean / kappa
    alpha = cfg.alpha0 + total_weight / 2
    beta = (
        cfg.beta0
        + 0.5 * sum(p[6] * (p[5] - mean) ** 2 for p in points)
        + cfg.kappa0 * total_weight * mean**2 / (2 * kappa)
    )
    # Posterior mean uncertainty; normal approximation, not a calibrated interval.
    se = math.sqrt(beta / ((alpha - 1) * kappa))
    lower = mu - cfg.bound_z * se
    eligible = n >= cfg.min_markets and span >= cfg.min_span_days
    reason = (
        "eligible evidence; predictive validity untested"
        if eligible
        else "insufficient realized history"
    )
    raw_returns = [p[4] for p in points]
    total_cost = sum(p[2] for p in points)
    total_pnl = sum(p[3] for p in points)
    return {
        "model_version": MODEL_VERSION,
        "model_status": "unvalidated",
        "score": round(100 / (1 + math.exp(-lower / cfg.display_scale)), 6) if eligible else None,
        "eligible": eligible,
        "reason": reason,
        "markets": n,
        "span_days": span,
        "effective_observations": total_weight,
        "confidence_weight": total_weight / kappa,
        "posterior_mean_log_return": mu,
        "posterior_se": se,
        "lower_bound_log_return": lower,
        "realized_pnl": total_pnl,
        "cost_basis": total_cost,
        "roi": total_pnl / total_cost if total_cost else None,
        "mean_return": statistics.fmean(raw_returns) if n else None,
        "median_return": statistics.median(raw_returns) if n else None,
        "return_dispersion": statistics.pstdev(raw_returns) if n > 1 else None,
        "win_rate": sum(r > 0 for r in raw_returns) / n if n else None,
        "worst_opportunity_return": min(raw_returns) if n else None,
        "active_days": len({p[1].date() for p in points}),
        "concentration_hhi": sum((p[2] / total_cost) ** 2 for p in points) if total_cost else None,
        "max_drawdown": None,
        "sharpe": None,
        "alpha": None,
        "expected_copy_return": None,
        "expected_copy_risk": None,
        "excluded": excluded,
        "config": asdict(cfg),
        "limitations": [
            "closed positions are not an equity curve",
            "market dependence unresolved",
            "bounded survivor-selected history",
            "prior and half-life not fitted",
        ],
    }
