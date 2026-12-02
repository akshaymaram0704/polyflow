"""Read-only research evidence; stored measurements never imply a live feed."""

import math
from collections import defaultdict

from app.alpha.models import baseline_comparison
from app.scoring.skill import utc


def finite_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: finite_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [finite_json(v) for v in value]
    return value


def model_report(row):
    """A malformed historical report must not hide the rest of the dashboard."""
    original = row.artifact
    a = finite_json(original) if isinstance(original, dict) else {}

    def mapping(key):
        value = a.get(key)
        return value if isinstance(value, dict) else {}

    def array(key):
        value = a.get(key)
        return value if isinstance(value, list) else []

    return {
        "id": row.id,
        "name": row.name,
        "category": row.category,
        "horizon": row.horizon,
        "status": row.status,
        "enabled": row.enabled,
        "created_at": utc(row.created_at),
        "evaluation": {k: v for k, v in mapping("evaluation").items() if isinstance(v, dict)},
        "test_points": [
            p
            for p in array("test_points")
            if isinstance(p, dict)
            and all(type(p.get(k)) in (int, float) for k in ("actual", "predicted"))
        ],
        "features": [v if isinstance(v, str) else "Unknown feature" for v in array("features")],
        "coefficients": [v if type(v) in (int, float) else None for v in array("coef")],
        "limitations": [v for v in array("limitations") if isinstance(v, str)],
        "purpose": a.get("purpose") if isinstance(a.get("purpose"), str) else None,
        "baseline_comparison": baseline_comparison(original),
        "hyperparameters": mapping("hyperparameters"),
        "comparison": mapping("comparison"),
        "data_coverage": mapping("data_coverage"),
        "outcome_report": mapping("outcome_report"),
    }


def sample_window(samples, now):
    """Summarize the bounded latency window, comparing prices within each token."""
    markets = {}
    prices = defaultdict(lambda: defaultdict(set))
    for s in samples:
        entry = markets.setdefault(
            s.market,
            {
                "market": s.market,
                "title": s.features.get("market_title") or s.market,
                "samples": 0,
                "first_received_at": utc(s.received_at),
                "last_received_at": utc(s.received_at),
            },
        )
        entry["samples"] += 1
        entry["first_received_at"] = min(entry["first_received_at"], utc(s.received_at))
        entry["last_received_at"] = max(entry["last_received_at"], utc(s.received_at))
        prices[s.market][s.asset].add(s.midpoint)
    for market, entry in markets.items():
        entry["outcomes"] = len(prices[market])
        entry["outcomes_with_price_changes"] = sum(len(p) > 1 for p in prices[market].values())
    first = min((utc(s.received_at) for s in samples), default=None)
    last = max((utc(s.received_at) for s in samples), default=None)
    age = (now - last).total_seconds() if last else None
    status = "NO OBSERVATIONS"
    if age is not None:
        status = (
            "CLOCK SKEW" if age < 0 else "RECENT OBSERVATIONS" if age <= 30 else "HISTORICAL DATA"
        )
    return {
        "status": status,
        "as_of": now,
        "first_received_at": first,
        "last_received_at": last,
        "age_seconds": age,
        "recent_within_seconds": 30,
        "sample_count": len(samples),
        "markets": sorted(markets.values(), key=lambda m: (-m["samples"], m["market"])),
        "scope": "Latest 1,000 stored samples; activity is compared within each outcome token.",
    }
