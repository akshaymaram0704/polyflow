"""Purged chronological follower-return fitting. No backdating of public observations.

Usage: python -m research.follower_model --input forward-roundtrips.jsonl --output model.json
Only matched REAL observed-depth paper/live round trips are eligible. Synthetic
engineering scenarios are rejected. The output is disabled until operator model review.
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from app.scoring.follower import FEATURES, VERSION
from app.scoring.skill import utc


def train(rows):
    import numpy as np
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    valid = []
    for r in rows:
        if r.get("source") not in ("observed_paper_roundtrip", "reconciled_live_roundtrip"):
            continue
        if (
            len(r.get("features", [])) != len(FEATURES)
            or not all(x is not None and np.isfinite(x) for x in r["features"])
            or not np.isfinite(r.get("return_net", float("nan")))
        ):
            continue
        if utc(r["features_known_at"]) > utc(r["entered_at"]) or utc(r["outcome_known_at"]) <= utc(
            r["entered_at"]
        ):
            continue
        valid.append(r)
    valid.sort(key=lambda r: utc(r["entered_at"]))
    # Do not treat repeated traders/fills in one market as independent examples.
    unique = {}
    for r in valid:
        unique.setdefault(r["market"], r)
    valid = list(unique.values())
    report = {
        "version": VERSION,
        "enabled": False,
        "features": list(FEATURES),
        "created_at": datetime.now(UTC).isoformat(),
        "eligible_markets": len(valid),
        "validation_status": "INSUFFICIENT EVIDENCE",
        "train": None,
        "validation": None,
        "test": None,
        "walk_forward": [],
        "model": None,
    }
    if len(valid) < 160:
        return report
    a, b = int(len(valid) * 0.6), int(len(valid) * 0.8)
    val_at, test_at = utc(valid[a]["entered_at"]), utc(valid[b]["entered_at"])
    sets = [
        [r for r in valid[:a] if utc(r["outcome_known_at"]) < val_at],
        [r for r in valid[a:b] if utc(r["outcome_known_at"]) < test_at],
        valid[b:],
    ]
    if min(map(len, sets)) < 30:
        report["reason"] = "insufficient samples after label-horizon purge"
        return report

    def xy(rs):
        return np.array([r["features"] for r in rs]), np.array([r["return_net"] for r in rs])

    x, y = xy(sets[0])
    xv, yv = xy(sets[1])
    xt, yt = xy(sets[2])
    scaler = StandardScaler().fit(x)
    candidates = []
    for alpha in (0.1, 1, 10, 100):
        model = Ridge(alpha=alpha).fit(scaler.transform(x), y)
        candidates.append(
            (float(np.mean((model.predict(scaler.transform(xv)) - yv) ** 2)), alpha, model)
        )
    _, alpha, model = min(candidates, key=lambda item: item[0])
    residual = yv - model.predict(scaler.transform(xv))
    penalty = float(np.quantile(-residual, 0.95))
    penalty = max(0, penalty)

    def metrics(rs, xx, yy):
        pred = model.predict(scaler.transform(xx))
        selected = yy[pred > penalty]
        mean = float(np.mean(selected)) if len(selected) else None
        lower = (
            mean - 1.96 * float(np.std(selected, ddof=1)) / np.sqrt(len(selected))
            if len(selected) > 1
            else None
        )
        return {
            "markets": len(rs),
            "rmse": float(np.sqrt(np.mean((pred - yy) ** 2))),
            "selected": len(selected),
            "selected_mean_net_return": mean,
            "selected_lower_bound": lower,
            "baseline_mean": float(np.mean(yy)),
        }

    report.update(
        train=metrics(sets[0], x, y),
        validation=metrics(sets[1], xv, yv),
        test=metrics(sets[2], xt, yt),
        alpha=alpha,
    )
    # Fixed-origin, out-of-sample folds; each refit purges labels unknown at fold start.
    # Hyperparameters use validation labels: folds must begin after that boundary.
    for start in range(b, len(valid), max(30, len(valid) // 10)):
        boundary = utc(valid[start]["entered_at"])
        prior = [r for r in valid[:start] if utc(r["outcome_known_at"]) < boundary]
        future = valid[start : start + max(30, len(valid) // 10)]
        if len(prior) < 50 or len(future) < 10:
            continue
        px, py = xy(prior)
        fx, fy = xy(future)
        norm = StandardScaler().fit(px)
        fitted = Ridge(alpha=alpha).fit(norm.transform(px), py)
        pred = fitted.predict(norm.transform(fx))
        report["walk_forward"].append(
            {
                "train_markets": len(prior),
                "test_markets": len(future),
                "mean_net_return": float(np.mean(fy[pred > penalty]))
                if np.any(pred > penalty)
                else None,
            }
        )
    passed = report["test"]["selected"] >= 30 and (report["test"]["selected_lower_bound"] or -1) > 0
    report["validation_status"] = "PASSED" if passed else "FAILED"
    report["model"] = {
        "version": VERSION,
        "enabled": False,
        "validation_status": report["validation_status"],
        "trained_at": datetime.now(UTC).isoformat(),
        "training_cutoff": max(r["outcome_known_at"] for r in sets[0] + sets[1]),
        "features": list(FEATURES),
        "center": scaler.mean_.tolist(),
        "scale": scaler.scale_.tolist(),
        "min": x.min(axis=0).tolist(),
        "max": x.max(axis=0).tolist(),
        "coefficients": model.coef_.tolist(),
        "intercept": float(model.intercept_),
        "residual_std": float(np.std(residual, ddof=1)),
        "uncertainty_penalty": penalty,
    }
    report["limitations"] = [
        "Current universe selection bias may remain",
        "No market overlap across splits",
        "One example per market sacrifices data to reduce dependence",
        "No claim that normal lower bounds are calibrated under regime shifts",
        "Model remains disabled pending prospective review",
    ]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = [json.loads(x) for x in args.input.read_text().splitlines() if x.strip()]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(train(rows), indent=2, allow_nan=False))
