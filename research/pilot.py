"""Train a real, limited-universe price-forecast pilot; never promote it to trading.

This experiment tests later times in observed markets. It does not replace the
strict unseen-condition/economic validation in research.alpha.
"""

import argparse
import asyncio
import hashlib
import json
import sqlite3
import subprocess
from bisect import bisect_left
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from app.alpha.models import FEATURES, feature_vector
from app.db.alpha import ModelArtifact
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.scoring.skill import utc


def examples(database, category="Sports", horizon=5):
    c = sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("BEGIN")
    samples = []
    counts = dict.fromkeys(
        (
            "total_samples",
            "other_category",
            "unverified_source",
            "source_age_rejected",
            "overlapping_horizons",
            "no_future_quote",
            "late_future_quote",
            "connection_changes",
        ),
        0,
    )
    for row in c.execute("SELECT * FROM alpha_samples ORDER BY persisted_at, id"):
        counts["total_samples"] += 1
        s = dict(row)
        if s["category"].lower() != category.lower():
            counts["other_category"] += 1
            continue
        s["features"] = json.loads(s["features"])
        if s["features"].get("source") != "polymarket_market_websocket":
            counts["unverified_source"] += 1
            continue
        if not 0 <= (utc(s["persisted_at"]) - utc(s["source_at"])).total_seconds() <= 2:
            counts["source_age_rejected"] += 1
            continue
        samples.append(s)
    c.close()
    assets = defaultdict(list)
    for s in samples:
        assets[s["asset"]].append(s)
    times = {a: [utc(s["persisted_at"]) for s in rows] for a, rows in assets.items()}
    last_market, rows = {}, []
    for s in samples:
        at = utc(s["persisted_at"])
        if at < last_market.get(s["market"], at):
            counts["overlapping_horizons"] += 1
            continue
        target = at + timedelta(seconds=horizon)
        i = bisect_left(times[s["asset"]], target)
        future = assets[s["asset"]][i] if i < len(assets[s["asset"]]) else None
        if future is None:
            counts["no_future_quote"] += 1
            continue
        if utc(future["persisted_at"]) > target + timedelta(seconds=1):
            counts["late_future_quote"] += 1
            continue
        if future["connection"] != s["connection"]:
            counts["connection_changes"] += 1
            continue
        last_market[s["market"]] = utc(future["persisted_at"])
        rows.append(
            dict(
                id=s["id"],
                future_sample_id=future["id"],
                market=s["market"],
                asset=s["asset"],
                at=at.isoformat(),
                known_at=utc(future["persisted_at"]).isoformat(),
                features=feature_vector(SimpleNamespace(**s), {"pressure": None}),
                target=future["midpoint"] - s["midpoint"],
                source="RECORDED_MICROSTRUCTURE",
            )
        )
    return rows, {
        **counts,
        "samples_examined": len(samples),
        "uncovered_targets": sum(
            counts[k] for k in ("no_future_quote", "late_future_quote", "connection_changes")
        ),
        "examples": len(rows),
    }


def partition(rows, horizon=5):
    """Feature-time boundaries are shared by selection and final evaluation."""
    if any(r.get("source") != "RECORDED_MICROSTRUCTURE" for r in rows):
        raise ValueError("Pilot requires recorded microstructure evidence")
    if any(utc(r["known_at"]) < utc(r["at"]) + timedelta(seconds=horizon) for r in rows):
        raise ValueError("Label must be observed after its full horizon")
    if any(utc(a["at"]) > utc(b["at"]) for a, b in zip(rows, rows[1:], strict=False)):
        raise ValueError("Rows must be in chronological order")
    if not rows:
        return [[], [], []]
    a, b = int(len(rows) * 0.6), int(len(rows) * 0.8)
    return [
        [r for r in rows[:a] if utc(r["known_at"]) < utc(rows[a]["at"])],
        [r for r in rows[a:b] if utc(r["known_at"]) < utc(rows[b]["at"])],
        rows[b:],
    ]


