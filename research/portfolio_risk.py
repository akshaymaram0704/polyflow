"""Risk experiments on actual complete portfolio-day returns, never fabricated inputs."""

import math


def ruin_experiment(days, seed=17, paths=2000, length=180, block_days=7):
    """Moving-block bootstrap preserves local time dependence; tails remain conditional.

    days must be comparable, complete net portfolio returns including open-position
    marks, fees, cash and exposure. Trade returns cannot be passed as daily equity.
    """
    import numpy as np

    valid = [
        d
        for d in days
        if d.get("source") == "reconciled_portfolio_day"
        and d.get("complete")
        and d.get("net_return") is not None
        and math.isfinite(d["net_return"])
    ]
    result = {"status": "INSUFFICIENT DATA", "days": len(valid), "results": None}
    if len(valid) < 90:
        return result
    valid.sort(key=lambda d: d["day"])
    if len({d["day"] for d in valid}) != len(valid):
        raise ValueError("duplicate portfolio dates")
    from datetime import date

    if any(
        (date.fromisoformat(b["day"]) - date.fromisoformat(a["day"])).days != 1
        for a, b in zip(valid, valid[1:], strict=False)
    ):
        return {**result, "reason": "incomplete portfolio calendar"}
    returns = np.array([d["net_return"] for d in valid])
    if np.any(returns < -1):
        raise ValueError("unlevered portfolio loses more than its equity")
    rng = np.random.default_rng(seed)
    drawdowns = []
    logs = []
    streaks = []
    for _ in range(paths):
        sequence = []
        while len(sequence) < length:
            start = int(rng.integers(0, len(returns) - block_days + 1))
            sequence.extend(returns[start : start + block_days])
        sequence = np.array(sequence[:length])
        equity = np.concatenate(([1.0], np.cumprod(1 + sequence)))
        dd = 1 - equity / np.maximum.accumulate(equity)
        drawdowns.append(float(dd.max()))
        logs.append(float(np.log(equity[-1])) if equity[-1] > 0 else None)
        streak = longest = 0
        for r in sequence:
            streak = streak + 1 if r < 0 else 0
            longest = max(longest, streak)
        streaks.append(longest)
    return {
        "status": "CONDITIONAL BOOTSTRAP RESEARCH",
        "days": len(valid),
        "seed": seed,
        "paths": paths,
        "length": length,
        "block_days": block_days,
        "results": {
            "probability_10pct_drawdown": float(np.mean(np.array(drawdowns) >= 0.1)),
            "probability_20pct_drawdown": float(np.mean(np.array(drawdowns) >= 0.2)),
            "probability_30pct_drawdown": float(np.mean(np.array(drawdowns) >= 0.3)),
            "probability_50pct_impairment": float(np.mean(np.array(drawdowns) >= 0.5)),
            "median_max_drawdown": float(np.median(drawdowns)),
            "p95_losing_streak": float(np.quantile(streaks, 0.95)),
            "mean_log_growth": float(np.mean(logs)) if all(x is not None for x in logs) else None,
        },
        "limitations": "Conditional on observed regimes; unseen tails remain unknown.",
    }
