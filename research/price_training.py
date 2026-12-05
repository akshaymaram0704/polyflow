"""Frozen-validation selection for a research-only future sports price pilot."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.alpha.models import portable_predict
from research.overnight import atomic
from research.pilot import examples, partition, train

ALPHAS = (1, 10, 100)


def rmse(pred, target):
    return float(np.sqrt(np.mean((np.asarray(pred) - np.asarray(target)) ** 2)))


def benchmark(rows, out, category="Sports", horizon=5, coverage=None):
    out.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    fingerprint = hashlib.sha256(payload.encode()).hexdigest()
    protocol = Path(__file__).resolve().parent.parent / "docs/PRICE_PILOT_PROTOCOL.md"
    protocol_sha = hashlib.sha256(protocol.read_bytes()).hexdigest()
    trainer_sha = hashlib.sha256(
        Path(__file__).read_bytes() + Path(__file__).with_name("pilot.py").read_bytes()
    ).hexdigest()
    frozen = out / "frozen-candidate.json"
    if frozen.exists():
        previous = json.loads(frozen.read_text())
        identity = {
            "dataset_sha256": fingerprint,
            "protocol_sha256": protocol_sha,
            "trainer_sha256": trainer_sha,
            "category": category,
            "horizon": horizon,
        }
        if any(previous.get(k) != v for k, v in identity.items()):
            raise ValueError("Frozen holdout belongs to a different dataset or protocol")
        if (out / "evaluation.json").exists():
            return json.loads((out / "evaluation.json").read_text())
        # A crash after freezing must reuse the saved candidate, never retune.
    groups = partition(rows, horizon)
    train_rows, validation, holdout = groups
    if len(rows) < 120 or len({r["market"] for r in rows}) < 3 or min(map(len, groups)) < 20:
        result = {
            "status": "INSUFFICIENT DATA",
            "observations": len(rows),
            "split_rows": list(map(len, groups)),
            "artifact": None,
            "reason": "Need 120 examples, three markets and 20 rows per purged split",
            "dataset_sha256": fingerprint,
        }
        atomic(out / "evaluation.json", result)
        return result
    (out / "dataset.jsonl").write_text(payload)
    if not frozen.exists():

        def matrix(group):
            return np.asarray([[np.nan if v is None else v for v in r["features"]] for r in group])

        y = np.asarray([r["target"] for r in train_rows])
        target = [r["target"] for r in validation]
        results = {}
        for alpha in ALPHAS:
            model = make_pipeline(
                SimpleImputer(strategy="median", keep_empty_features=True),
                StandardScaler(),
                Ridge(alpha=alpha),
            )
            start = time.perf_counter()
            model.fit(matrix(train_rows), y)
            fit_ms = (time.perf_counter() - start) * 1000
            start = time.perf_counter()
            pred = model.predict(matrix(validation))
            results[str(alpha)] = {
                "rmse": rmse(pred, target),
                "fit_ms": fit_ms,
                "inference_ms": (time.perf_counter() - start) * 1000,
            }
        chosen = min(ALPHAS, key=lambda a: (results[str(a)]["rmse"], a))
        atomic(
            frozen,
            {
                "alpha": chosen,
                "dataset_sha256": fingerprint,
                "protocol_sha256": protocol_sha,
                "trainer_sha256": trainer_sha,
                "category": category,
                "horizon": horizon,
                "validation_candidates": results,
                "validation_baselines": {
                    "zero": rmse(np.zeros(len(target)), target),
                    "train_mean": rmse(np.full(len(target), y.mean()), target),
                },
                "test_start": holdout[0]["at"],
                "training_labels_end": max(r["known_at"] for r in train_rows),
                "validation_labels_end": max(r["known_at"] for r in validation),
            },
        )
    freeze = json.loads(frozen.read_text())
    # No held-out target has contributed to model selection above this boundary.
    result = train(rows, category, horizon, alpha=freeze["alpha"])
    baseline = result if freeze["alpha"] == 10 else train(rows, category, horizon, alpha=10)
    artifact = result["artifact"]
    start = time.perf_counter()
    predictions = [portable_predict(artifact, r["features"]) for r in holdout]
    inference_ms = (time.perf_counter() - start) * 1000
    actual = np.asarray([r["target"] for r in holdout])
    predicted = np.asarray(predictions)
    markets = sorted({r["market"] for r in holdout})
    per_market = {}
    for market in markets:
        ids = [i for i, r in enumerate(holdout) if r["market"] == market]
        per_market[market] = {
            "observations": len(ids),
            "rmse": rmse(predicted[ids], actual[ids]),
            "zero_move_rmse": rmse(np.zeros(len(ids)), actual[ids]),
        }
    interval = {"status": "insufficient_independent_markets", "markets": len(markets)}
    if len(markets) >= 10:
        # Market blocks, not IID ticks. Shared events/time shocks remain a limitation.
        improvement = np.array([v["zero_move_rmse"] - v["rmse"] for v in per_market.values()])
        rng = np.random.default_rng(7)
        means = improvement[rng.integers(0, len(markets), size=(1000, len(markets)))].mean(axis=1)
        interval = {
            "status": "descriptive_market_block_bootstrap",
            "markets": len(markets),
            "lower": float(np.quantile(means, 0.025)),
            "upper": float(np.quantile(means, 0.975)),
            "limitation": "Related sports contracts and shared time shocks remain dependent.",
        }
    diagnostics = {
        "selected_alpha": freeze["alpha"],
        "validation_candidates": freeze["validation_candidates"],
        "current_alpha10_test": baseline["evaluation"]["test"],
        "nonzero_test_moves": int(np.count_nonzero(np.abs(actual) > 1e-12)),
        "per_market_test": per_market,
        "uncertainty": interval,
        "shared_train_test_markets": len({r["market"] for r in train_rows} & set(markets)),
        "inference_ms": inference_ms,
        "inference_rows": len(holdout),
        "per_row_inference_us": inference_ms * 1000 / len(holdout),
        "production_promotion": False,
    }
    result.update(
        comparison=diagnostics,
        dataset_sha256=fingerprint,
        protocol_sha256=protocol_sha,
        freeze_sha256=hashlib.sha256(frozen.read_bytes()).hexdigest(),
        data_coverage=coverage or {},
    )
    artifact["comparison"] = diagnostics
    artifact["dataset_sha256"] = fingerprint
    artifact["protocol_sha256"] = protocol_sha
    artifact["data_coverage"] = coverage or {}
    atomic(out / "evaluation.json", result)
    atomic(out / "model.json", artifact)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--database", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    rows, coverage = examples(a.database)
    result = benchmark(rows, a.out, coverage=coverage)
    atomic(
        a.out / "provenance.json",
        {
            "coverage": coverage,
            "source_commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            "trainer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "working_tree_dirty": bool(
                subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
            ),
        },
    )
    print(json.dumps({k: v for k, v in result.items() if k != "artifact"}, indent=2), flush=True)


if __name__ == "__main__":
    main()
