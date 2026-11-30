"""Pre-registered chronological ranking comparison with explicit availability gates."""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

import numpy as np
from scipy.stats import spearmanr
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.scoring.skill import SkillConfig, skill_score, utc
from research.evaluate import FEATURES
from research.overnight import atomic

K = 40
CANDIDATES = (
    "current_nig90",
    "simple_roi",
    "recency30",
    "recency180",
    "ridge1",
    "ridge10",
    "ridge100",
)


def normalized_rows(rows):
    """Keep the first observation time of each identical cumulative revision."""
    unique = {}
    duplicates = invalid = 0
    for r in sorted(rows, key=lambda x: x.get("known_at", "")):
        try:
            if not all(math.isfinite(float(r[k])) for k in ("cost", "pnl")) or r["cost"] <= 0:
                raise ValueError("invalid economics")
            if utc(r["event_at"]) > utc(r["known_at"]):
                raise ValueError("event after receipt")
            key = tuple(
                r[k] for k in ("wallet", "asset", "condition_id", "event_at", "cost", "pnl")
            )
            if key in unique:
                duplicates += 1
            else:
                unique[key] = r
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid += 1
    return list(unique.values()), {
        "duplicate_revisions_removed": duplicates,
        "invalid_rows": invalid,
    }


def cohorts(rows):
    if not rows:
        return []
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["wallet"]].append(row)
    cut = min(utc(r["event_at"]) for r in rows).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) + timedelta(days=180)
    last = max(utc(r["known_at"]) for r in rows)
    output = []
    while cut + timedelta(days=90) <= last:
        end = cut + timedelta(days=90)
        for wallet, records in sorted(grouped.items()):
            historical = [
                r for r in records if utc(r["known_at"]) <= cut and utc(r["event_at"]) <= cut
            ]
            feature_rows = [
                r for r in historical if utc(r["event_at"]) >= cut - timedelta(days=180)
            ]
            feature = skill_score(feature_rows, cut)
            if not feature["eligible"]:
                continue
            previous_markets = {r["condition_id"] for r in historical}
            future = {}
            for r in records:
                if (
                    cut < utc(r["event_at"]) <= end
                    and utc(r["known_at"]) <= end
                    and r["condition_id"] not in previous_markets
                ):
                    key = (r["condition_id"], r["asset"])
                    prior = future.get(key)
                    if prior is None or utc(r["known_at"]) > utc(prior["known_at"]):
                        future[key] = r
            market_values = defaultdict(lambda: [0.0, 0.0])
            for r in future.values():
                market_values[r["condition_id"]][0] += r["cost"]
                market_values[r["condition_id"]][1] += r["pnl"]
            targets = [
                max(math.log(0.1), min(math.log(4), math.log(max(1e-6, 1 + pnl / cost))))
                for cost, pnl in market_values.values()
                if cost >= 10
            ]
            if len(targets) < 5:
                continue
            output.append(
                {
                    "wallet": wallet,
                    "as_of": cut.isoformat(),
                    "label_end": end.isoformat(),
                    "target": float(np.mean(targets)),
                    "features": feature,
                    "feature_markets": sorted(previous_markets),
                    "target_markets": sorted(market_values),
                    "recency30": skill_score(
                        feature_rows, cut, replace(SkillConfig(), half_life_days=30)
                    )["lower_bound_log_return"],
                    "recency180": skill_score(
                        feature_rows, cut, replace(SkillConfig(), half_life_days=180)
                    )["lower_bound_log_return"],
                }
            )
        cut += timedelta(days=90)
    return output


def metrics(prediction, target, k=K):
    p = np.asarray(prediction)
    y = np.asarray(target)
    if len(y) < k:
        return {"status": "insufficient_top_k_coverage", "n": len(y), "k": k, "ndcg": None}
    order = np.argsort(-p, kind="stable")[:k]
    ideal = np.argsort(-y, kind="stable")[:k]
    discount = 1 / np.log2(np.arange(k) + 2)
    gains = np.exp(np.clip(y, math.log(0.1), math.log(4)))
    ic = float(spearmanr(p, y).statistic) if len(set(p)) > 1 and len(set(y)) > 1 else None
    return {
        "status": "evaluated",
        "n": len(y),
        "k": k,
        "ndcg": float(np.sum(gains[order] * discount) / np.sum(gains[ideal] * discount)),
        "rank_ic": ic,
        "top_k_mean_target": float(np.mean(y[order])),
        "top_k_positive_fraction": float(np.mean(y[order] > 0)),
    }


def predictions(name, train, test):
    if name == "simple_roi":
        return [r["features"]["roi"] for r in test]
    if name == "current_nig90":
        return [r["features"]["lower_bound_log_return"] for r in test]
    if name.startswith("recency"):
        return [r[name] for r in test]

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

    pipeline = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        Ridge(alpha=float(name[5:])),
    )
    pipeline.fit(matrix(train), [r["target"] for r in train])
    return pipeline.predict(matrix(test)).tolist()


