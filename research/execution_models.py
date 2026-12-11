"""Execution observation training contracts, calibration and drift diagnostics.

Queue labels are SIMULATED even after fitting; they never become live-calibrated.
Same-book simulator fills cannot calibrate real slippage error or adverse selection.
"""

import math


def calibration(predictions, outcomes, bins=5):
    rows = []
    for lo in range(bins):
        values = [
            (p, y)
            for p, y in zip(predictions, outcomes, strict=True)
            if p is not None
            and y is not None
            and lo / bins <= p <= (lo + 1) / bins
            and (lo == 0 or p > lo / bins)
        ]
        if values:
            rows.append(
                {
                    "lower": lo / bins,
                    "upper": (lo + 1) / bins,
                    "count": len(values),
                    "predicted": sum(x[0] for x in values) / len(values),
                    "observed": sum(x[1] for x in values) / len(values),
                }
            )
    return rows


def drift(reference, current):
    """PSI against frozen training quantile bins, descriptive only; no automatic retraining."""
    import numpy as np

    reference = np.asarray(reference, float)
    current = np.asarray(current, float)
    if len(reference) < 100 or len(current) < 100:
        return {"status": "INSUFFICIENT DATA", "psi": None}
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, 11)))
    if len(edges) < 3:
        return {"status": "CONSTANT FEATURE", "psi": None}
    edges[0], edges[-1] = -np.inf, np.inf
    a = np.histogram(reference, bins=edges)[0] / len(reference)
    b = np.histogram(current, bins=edges)[0] / len(current)
    a = np.maximum(a, 0.0001)
    b = np.maximum(b, 0.0001)
    return {
        "status": "DESCRIPTIVE",
        "psi": float(np.sum((b - a) * np.log(b / a))),
        "action": "review calibration and data changes; no automatic retraining",
    }


def train_fill(rows, horizon=5):
    """Logistic versus constant-rate baseline, chronological market-held-out split."""
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, log_loss
    from sklearn.preprocessing import StandardScaler

    from app.scoring.skill import utc

    valid = [
        r
        for r in rows
        if r.get("source") in ("SIMULATED_PUBLIC_TRADE_QUEUE", "RECONCILED_LIVE_ORDER")
        and r.get("coverage_verified")
        and r.get("target") in (0, 1)
        and r.get("features")
        and all(v is not None and math.isfinite(v) for v in r.get("features", []))
        and utc(r["features_known_at"]) <= utc(r["placed_at"]) < utc(r["outcome_known_at"])
    ]
    valid.sort(key=lambda r: utc(r["placed_at"]))
    # Never mix simulated/live domains into a purported live-calibrated artifact.
    domains = {r["source"] for r in valid}
    result = {
        "status": "UNTRAINED",
        "observations": len(valid),
        "horizon": horizon,
        "artifact": None,
    }
    if len(valid) < 300 or len(domains) != 1 or len({r["market"] for r in valid}) < 50:
        result["reason"] = "need 300 covered observations across 50 markets in one domain"
        return result
    a, b = int(0.6 * len(valid)), int(0.8 * len(valid))
    train = [r for r in valid[:a] if utc(r["outcome_known_at"]) < utc(valid[a]["placed_at"])]
    train_markets = {r["market"] for r in train}
    validation = [
        r
        for r in valid[a:b]
        if r["market"] not in train_markets
        and utc(r["outcome_known_at"]) < utc(valid[b]["placed_at"])
    ]
    prior_markets = train_markets | {r["market"] for r in validation}
    test = [r for r in valid[b:] if r["market"] not in prior_markets]
    if min(len(train), len(validation), len(test)) < 30 or len({r["target"] for r in train}) < 2:
        result["reason"] = "insufficient independent groups/classes after chronological purge"
        return result
    x = np.array([r["features"] for r in train])
    y = np.array([r["target"] for r in train])
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(C=1, max_iter=2000).fit(scaler.transform(x), y)
    metrics = {}
    for name, group in (("validation", validation), ("test", test)):
        xx = np.array([r["features"] for r in group])
        yy = np.array([r["target"] for r in group])
        pred = model.predict_proba(scaler.transform(xx))[:, 1]
        metrics[name] = {
            "count": len(group),
            "brier": float(brier_score_loss(yy, pred)),
            "baseline_brier": float(brier_score_loss(yy, np.full(len(yy), y.mean()))),
            "log_loss": float(log_loss(yy, pred, labels=[0, 1])),
            "calibration": calibration(pred, yy),
        }
    status = (
        "PAPER-CALIBRATED RESEARCH"
        if domains == {"SIMULATED_PUBLIC_TRADE_QUEUE"}
        else "LIVE-OBSERVED RESEARCH"
    )
    result.update(
        status=status,
        evaluation=metrics,
        artifact={
            "enabled": False,
            "status": status,
            "center": scaler.mean_.tolist(),
            "scale": scaler.scale_.tolist(),
            "coef": model.coef_[0].tolist(),
            "intercept": float(model.intercept_[0]),
            "horizon": horizon,
            "source": next(iter(domains)),
        },
    )
    return result


