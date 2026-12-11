"""Reproducible, disabled NBA outcome baseline; never a live trade recommendation."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np

from research.overnight import atomic

ENDPOINT = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
CANDIDATES = [(k, home) for k in (10, 20, 40) for home in (0, 50, 100)]
# ESPN's NBA teams endpoint verified these 30 franchise IDs on 2026-12-02.
# The scoreboard also labels All-Star exhibitions season.type=2.
NBA_TEAM_IDS = {str(i) for i in range(1, 31)}


def months():
    return [
        f"{year}{month:02d}"
        for year in (2024, 2025, 2026)
        for month in range(1, 13)
        if "202410" <= f"{year}{month:02d}" <= "202604"
    ]


def collect(out):
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / "sources.json"
    sources = json.loads(manifest.read_text()) if manifest.exists() else {}
    with httpx.Client(timeout=30) as client:
        for month in months():
            path = out / f"{month}.json"
            if month in sources and path.exists():
                if hashlib.sha256(path.read_bytes()).hexdigest() != sources[month]["sha256"]:
                    raise ValueError("Saved source hash changed")
                continue
            for attempt in range(3):
                r = client.get(ENDPOINT, params={"dates": month, "limit": 1000})
                if r.status_code not in (429, 500, 502, 503, 504):
                    break
                time.sleep(2 ** (attempt + 1))
            r.raise_for_status()
            data = r.json()
            if not isinstance(data.get("events"), list) or len(data["events"]) >= 1000:
                raise ValueError("Missing or potentially truncated monthly events")
            path.write_bytes(r.content)
            sources[month] = dict(
                url=str(r.url),
                received_at=datetime.now(UTC).isoformat(),
                sha256=hashlib.sha256(r.content).hexdigest(),
                events=len(data["events"]),
            )
            atomic(manifest, sources)
            print(json.dumps(dict(month=month, events=len(data["events"]))))
            time.sleep(1)
    return sources


def normalize(sources):
    games, rejected, seen = [], Counter(), set()
    for payload in sources:
        for event in payload["events"]:
            try:
                if event.get("season", {}).get("type") != 2:
                    rejected["not_regular_season"] += 1
                    continue
                comp = event["competitions"][0]
                status = comp.get("status", event.get("status", {}))["type"]
                if not status.get("completed"):
                    rejected["not_completed"] += 1
                    continue
                if comp.get("neutralSite"):
                    rejected["neutral_site"] += 1
                    continue
                by_side = {t["homeAway"]: t for t in comp["competitors"]}
                home, away = by_side["home"], by_side["away"]
                if not {str(home["team"]["id"]), str(away["team"]["id"])} <= NBA_TEAM_IDS:
                    rejected["not_nba_franchises"] += 1
                    continue
                hs, aws = int(home["score"]), int(away["score"])
                if hs <= 0 or aws <= 0 or hs == aws or home["team"]["id"] == away["team"]["id"]:
                    raise ValueError("invalid result")
                at = datetime.fromisoformat(comp["date"].replace("Z", "+00:00"))
                if at.tzinfo is None or at >= datetime.now(UTC):
                    raise ValueError("invalid game time")
                gid = str(event["id"])
                if gid in seen:
                    rejected["duplicate"] += 1
                    continue
                seen.add(gid)
                games.append(
                    dict(
                        id=gid,
                        at=at.astimezone(UTC).isoformat(),
                        home=str(home["team"]["id"]),
                        away=str(away["team"]["id"]),
                        target=int(hs > aws),
                        home_score=hs,
                        away_score=aws,
                    )
                )
            except (ValueError, KeyError, TypeError, IndexError):
                rejected["invalid"] += 1
    return sorted(games, key=lambda g: (g["at"], g["id"])), dict(rejected)


def predict(games, k, home_advantage):
    ratings = defaultdict(lambda: 1500.0)
    pending, output, cursor = [], [], 0
    for g in games:
        at = datetime.fromisoformat(g["at"])
        while cursor < len(pending) and pending[cursor][0] <= at:
            _, old, p = pending[cursor]
            change = k * (old["target"] - p)
            ratings[old["home"]] += change
            ratings[old["away"]] -= change
            cursor += 1
        p = 1 / (1 + 10 ** ((ratings[g["away"]] - ratings[g["home"]] - home_advantage) / 400))
        output.append(p)
        pending.append((at + timedelta(hours=48), g, p))
    return np.asarray(output)


def losses(y, p):
    p = np.clip(p, 1e-8, 1 - 1e-8)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def metrics(y, p):
    bins = []
    for low in np.arange(0, 1, 0.1):
        mask = (p >= low) & (p < min(1.00001, low + 0.1))
        if mask.any():
            bins.append(
                dict(
                    lower=float(low),
                    count=int(mask.sum()),
                    mean_probability=float(p[mask].mean()),
                    outcome_rate=float(y[mask].mean()),
                )
            )
    return dict(
        games=len(y),
        log_loss=float(losses(y, p).mean()),
        brier=float(np.mean((p - y) ** 2)),
        accuracy=float(np.mean((p >= 0.5) == y)),
        reliability=bins,
    )


def benchmark(games, out):
    out.mkdir(parents=True, exist_ok=True)
    protocol = Path(__file__).resolve().parent.parent / "docs/NBA_OUTCOME_PROTOCOL.md"
    data = json.dumps(games, sort_keys=True)
    identity = dict(
        dataset_sha256=hashlib.sha256(data.encode()).hexdigest(),
        protocol_sha256=hashlib.sha256(protocol.read_bytes()).hexdigest(),
        trainer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    frozen = out / "frozen-candidate.json"
    evaluation = out / "evaluation.json"
    if frozen.exists():
        freeze = json.loads(frozen.read_text())
        if any(freeze.get(key) != value for key, value in identity.items()):
            raise ValueError("Frozen NBA experiment belongs to different data or code")
        if evaluation.exists():
            return json.loads(evaluation.read_text())
    days = sorted({g["at"][:10] for g in games})
    if len(games) < 500 or len(days) < 90:
        raise ValueError("Need at least 500 games and 90 game dates")
    val_start, test_start = days[int(len(days) * 0.6)], days[int(len(days) * 0.8)]
    split = np.asarray(
        [0 if g["at"][:10] < val_start else 1 if g["at"][:10] < test_start else 2 for g in games]
    )
    y = np.asarray([g["target"] for g in games])
    home_rate = float(y[split == 0].mean())
    if not frozen.exists():
        # Only pre-test games are passed to candidate selection, not merely masked afterward.
        pretest = [g for g, s in zip(games, split, strict=True) if s < 2]
        val_mask = split[split < 2] == 1
        trials = [
            dict(
                k=k,
                home_advantage=h,
                validation_log_loss=float(
                    losses(y[split == 1], predict(pretest, k, h)[val_mask]).mean()
                ),
            )
            for k, h in CANDIDATES
        ]
        chosen = min(trials, key=lambda t: (t["validation_log_loss"], t["k"], t["home_advantage"]))
        freeze = dict(
            **identity,
            chosen=chosen,
            trials=trials,
            validation_start=val_start,
            test_start=test_start,
            baseline_home_rate=home_rate,
            frozen_at=datetime.now(UTC).isoformat(),
        )
        atomic(frozen, freeze)
    freeze = json.loads(frozen.read_text())
    p = predict(games, freeze["chosen"]["k"], freeze["chosen"]["home_advantage"])
    groups = {}
    for number, name in enumerate(("train", "validation", "test")):
        mask = split == number
        groups[name] = dict(
            model=metrics(y[mask], p[mask]),
            home_rate=metrics(y[mask], np.full(mask.sum(), home_rate)),
            coin_flip=metrics(y[mask], np.full(mask.sum(), 0.5)),
            start=min(g["at"] for g, s in zip(games, split, strict=True) if s == number),
            end=max(g["at"] for g, s in zip(games, split, strict=True) if s == number),
        )
    test = split == 2
    improvement = losses(y[test], np.full(test.sum(), home_rate)) - losses(y[test], p[test])
    blocks = defaultdict(list)
    for g, delta in zip(
        [g for g, s in zip(games, split, strict=True) if s == 2], improvement, strict=True
    ):
        blocks[g["at"][:10]].append(delta)
    sums = np.asarray([sum(v) for v in blocks.values()])
    sizes = np.asarray([len(v) for v in blocks.values()])
    rng = np.random.default_rng(7)
    ix = rng.integers(0, len(blocks), (2000, len(blocks)))
    estimates = sums[ix].sum(axis=1) / sizes[ix].sum(axis=1)
    interval = np.quantile(estimates, [0.025, 0.975]).tolist()
    better = (
        groups["test"]["model"]["log_loss"] < 0.99 * groups["test"]["home_rate"]["log_loss"]
        and interval[0] > 0
    )
    result = dict(
        **identity,
        status="EXPLORATORY NBA BASELINE",
        games=len(games),
        teams=len({g[t] for g in games for t in ("home", "away")}),
        splits=groups,
        chosen=freeze["chosen"],
        baseline_home_rate=home_rate,
        paired_log_loss_improvement=float(improvement.mean()),
        descriptive_date_block_interval=interval,
        research_improvement=bool(better),
        production_promotion=False,
        market_odds_comparison=None,
        profitability=None,
        limitations=[
            "Retrospective results; 48-hour availability is an assumption.",
            "No injuries, lineups, rest or travel features; cold-start ratings.",
            "No contemporaneous Polymarket odds, fees or executable returns.",
            "Date-block uncertainty does not remove serial/team dependence.",
        ],
    )
    atomic(out / "games.json", games)
    atomic(evaluation, result)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--collect", action="store_true")
    a = p.parse_args()
    sources = (
        collect(a.source) if a.collect else json.loads((a.source / "sources.json").read_text())
    )
    payloads = []
    if set(sources) != set(months()):
        raise ValueError("Monthly source coverage is incomplete")
    for month, receipt in sorted(sources.items()):
        raw = (a.source / f"{month}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != receipt["sha256"]:
            raise ValueError("Source checksum mismatch")
        payloads.append(json.loads(raw))
    games, rejected = normalize(payloads)
    result = benchmark(games, a.out)
    atomic(a.out / "coverage.json", dict(sources=sources, rejected=rejected, games=len(games)))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