def compare(snapshots, out):
    out.mkdir(parents=True, exist_ok=True)
    dates = sorted({r["as_of"] for r in snapshots})
    result = {
        "status": "insufficient_data",
        "primary_metric": "NDCG@40",
        "k": K,
        "snapshot_rows": len(snapshots),
        "dates": dates,
        "production_promotion": False,
        "selected_algorithm": "current_nig90",
        "models": {name: {"status": "not_evaluated"} for name in CANDIDATES},
        "final_holdout": None,
    }
    if len(dates) < 5:
        result["reason"] = (
            "Need at least five matured nonoverlapping cohorts with point-in-time features."
        )
        return result
    validation = defaultdict(list)
    failures = []
    for date in dates[2:-1]:
        train = [r for r in snapshots if r["label_end"] < date]
        test = [r for r in snapshots if r["as_of"] == date]
        if len(train) < 80 or len(test) < K:
            continue
        train_markets = {m for r in train for m in r["target_markets"]}
        test_markets = {m for r in test for m in r["target_markets"]}
        for name in CANDIDATES:
            try:
                start = time.perf_counter()
                pred = predictions(name, train, test)
                validation[name].append(
                    {
                        "as_of": date,
                        "training_rows": len(train),
                        "train_label_max": max(r["label_end"] for r in train),
                        "shared_target_markets": len(train_markets & test_markets),
                        "fit_and_score_ms": (time.perf_counter() - start) * 1000,
                        **metrics(pred, [r["target"] for r in test]),
                    }
                )
            except Exception as exc:
                failures.append({"candidate": name, "as_of": date, "error": str(exc)[:300]})
    eligible = {
        name: float(np.mean([f["ndcg"] for f in folds]))
        for name, folds in validation.items()
        if len(folds) == len(dates[2:-1])
    }
    result.update(validation=dict(validation), failures=failures)
    if not eligible:
        result["reason"] = "Insufficient top-40 or training coverage after chronological purge."
        return result
    winner = min(eligible, key=lambda n: (-eligible[n], CANDIDATES.index(n)))
    test_date = dates[-1]
    train = [r for r in snapshots if r["label_end"] < test_date]
    holdout = [r for r in snapshots if r["as_of"] == test_date]
    freeze = {
        "candidate": winner,
        "settings": {"alpha": float(winner[5:])} if winner.startswith("ridge") else {},
        "validation_mean_ndcg": eligible,
        "holdout_date": test_date,
        "training_labels_end": max(r["label_end"] for r in train),
        "protocol_sha256": hashlib.sha256(
            open("docs/OVERNIGHT_PROTOCOL.md", "rb").read()
        ).hexdigest(),
    }
    frozen = out / "frozen-candidate.json"
    if frozen.exists():
        if json.loads(frozen.read_text()) != freeze:
            raise ValueError("Refusing to change a frozen holdout candidate")
        if (out / "final-holdout.json").exists():
            return json.loads((out / "final-holdout.json").read_text())
    atomic(frozen, freeze)  # Freeze on disk before looking at held-out targets.
    held = {}
    strata = {}
    for name in dict.fromkeys(["current_nig90", "simple_roi", winner]):
        start = time.perf_counter()
        pred = predictions(name, train, holdout)
        held[name] = {
            **metrics(pred, [r["target"] for r in holdout]),
            "fit_and_score_ms": (time.perf_counter() - start) * 1000,
        }
        strata[name] = {}
        for label, lo, hi in [("20-49", 20, 50), ("50-199", 50, 200), ("200+", 200, float("inf"))]:
            ids = [i for i, r in enumerate(holdout) if lo <= r["features"]["markets"] < hi]
            strata[name][label] = metrics(
                [pred[i] for i in ids], [holdout[i]["target"] for i in ids]
            )
    shared = {m for r in train for m in r["target_markets"]} & {
        m for r in holdout for m in r["target_markets"]
    }
    result.update(
        status="evaluated_research_only",
        validation_winner=winner,
        final_holdout={
            "as_of": test_date,
            "models": held,
            "activity_strata": strata,
            "shared_target_markets": len(shared),
        },
        reason=(
            "Keep current ranker: a single final time cohort does not establish "
            "a positive independent time-block confidence bound. No automatic promotion."
        ),
    )
    # Sensitivity is reported separately; never substitute it for the frozen comparison.
    disjoint = [r for r in holdout if not (set(r["target_markets"]) & shared)]
    result["market_disjoint_sensitivity"] = (
        {
            name: metrics(predictions(name, train, disjoint), [r["target"] for r in disjoint])
            for name in dict.fromkeys(["current_nig90", "simple_roi", winner])
        }
        if disjoint
        else {"status": "no_disjoint_holdout_rows"}
    )
    atomic(out / "final-holdout.json", result)
    return result