def execution_readiness(orders, fill_markouts):
    known = [o for o in orders if o.get("coverage_verified")]
    return {
        "fill_probability": {"status": "UNTRAINED", "covered_paper_observations": len(known)},
        "slippage": {
            "status": "UNTRAINED",
            "method": "deterministic observed depth + explicit 10bps buffer",
            "limitation": "same-book simulated fills cannot validate live slippage",
        },
        "adverse_selection": {
            "status": "UNTRAINED",
            "fill_markouts": len(fill_markouts),
            "target": "signed future movement conditional on observed fill",
        },
    }


def train_execution_regression(rows, target="adverse_markout"):
    """Ridge versus constant prediction for slippage or conditional post-fill markout.

    Callers supply real delayed-book / simulated-queue / reconciled-live observations.
    Each domain is fitted separately; same-book self-comparisons are excluded.
    """
    import numpy as np
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    from app.scoring.skill import utc

    if target not in ("adverse_markout", "slippage"):
        raise ValueError("unsupported execution target")
    allowed = {"SIMULATED_PUBLIC_TRADE_QUEUE", "RECONCILED_LIVE_ORDER", "DELAYED_RECORDED_BOOK"}
    valid = [
        r
        for r in rows
        if r.get("source") in allowed
        and r.get("coverage_verified")
        and r.get(target) is not None
        and math.isfinite(r[target])
        and r.get("features")
        and all(v is not None and math.isfinite(v) for v in r["features"])
        and utc(r["features_known_at"]) <= utc(r["at"]) < utc(r["outcome_known_at"])
    ]
    valid.sort(key=lambda r: utc(r["at"]))
    unique = {}
    for r in valid:
        unique.setdefault(r["market"], r)
    valid = list(unique.values())
    result = {"status": "UNTRAINED", "target": target, "markets": len(valid), "artifact": None}
    if len(valid) < 160 or len({r["source"] for r in valid}) != 1:
        return result
    a, b = int(0.6 * len(valid)), int(0.8 * len(valid))
    train = [r for r in valid[:a] if utc(r["outcome_known_at"]) < utc(valid[a]["at"])]
    validation = [r for r in valid[a:b] if utc(r["outcome_known_at"]) < utc(valid[b]["at"])]
    test = valid[b:]
    if min(len(train), len(validation), len(test)) < 30:
        return result
    x = np.array([r["features"] for r in train])
    y = np.array([r[target] for r in train])
    scaler = StandardScaler().fit(x)
    model = Ridge(alpha=10).fit(scaler.transform(x), y)
    metrics = {}
    for name, group in (("validation", validation), ("test", test)):
        xx = np.array([r["features"] for r in group])
        yy = np.array([r[target] for r in group])
        pred = model.predict(scaler.transform(xx))
        metrics[name] = {
            "count": len(group),
            "rmse": float(np.sqrt(np.mean((pred - yy) ** 2))),
            "baseline_rmse": float(np.sqrt(np.mean((y.mean() - yy) ** 2))),
            "bias": float(np.mean(pred - yy)),
        }
    result.update(
        status="RESEARCH ONLY",
        evaluation=metrics,
        artifact={
            "enabled": False,
            "center": scaler.mean_.tolist(),
            "scale": scaler.scale_.tolist(),
            "coef": model.coef_.tolist(),
            "intercept": float(model.intercept_),
            "target": target,
            "source": valid[0]["source"],
            "outcomes_known_through": max(r["outcome_known_at"] for r in valid),
        },
    )
    return result