def train(rows, category="Sports", horizon=5, alpha=10):
    import numpy as np
    from sklearn.linear_model import Ridge
    from sklearn.preprocessing import StandardScaler

    groups = partition(rows, horizon)
    if alpha not in (1, 10, 100):
        raise ValueError("Alpha must be a pre-registered candidate")
    result = dict(
        status="INSUFFICIENT DATA",
        observations=len(rows),
        markets=len({r["market"] for r in rows}),
        artifact=None,
    )
    if len(rows) < 120 or result["markets"] < 3:
        return {**result, "reason": "Pilot requires 120 nonoverlapping observations and 3 markets"}
    if min(map(len, groups)) < 20:
        return {**result, "reason": "Insufficient observations after chronological label purge"}

    def matrix(group):
        return np.array([[np.nan if v is None else v for v in r["features"]] for r in group])

    xx = matrix(groups[0])
    impute = np.array(
        [
            np.median(xx[np.isfinite(xx[:, i]), i]) if np.isfinite(xx[:, i]).any() else 0
            for i in range(len(FEATURES))
        ]
    )

    def fill(x):
        return np.where(np.isfinite(x), x, impute)

    scaler = StandardScaler().fit(fill(xx))
    y = np.array([r["target"] for r in groups[0]])
    model = Ridge(alpha=alpha).fit(scaler.transform(fill(xx)), y)
    evidence, points = {}, []
    validation_errors = None
    for name, group in zip(("train", "validation", "test"), groups, strict=True):
        target = np.array([r["target"] for r in group])
        predicted = model.predict(scaler.transform(fill(matrix(group))))
        if name == "validation":
            validation_errors = np.abs(predicted - target)
        variable = np.std(predicted) > 1e-12 and np.std(target) > 1e-12
        evidence[name] = dict(
            observations=len(group),
            nonzero_moves=int(np.count_nonzero(np.abs(target) > 1e-12)),
            markets=len({r["market"] for r in group}),
            start=group[0]["at"],
            end=group[-1]["at"],
            rmse=float(np.sqrt(np.mean((predicted - target) ** 2))),
            zero_move_rmse=float(np.sqrt(np.mean(target**2))),
            mean_baseline_rmse=float(np.sqrt(np.mean((y.mean() - target) ** 2))),
            mae=float(np.mean(np.abs(predicted - target))),
            bias=float(np.mean(predicted - target)),
            information_coefficient=float(np.corrcoef(predicted, target)[0, 1])
            if variable
            else None,
            directional_accuracy=float(np.mean(np.sign(predicted) == np.sign(target))),
            net_return=None,
            economics="NOT VALIDATED; price labels are not fills",
        )
        if name == "test":
            points = [
                dict(at=r["at"], actual=float(t), predicted=float(p))
                for r, t, p in zip(group, target, predicted, strict=True)
            ]
    artifact = dict(
        kind="ridge",
        features=list(FEATURES),
        impute=impute.tolist(),
        center=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        coef=model.coef_.tolist(),
        intercept=float(model.intercept_),
        min=fill(xx).min(axis=0).tolist(),
        max=fill(xx).max(axis=0).tolist(),
        uncertainty_penalty=float(np.quantile(validation_errors, 0.95)),
        outcomes_known_through=max(r["known_at"] for r in rows),
        validation=evidence["validation"],
        evaluation=evidence,
        test_points=points[-100:],
        category=category,
        horizon=horizon,
        market_ids=sorted({r["market"] for r in rows}),
        status="RESEARCH PILOT",
        enabled=False,
        hyperparameters={"alpha": alpha},
        trained_at=utcnow().isoformat(),
        purpose="Within-universe future-price experiment; not terminal fair value or trade advice",
        limitations=[
            "Few markets; no unseen-market validation",
            "Serial/event dependence remains",
            "No economic or portfolio validation",
            "Smart-money feature unavailable in this dataset",
            "No automatic trading or promotion",
        ],
    )
    return {
        **result,
        "status": "TRAINED RESEARCH PILOT",
        "evaluation": evidence,
        "artifact": artifact,
        "profitability": "INSUFFICIENT EVIDENCE",
    }


async def register(artifact):
    if artifact.get("status") != "RESEARCH PILOT" or artifact.get("enabled") is not False:
        raise ValueError("Pilot registration cannot enable or validate a model")
    key = hashlib.sha256(json.dumps(artifact, sort_keys=True).encode()).hexdigest()
    async with SessionLocal() as s:
        if await s.get(ModelArtifact, key) is None:
            s.add(
                ModelArtifact(
                    id=key,
                    name="markout_pilot",
                    category=artifact["category"],
                    horizon=artifact["horizon"],
                    status="RESEARCH PILOT",
                    enabled=False,
                    artifact=artifact,
                )
            )
            await s.commit()
    return key


def run(database, output, category="Sports", horizon=5):
    rows, coverage = examples(database, category, horizon)
    result = train(rows, category, horizon)
    result["coverage"] = coverage
    result["source_commit"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True
    ).strip()
    result["source_dirty"] = bool(
        subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
    )
    result["trainer_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    raw = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    result["dataset_sha256"] = hashlib.sha256(raw.encode()).hexdigest()
    (output / "dataset.jsonl").write_text(raw)
    (output / "evaluation.json").write_text(json.dumps(result, indent=2, allow_nan=False))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--category", default="Sports")
    parser.add_argument("--horizon", type=int, default=5)
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    result = run(args.database, args.output, args.category, args.horizon)
    if args.register and result.get("artifact"):
        result["model_id"] = asyncio.run(register(result["artifact"]))
        (Path(args.output) / "evaluation.json").write_text(
            json.dumps(result, indent=2, allow_nan=False)
        )
    print(json.dumps({k: v for k, v in result.items() if k != "artifact"}, indent=2))
