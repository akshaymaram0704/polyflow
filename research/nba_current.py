"""Frozen historical fit, untouched current-season test, portable inference artifact."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from app.nba.model import FEATURES, features
from research.nba_outcomes import losses, metrics, normalize, predict
from research.overnight import atomic


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def block_interval(games, values):
    days = sorted({g["at"][:10] for g in games})
    sums = np.array(
        [sum(v for g, v in zip(games, values, strict=True) if g["at"][:10] == d) for d in days]
    )
    sizes = np.array([sum(g["at"][:10] == d for g in games) for d in days])
    ix = np.random.default_rng(7).integers(0, len(days), (2000, len(days)))
    return np.quantile(sums[ix].sum(axis=1) / sizes[ix].sum(axis=1), [0.025, 0.975]).tolist()


def fit(history, out):
    train = [g for g in history if g["at"] < "2025-10"]
    prior = [g for g in history if g["at"] < "2026-01-31"]
    rows = features(prior)
    x = np.array([r["x"] for r in rows])
    y = np.array([g["target"] for g in prior])
    n = len(train)
    scaler = StandardScaler().fit(x[:n])
    trials = []
    for c in [0.1, 1, 10]:
        model = LogisticRegression(C=c, random_state=7).fit(scaler.transform(x[:n]), y[:n])
        trials.append(
            dict(
                c=c,
                validation_log_loss=float(
                    losses(y[n:], model.predict_proba(scaler.transform(x[n:]))[:, 1]).mean()
                ),
            )
        )
    chosen = min(trials, key=lambda t: (t["validation_log_loss"], t["c"]))
    x = np.array([r["x"] for r in features(history)])
    y = np.array([g["target"] for g in history])
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(C=chosen["c"], random_state=7).fit(scaler.transform(x), y)
    artifact = dict(
        version="nba-form-v1",
        features=FEATURES,
        coef=model.coef_[0].tolist(),
        intercept=float(model.intercept_[0]),
        mean=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        chosen=chosen,
        trials=trials,
        training_games=len(history),
        training_end=history[-1]["at"],
        baseline_home_rate=float(y.mean()),
        enabled=False,
        frozen_at=datetime.now(UTC).isoformat(),
        protocol_sha256=sha(Path("docs/NBA_EDGE_PROTOCOL.md")),
        trainer_sha256=sha(Path(__file__)),
        feature_sha256=sha(Path("app/nba/model.py")),
    )
    artifact["model_id"] = hashlib.sha256(json.dumps(artifact, sort_keys=True).encode()).hexdigest()
    atomic(out / "model.json", artifact)
    return artifact


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    a.sources.mkdir(parents=True, exist_ok=True)
    history = json.loads(a.history.read_text())
    path = a.out / "model.json"
    artifact = json.loads(path.read_text()) if path.exists() else fit(history, a.out)
    if artifact["feature_sha256"] != sha(Path("app/nba/model.py")) or artifact[
        "trainer_sha256"
    ] != sha(Path(__file__)):
        raise ValueError("Frozen code changed; do not silently rerun the test")
    payloads = []
    receipts = []
    with httpx.Client(timeout=30) as client:
        for month in ["202610", "202611", "202612"]:
            file = a.sources / f"{month}.json"
            receipt = a.sources / f"{month}-receipt.json"
            if not file.exists():
                r = client.get(
                    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
                    params={"dates": month, "limit": 1000},
                )
                r.raise_for_status()
                file.write_bytes(r.content)
                atomic(
                    receipt,
                    dict(
                        url=str(r.url), received_at=datetime.now(UTC).isoformat(), sha256=sha(file)
                    ),
                )
            info = json.loads(receipt.read_text())
            if info["sha256"] != sha(file):
                raise ValueError("Source checksum mismatch")
            payload = json.loads(file.read_text())
            if len(payload.get("events", [])) >= 1000:
                raise ValueError("Truncated source")
            payloads.append(payload)
            receipts.append(info)
    current, rejected = normalize(payloads)
    # Dec 2 games are not part of this frozen test; tonight is prospective.
    current = [g for g in current if g["at"] < "2026-12-02"]
    combined = history + current
    rows = features(combined)[len(history) :]
    from app.nba.model import probability

    prob = np.array([probability(artifact, r["x"]) for r in rows])
    y = np.array([g["target"] for g in current])
    elo = predict(combined, 10, 50)[len(history) :]
    home = np.full(len(y), artifact["baseline_home_rate"])
    result = dict(
        status="CURRENT SEASON RESEARCH ONLY",
        model_id=artifact["model_id"],
        season="2026-27",
        test_start=current[0]["at"],
        test_end=current[-1]["at"],
        challenger=metrics(y, prob),
        fixed_elo=metrics(y, elo),
        home_rate=metrics(y, home),
        log_loss_improvement_vs_elo=float((losses(y, elo) - losses(y, prob)).mean()),
        date_block_interval=block_interval(current, losses(y, elo) - losses(y, prob)),
        production_promotion=False,
        profitability=None,
        limitations=[
            "Result availability assumes tipoff + 48h; "
            "retrospective schedule/results can contain revisions.",
            "Injuries and lineups are not learned features.",
            "Historical test has no contemporaneous executable market odds/fees.",
            "Date blocks do not remove serial/team dependence.",
        ],
        sources=receipts,
        rejected=rejected,
    )
    atomic(a.out / "evaluation.json", result)
    atomic(a.out / "history.json", history)
    atomic(a.out / "current-games.json", current)
    print(
        json.dumps({k: v for k, v in result.items() if k not in ["sources", "rejected"]}, indent=2)
    )


if __name__ == "__main__":
    main()
