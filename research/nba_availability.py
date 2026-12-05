"""Fixed, paired availability experiment. Retrospective evidence, never auto-promotion."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from app.nba.availability_model import FEATURES as AVAILABILITY_FEATURES
from app.nba.availability_model import snapshot, vector
from app.nba.model import FEATURES, features, probability, timestamp
from app.nba.sources import ALIASES, digest
from research.nba_current import block_interval, sha
from research.nba_outcomes import losses, metrics
from research.overnight import atomic


def read(root, name):
    paths = sorted(str(p) for p in root.glob(name + "-*.parquet"))
    if not paths:
        raise ValueError("Missing dataset: " + name)
    conn = duckdb.connect()
    conn.execute("SET TimeZone='UTC'")
    result = conn.execute("select * from read_parquet(?)", [paths])
    names = [c[0] for c in result.description]
    rows = [dict(zip(names, row, strict=True)) for row in result.fetchall()]
    conn.close()
    return rows


def dataset(root):
    receipts = []
    for path in sorted(root.glob("*.parquet")):
        receipt = json.loads(path.with_name(path.stem + "-receipt.json").read_text())
        if sha(path) != receipt["sha256"]:
            raise ValueError("Archive checksum mismatch: " + path.name)
        receipts.append(receipt)
    crosswalk = {}
    inverse = {v.upper(): str(k) for k, v in ALIASES.items()}
    for t in read(root, "team_seasons"):
        if t["is_nba"]:
            crosswalk[t["team_id"]] = inverse[t["nba_abbrev"]]
    schedule = {}
    for g in read(root, "schedule"):
        if (
            g["game_type"] == "regular_season"
            and g["neutral_site"] is False
            and g["home_team_id"] in crosswalk
            and g["away_team_id"] in crosswalk
            and g["start_time"] is not None
        ):
            schedule[g["game_id"]] = dict(
                id=g["game_id"],
                at=g["start_time"].isoformat(),
                home=crosswalk[g["home_team_id"]],
                away=crosswalk[g["away_team_id"]],
                day=g["game_date"].isoformat(),
            )
    scores = defaultdict(dict)
    for g in read(root, "team_game_logs"):
        scores[g["game_id"]]["home" if g["home"] else "away"] = g["pts"]
    reports = defaultdict(list)
    for r in read(root, "injury_report"):
        reports[r["game_id"]].append(
            {**r, "team_id": crosswalk[r["team_id"]], "report_time": r["report_time"].isoformat()}
        )
    histories = defaultdict(list)
    for p in read(root, "player_game_logs"):
        if p["game_id"] in schedule and p["min"] is not None and p["min"] > 0:
            histories[p["player_id"]].append(
                dict(
                    at=schedule[p["game_id"]]["at"],
                    team=crosswalk[p["team_id"]],
                    minutes=float(p["min"]),
                    points=float(p["pts"]),
                )
            )
    names = {p["player_id"]: p["name"] for p in read(root, "player_seasons")}
    return schedule, scores, reports, histories, names, receipts


def build(root, cohort):
    schedule, scores, reports, histories, names, receipts = dataset(root)
    lookup = defaultdict(list)
    for g in schedule.values():
        lookup[(g["day"], g["home"], g["away"])].append(g)
    xs = {r["id"]: r["x"] for r in features(cohort)}
    rows, excluded = [], Counter()
    for g in cohort:
        at = timestamp(g["at"])
        key = (at.astimezone(ZoneInfo("America/New_York")).date().isoformat(), g["home"], g["away"])
        matches = lookup.get(key, [])
        if len(matches) != 1 or abs((timestamp(matches[0]["at"]) - at).total_seconds()) > 60:
            excluded["identity_or_tipoff"] += 1
            continue
        nba = matches[0]
        if scores[nba["id"]] != {"home": g["home_score"], "away": g["away_score"]}:
            excluded["score_mismatch"] += 1
            continue
        cutoff = at - timedelta(minutes=30)
        selected = snapshot(reports[nba["id"]], g, cutoff)
        if selected is None:
            excluded["no_complete_pregame_snapshot"] += 1
            continue
        rows.append(
            dict(
                game=g,
                nba_id=nba["id"],
                cutoff=cutoff.isoformat(),
                report_time=selected["home"][0]["report_time"],
                x=xs[g["id"]] + vector(selected, histories, cutoff),
            )
        )
    return rows, dict(excluded), histories, names, receipts


def fit(rows, dimensions):
    train = [r for r in rows if r["game"]["at"] < "2025-10"]
    validation = [r for r in rows if "2025-10" <= r["game"]["at"] < "2026-01-31"]
    if min(len(train), len(validation)) < 100:
        raise ValueError("Insufficient chronological training/validation coverage")
    x = np.array([r["x"][:dimensions] for r in train])
    y = np.array([r["game"]["target"] for r in train])
    scaler = StandardScaler().fit(x)
    vx = scaler.transform([r["x"][:dimensions] for r in validation])
    vy = np.array([r["game"]["target"] for r in validation])
    trials = []
    for c in [0.1, 1, 10]:
        model = LogisticRegression(C=c, random_state=7).fit(scaler.transform(x), y)
        trials.append(
            dict(c=c, validation_log_loss=float(losses(vy, model.predict_proba(vx)[:, 1]).mean()))
        )
    chosen = min(trials, key=lambda t: (t["validation_log_loss"], t["c"]))
    x = np.array([r["x"][:dimensions] for r in rows])
    y = np.array([r["game"]["target"] for r in rows])
    scaler = StandardScaler().fit(x)
    model = LogisticRegression(C=chosen["c"], random_state=7).fit(scaler.transform(x), y)
    artifact = dict(
        version="nba-availability-v1" if dimensions > 3 else "nba-paired-form-v1",
        features=(FEATURES + AVAILABILITY_FEATURES)[:dimensions],
        coef=model.coef_[0].tolist(),
        intercept=float(model.intercept_[0]),
        mean=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        trials=trials,
        chosen=chosen,
        training_games=len(rows),
        validation_games=len(validation),
        training_end=rows[-1]["game"]["at"],
        enabled=False,
        frozen_at=datetime.now(UTC).isoformat(),
        protocol_sha256=sha(Path("docs/NBA_AVAILABILITY_PROTOCOL.md")),
        trainer_sha256=sha(Path(__file__)),
        feature_sha256=sha(Path("app/nba/availability_model.py")),
    )
    artifact["model_id"] = digest(artifact)
    return artifact


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--roles-out", type=Path, required=True)
    args = p.parse_args()
    if (args.out / "evaluation.json").exists():
        raise ValueError("Frozen evaluation exists; do not silently rerun or tune this test")
    history = json.loads(Path("app/nba/data/history.json").read_text())
    current = json.loads(
        Path("research/results/nba-current-20261202/current-games.json").read_text()
    )
    rows, exclusions, histories, names, receipts = build(args.sources, history + current)
    train = [r for r in rows if r["game"]["at"] < "2026-10"]
    test = [r for r in rows if r["game"]["at"] >= "2026-10"]
    base, candidate = fit(train, 3), fit(train, 9)
    args.out.mkdir(parents=True, exist_ok=True)
    atomic(args.out / "baseline.json", base)
    atomic(args.out / "model.json", candidate)  # Freeze before computing test metrics.
    y = np.array([r["game"]["target"] for r in test])
    bp = np.array([probability(base, r["x"][:3]) for r in test])
    cp = np.array([probability(candidate, r["x"]) for r in test])
    improvement = losses(y, bp) - losses(y, cp)
    result = dict(
        status="EXPLORATORY — REUSED CURRENT-SEASON OUTCOMES",
        model_id=candidate["model_id"],
        paired_baseline=metrics(y, bp),
        challenger=metrics(y, cp),
        log_loss_improvement=float(improvement.mean()),
        date_block_interval=block_interval([r["game"] for r in test], improvement),
        training_games=len(train),
        eligible_test_games=len(test),
        total_test_games=len(current),
        exclusions=exclusions,
        production_promotion=False,
        profitability=None,
        limitations=[
            "Archive is retrospective and may contain revisions or omitted players.",
            "Both teams must have reported players; coverage is a selected subset.",
            "Current-season outcomes have already been examined; this is not an untouched test.",
            "Associations are not causal injury effects; "
            "confirmed lineups are not training features.",
            "Historical executable Polymarket prices and fees are unavailable.",
        ],
        sources=receipts,
    )
    atomic(args.out / "evaluation.json", result)
    atomic(
        args.out / "predictions.json",
        [
            dict(
                game=r["game"],
                report_time=r["report_time"],
                baseline=float(b),
                challenger=float(c),
                x=r["x"],
            )
            for r, b, c in zip(test, bp, cp, strict=True)
        ],
    )
    now = datetime.now(UTC)
    recent = {
        pid: sorted(
            [r for r in rs if now - timedelta(days=365) <= timestamp(r["at"]) < now],
            key=lambda r: r["at"],
        )[-30:]
        for pid, rs in histories.items()
    }
    atomic(
        args.roles_out,
        dict(
            generated_at=now.isoformat(),
            names=names,
            histories=recent,
            sources=receipts,
            source_latest_game=max(r["at"] for rs in recent.values() for r in rs),
        ),
    )
    for file in [
        Path(__file__),
        Path("app/nba/availability_model.py"),
        Path("docs/NBA_AVAILABILITY_PROTOCOL.md"),
    ]:
        (args.out / ("frozen-" + file.name + ".txt")).write_bytes(file.read_bytes())
    print(json.dumps({k: v for k, v in result.items() if k != "sources"}, indent=2))


if __name__ == "__main__":
    main()
