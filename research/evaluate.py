"""Purged walk-forward comparisons; never fit preprocessing on future samples.

Run `python -m research.evaluate --capture ... --output ...`.
A current API download cannot certify past feature availability. Insufficient
coverage is a result, not an invitation to substitute future-known data.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import ElasticNet, Lasso, LinearRegression, LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import RobustScaler

from app.scoring.skill import MODEL_VERSION, SkillConfig, skill_score, utc

FEATURES = [
    "roi",
    "mean_return",
    "median_return",
    "return_dispersion",
    "win_rate",
    "markets",
    "span_days",
    "active_days",
    "concentration_hhi",
    "confidence_weight",
    "lower_bound_log_return",
]
BASELINES = ["legacy_polyflow", "total_pnl", "roi", "win_rate", "risk_adjusted", "quant_factor"]
ESTIMATORS = ["linear", "ridge", "lasso", "elastic_net", "logistic", "gradient_boosted_trees"]


def models():
    return {
        "linear": LinearRegression(),
        "ridge": Ridge(alpha=10),
        "lasso": Lasso(alpha=0.01, max_iter=10000),
        "elastic_net": ElasticNet(alpha=0.01, l1_ratio=0.5, max_iter=10000),
        "logistic": LogisticRegression(C=0.1, max_iter=1000, random_state=0),
        "gradient_boosted_trees": HistGradientBoostingRegressor(
            max_iter=100, max_leaf_nodes=7, l2_regularization=10, random_state=0
        ),
    }


def finite_ic(prediction, target):
    if len(target) < 3 or len(set(target)) < 2 or len(set(prediction)) < 2:
        return None
    result = float(spearmanr(prediction, target).statistic)
    return result if np.isfinite(result) else None


def metrics(prediction, target):
    prediction, target = np.asarray(prediction), np.asarray(target)
    order = np.argsort(-prediction, kind="stable")
    n = len(target)
    result = {
        "n": n,
        "rank_ic": finite_ic(prediction, target),
        "mean_forward_target": float(np.mean(target)),
        "deciles": None,
    }
    if n >= 30:
        result["deciles"] = [
            {
                "bucket": i + 1,
                "n": len(ids),
                "mean": float(np.mean(target[ids])),
                "median": float(np.median(target[ids])),
                "probability_positive": float(np.mean(target[ids] > 0)),
            }
            for i, ids in enumerate(np.array_split(order, 10))
        ]
    return result


def build_snapshots(observations, *, horizon_days=90, lookback_days=180):
    """Opportunity target, not portfolio ROI: mean bounded log return of newly
    closed assets in (T,T+90d], only if known by end. Revisions of old assets are
    excluded from the forward target. Cashflow/equity targets need a separate ledger.
    """
    if not observations:
        return []
    grouped = defaultdict(list)
    for row in observations:
        grouped[row["wallet"]].append(row)
    first = min(utc(r["event_at"]) for r in observations)
    last_known = max(utc(r["known_at"]) for r in observations)
    cut = first.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(
        days=lookback_days
    )
    output = []
    while cut + timedelta(days=horizon_days) <= last_known:
        end = cut + timedelta(days=horizon_days)
        for wallet, rows in sorted(grouped.items()):
            history = [
                r
                for r in rows
                if cut - timedelta(days=lookback_days) <= utc(r["event_at"]) <= cut
                and utc(r["known_at"]) <= cut
            ]
            feature = skill_score(history, cut)
            if not feature["eligible"]:
                continue
            previous_assets = {r["asset"] for r in rows if utc(r["event_at"]) <= cut}
            future = [
                r
                for r in rows
                if cut < utc(r["event_at"]) <= end
                and utc(r["known_at"]) <= end
                and r["asset"] not in previous_assets
            ]
            target = skill_score(future, end)
            if target["markets"] < 5:
                continue
            output.append(
                {
                    "wallet": wallet,
                    "as_of": cut.isoformat(),
                    "label_end": end.isoformat(),
                    "target": target["posterior_mean_log_return"],
                    "features": feature,
                    "target_type": "forward_closed_opportunity_log_return",
                }
            )
        cut += timedelta(days=horizon_days)
    return output


def compare(snapshots):
    """Earliest folds train, later folds validation, last fold held untouched.
    Purge any training label whose end is at/after validation feature time.
    Fixed small model menu; validation mean IC selects once, last test run once.
    """
    dates = sorted({row["as_of"] for row in snapshots})
    base = {
        "status": "insufficient_data",
        "snapshot_rows": len(snapshots),
        "dates": dates,
        "models": {name: {"status": "not_evaluated"} for name in BASELINES + ESTIMATORS},
        "production_promotion": False,
    }
    if len(dates) < 5:
        return {**base, "reason": "Need at least five nonoverlapping labeled snapshot cohorts"}

    def matrix(rows):
        return np.array(
            [
                [
                    r["features"].get(k) if r["features"].get(k) is not None else np.nan
                    for k in FEATURES
                ]
                for r in rows
            ],
            dtype=float,
        )

    def baseline(rows, name):
        keys = {
            "total_pnl": "realized_pnl",
            "roi": "roi",
            "win_rate": "win_rate",
            "quant_factor": "lower_bound_log_return",
        }
        if name == "legacy_polyflow":
            # Cannot reconstruct the original open book from closed-position features.
            return None
        if name == "risk_adjusted":
            return [
                r["features"]["mean_return"] / max(0.05, r["features"]["return_dispersion"] or 0.0)
                for r in rows
            ]
        return [r["features"].get(keys[name]) or 0.0 for r in rows]

    histories = defaultdict(list)
    fitted = {}
    for date in dates[2:-1]:
        train = [r for r in snapshots if r["as_of"] < date and r["label_end"] < date]
        validation = [r for r in snapshots if r["as_of"] == date]
        if len(train) < 30 or len(validation) < 10:
            continue
        x, y = matrix(train), np.array([r["target"] for r in train])
        xv, yv = matrix(validation), [r["target"] for r in validation]
        for name in BASELINES:
            pred = baseline(validation, name)
            if pred is not None:
                histories[name].append({"as_of": date, **metrics(pred, yv)})
        for name, estimator in models().items():
            if name == "logistic" and len(set(y > 0)) < 2:
                continue
            pipeline = make_pipeline(
                SimpleImputer(strategy="median", keep_empty_features=True),
                RobustScaler(),
                estimator,
            )
            pipeline.fit(x, (y > 0).astype(int) if name == "logistic" else y)
            pred = pipeline.predict_proba(xv)[:, 1] if name == "logistic" else pipeline.predict(xv)
            histories[name].append({"as_of": date, **metrics(pred, yv)})
            fitted[name] = pipeline
    valid = {
        name: np.mean([f["rank_ic"] for f in folds if f["rank_ic"] is not None])
        for name, folds in histories.items()
        if any(f["rank_ic"] is not None for f in folds)
    }
    if not valid:
        return {**base, "reason": "No evaluable validation IC after chronological purge"}
    # Deterministic ties favor simpler baselines, then regularized linear models.
    preference = BASELINES + [
        "ridge",
        "linear",
        "lasso",
        "elastic_net",
        "logistic",
        "gradient_boosted_trees",
    ]
    winner = sorted(valid, key=lambda k: (-valid[k], preference.index(k)))[0]
    test_date = dates[-1]
    train = [r for r in snapshots if r["label_end"] < test_date]
    test = [r for r in snapshots if r["as_of"] == test_date]
    xt, yt = matrix(test), np.array([r["target"] for r in test])
    details = {}
    if winner in BASELINES:
        prediction = baseline(test, winner)
    else:
        pipeline = make_pipeline(
            SimpleImputer(strategy="median", keep_empty_features=True),
            RobustScaler(),
            models()[winner],
        )
        y = np.array([r["target"] for r in train])
        pipeline.fit(matrix(train), (y > 0).astype(int) if winner == "logistic" else y)
        prediction = (
            pipeline.predict_proba(xt)[:, 1] if winner == "logistic" else pipeline.predict(xt)
        )
        estimator = pipeline[-1]
        if hasattr(estimator, "coef_"):
            details["coefficients"] = np.asarray(estimator.coef_).tolist()
            details["intercept"] = np.asarray(estimator.intercept_).tolist()
        details["normalization_center"] = pipeline[1].center_.tolist()
        details["normalization_scale"] = pipeline[1].scale_.tolist()
        # Test importance is diagnostic only, never feeds selection or retraining.
        if winner != "logistic" and len(test) >= 10:
            importance = permutation_importance(pipeline, xt, yt, n_repeats=5, random_state=0)
            details["test_permutation_importance"] = dict(
                zip(FEATURES, importance.importances_mean.tolist(), strict=True)
            )
    return {
        "status": "evaluated_research_only",
        "validation": dict(histories),
        "selected_model": winner,
        "untouched_test_date": test_date,
        "test": metrics(prediction, yt),
        "artifact": details,
        "models_not_evaluated": {
            "legacy_polyflow": "historical open-position books unavailable",
            "ranking_models": "not justified before baseline persistence",
        },
        "production_promotion": False,
    }


def analyze(capture: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    source = capture / "observations.jsonl"
    observations = [json.loads(line) for line in source.read_text().splitlines()]
    manifest = json.loads((capture / "manifest.json").read_text())
    as_of = utc(manifest["finished_at"])
    grouped = defaultdict(list)
    for row in observations:
        grouped[row["wallet"]].append(row)
    current = [
        {"wallet": wallet, **skill_score(rows, as_of)} for wallet, rows in sorted(grouped.items())
    ]
    snapshots = build_snapshots(observations)
    comparison = compare(snapshots)
    # Descriptive correlations are not predictive IC and are never test statistics.
    matrix = np.array([[r[k] if r[k] is not None else np.nan for k in FEATURES] for r in current])
    correlations = {}
    for a, key in enumerate(FEATURES):
        for b in range(a + 1, len(FEATURES)):
            good = np.isfinite(matrix[:, a]) & np.isfinite(matrix[:, b])
            if sum(good) >= 3:
                correlations[key + " / " + FEATURES[b]] = finite_ic(
                    matrix[good, a], matrix[good, b]
                )
    result = {
        "created_at": as_of.isoformat(),
        "data_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "source_manifest": manifest,
        "model_version": MODEL_VERSION,
        "config": asdict(SkillConfig()),
        "features": FEATURES,
        "target": "posterior mean bounded log return on new closed opportunities over next 90 days",
        "target_limitations": (
            "not cashflow-adjusted portfolio or follower return; closure selection bias"
        ),
        "lookback_days": 180,
        "horizon_days": 90,
        "comparison": comparison,
        "current_eligible_wallets": sum(r["eligible"] for r in current),
        "cleaning_exclusions": sum(r["excluded"] for r in current),
        "cross_sectional_spearman_descriptive_only": correlations,
        "follower_backtest": {
            "status": "unavailable",
            "reason": "No historical book/fee/fill ledger",
        },
        "latency_seconds": {str(d): None for d in [0, 1, 5, 15, 30, 60, 300]},
        "expected_copy_return": None,
        "positive_expected_value_established": False,
    }
    (output / "evaluation.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    (output / "current_wallet_scores.json").write_text(
        json.dumps(current, indent=2, allow_nan=False)
    )
    (output / "snapshots.jsonl").write_text("".join(json.dumps(r) + "\n" for r in snapshots))
    print(
        json.dumps(
            {
                "rows": len(observations),
                "wallets": len(current),
                "current_eligible": result["current_eligible_wallets"],
                "snapshots": len(snapshots),
                "comparison_status": comparison["status"],
                "positive_ev_established": False,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    analyze(args.capture, args.output)
