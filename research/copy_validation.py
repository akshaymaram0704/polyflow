"""Replay the PRODUCTION copy decision/ledger on timestamped observed evidence.

python -m research.copy_validation --database polyflow_live.db --output research/results/copy
This opens the application DB read-only. Replays use disposable isolated databases.
A capture with missing selection, quote, fee or resolution coverage cannot produce
an aggregate strategy-return claim. Current capture age is never backdated.
"""

import argparse
import asyncio
import json
import sqlite3
import tempfile
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.copying.reconcile import settle_portfolio
from app.copying.risk import CopyPolicy
from app.copying.service import detect, execute_signal
from app.copying.simulator import FeeSchedule
from app.db.base import Base
from app.db.evidence import CopyPosition, CopySignal, Follower, MarketResolution, SkillSnapshot
from app.db.models import Market
from app.db.product import ObservedQuote
from app.scoring.skill import utc


def read_capture(path):
    conn = sqlite3.connect(f"file:{Path(path).absolute()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN")  # One consistent snapshot across tables, even while the worker runs.

    def rows(table, json_fields=()):
        result = [dict(r) for r in conn.execute("select * from " + table)]
        for r in result:
            for key in json_fields:
                if isinstance(r.get(key), str):
                    r[key] = json.loads(r[key])
        return result

    data = {
        "events": rows("leader_events", ("raw",)),
        "quotes": rows("observed_quotes", ("book", "fee")),
        "rankings": rows("skill_snapshots", ("evidence",)),
        "resolutions": rows("market_resolutions", ("raw",)),
        "fills": rows("copy_fills"),
        "signals": rows("copy_signals", ("decision",)),
    }
    conn.close()
    return data


async def replay_capture(data, latency, initial_cash=10000):
    events = data["events"]
    rankings = data["rankings"]
    quotes = data["quotes"]
    result = {
        "latency_seconds": latency,
        "engine": "app.copying.service.execute_signal",
        "source": "RECORDED POLYMARKET / OBSERVED PAPER",
        "strategy": "top5_quant_at_event_time",
        "net_return": None,
        "decisions": [],
        "status": "INSUFFICIENT EXECUTION COVERAGE",
        "missing_selection": 0,
        "missing_quote": 0,
    }
    if not events or not quotes or not rankings:
        return result
    first = min(utc(e["event_at"]) for e in events) - timedelta(seconds=1)
    with tempfile.TemporaryDirectory(prefix="polyflow-replay-") as folder:
        engine = create_async_engine(f"sqlite+aiosqlite:///{folder}/replay.db")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        policy = CopyPolicy(
            paused=False,
            min_skill=0,
            min_copyability=0,
            require_positive_edge=False,
            processing_delay_seconds=0,
        )
        async with factory() as session:
            session.add(
                Follower(
                    id="replay",
                    created_at=first,
                    initial_cash=initial_cash,
                    cash=initial_cash,
                    policy=policy.model_dump(),
                )
            )
            for score in rankings:
                session.add(
                    SkillSnapshot(
                        wallet=score["wallet"],
                        as_of=utc(score["as_of"]),
                        model_version=score["model_version"],
                        score=score["score"],
                        eligible=score["eligible"],
                        evidence=score["evidence"],
                    )
                )
            await session.commit()
        timeline = [(utc(e["event_at"]) + timedelta(seconds=latency), "trade", e) for e in events]
        timeline += [(utc(r["observed_at"]), "resolution", r) for r in data["resolutions"]]
        timeline.sort(key=lambda x: (x[0], x[1]))
        used_quotes = set()
        resolved = set()
        copied = 0
        previous_enabled = settings.copy_enabled
        settings.copy_enabled = True
        try:
            for when, kind, e in timeline:
                if kind == "resolution":
                    resolved.add(e["condition_id"])
                    async with factory() as session:
                        session.add(
                            MarketResolution(
                                condition_id=e["condition_id"],
                                winning_asset=e["winning_asset"],
                                observed_at=when,
                                source=e["source"],
                                raw=e["raw"],
                            )
                        )
                        await session.commit()
                    async with factory() as session:
                        await settle_portfolio(session, "replay")
                    continue
                if e["condition_id"] in resolved:
                    continue
                prior = {}
                for r in rankings:
                    if utc(r["as_of"]) <= utc(e["event_at"]) and (
                        r["wallet"] not in prior
                        or utc(r["as_of"]) > utc(prior[r["wallet"]]["as_of"])
                    ):
                        prior[r["wallet"]] = r
                selected = sorted(
                    (r for r in prior.values() if r["eligible"] and r["score"] is not None),
                    key=lambda r: (-r["score"], r["wallet"]),
                )[:5]
                leaders = {r["wallet"] for r in selected}
                if not selected:
                    result["missing_selection"] += 1
                    continue
                async with factory() as session:
                    inventory = set(
                        (
                            await session.execute(
                                select(CopyPosition.wallet).where(CopyPosition.shares > 0)
                            )
                        ).scalars()
                    )
                if e["wallet"] not in leaders and not (
                    e["side"] == "SELL" and e["wallet"] in inventory
                ):
                    continue
                # known-at AND quote timestamp must precede delayed follower execution.
                candidates = [
                    q
                    for q in quotes
                    if q["asset"] == e["asset"]
                    and q["fee"]
                    and utc(q["observed_at"]) <= when
                    and utc(q["quote_at"]) <= when
                    and (when - utc(q["quote_at"])).total_seconds() <= policy.max_quote_age_seconds
                ]
                if not candidates:
                    result["missing_quote"] += 1
                    continue
                q = max(candidates, key=lambda q: utc(q["observed_at"]))
                async with factory() as session:
                    f = await session.get(Follower, "replay")
                    f.policy = {**policy.model_dump(), "leaders": sorted(leaders | inventory)}
                    await session.merge(
                        Market(
                            condition_id=e["condition_id"],
                            question=e["title"],
                            active=True,
                            closed=False,
                            outcomes=[e["outcome"]],
                            clob_token_ids=[e["asset"]],
                        )
                    )
                    # Mark all inventory using only already-known quotes.
                    for observed in quotes:
                        if (
                            observed["id"] not in used_quotes
                            and utc(observed["observed_at"]) <= when
                        ):
                            session.add(
                                ObservedQuote(
                                    asset=observed["asset"],
                                    condition_id=observed["condition_id"],
                                    quote_at=utc(observed["quote_at"]),
                                    observed_at=utc(observed["observed_at"]),
                                    bid=observed["bid"],
                                    ask=observed["ask"],
                                    book=observed["book"],
                                    fee=observed["fee"],
                                )
                            )
                            used_quotes.add(observed["id"])
                    await session.commit()
                    trade = {
                        **e["raw"],
                        "timestamp": utc(e["event_at"]),
                        "outcome": e["outcome"],
                        "title": e["title"],
                    }
                    key = await detect(session, f, trade)
                    signal = await session.get(CopySignal, key)
                    signal.detected_at = when
                    await session.commit()
                async with factory() as session:
                    decision = await execute_signal(
                        session, key, book=q["book"], fee=FeeSchedule(**q["fee"]), now=when
                    )
                copied += decision["state"] in ("FILLED", "PARTIALLY_FILLED")
                result["decisions"].append({"id": e["id"], "at": when.isoformat(), **decision})
            async with factory() as session:
                f = await session.get(Follower, "replay")
                open_lots = len(
                    (await session.execute(select(CopyPosition).where(CopyPosition.shares > 0)))
                    .scalars()
                    .all()
                )
                complete = (
                    not open_lots
                    and not result["missing_quote"]
                    and not result["missing_selection"]
                    and copied > 0
                )
                result.update(
                    copied=copied,
                    open_lots=open_lots,
                    cash=f.cash,
                    net_return=f.cash / initial_cash - 1 if complete else None,
                    status="COMPLETE OBSERVED REPLAY" if complete else "INCOMPLETE COVERAGE",
                )
        finally:
            settings.copy_enabled = previous_enabled
            await engine.dispose()
    return result


def matched_roundtrips(data):
    """Only one-entry/one-full-exit episodes; no invented matching across partial lots."""
    signals = {s["id"]: s for s in data["signals"]}
    pending = {}
    rows = []
    for fill in sorted(data["fills"], key=lambda f: utc(f["filled_at"])):
        s = signals[fill["signal_id"]]
        key = (fill["follower_id"], s["wallet"], fill["asset"])
        if fill["side"] == "BUY":
            pending[key] = None if key in pending else (fill, s)
        elif pending.get(key):
            buy, entry = pending.pop(key)
            if abs(fill["shares"] - buy["shares"]) > 1e-6:
                continue
            cost = buy["notional"] + buy["fees"]
            features = entry["decision"].get("model_features")
            if not features:
                continue
            rows.append(
                {
                    "source": "observed_paper_roundtrip",
                    "wallet": s["wallet"],
                    "market": s["condition_id"],
                    "features": features,
                    "features_known_at": entry["decision"]["features_known_at"],
                    "entered_at": buy["filled_at"],
                    "outcome_known_at": fill["filled_at"],
                    "return_net": (fill["notional"] - fill["fees"] - cost) / cost,
                }
            )
    return rows


async def main(database, output, capture=None):
    from research.follower_model import train

    data = json.loads(capture.read_text()) if capture else read_capture(database)
    output.mkdir(parents=True, exist_ok=True)
    summaries = []
    for delay in (1, 5, 15, 30, 60):
        result = await replay_capture(data, delay)
        (output / f"replay-{delay}s.json").write_text(json.dumps(result, indent=2, allow_nan=False))
        summaries.append({k: v for k, v in result.items() if k != "decisions"})
    rows = matched_roundtrips(data)
    (output / "forward-roundtrips.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    fitted = train(rows)
    (output / "follower-model-evaluation.json").write_text(
        json.dumps(fitted, indent=2, allow_nan=False)
    )
    report = {
        "capture_counts": {k: len(v) for k, v in data.items()},
        "replays": summaries,
        "train": fitted["train"],
        "validation": fitted["validation"],
        "test": fitted["test"],
        "walk_forward": fitted["walk_forward"],
        "paper_fills": len(data["fills"]),
        "live_results": None,
        "profitability_evidence": "INSUFFICIENT EVIDENCE",
        "limitations": [
            "Short prospective observation window",
            "Historical closed positions do not supply historical executable books",
            "No unsupported sub-minute backfill",
            "Current wallet discovery creates selection bias",
            "Missing matched follower outcomes prevent model calibration",
        ],
    }
    (output / "validation.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--database", type=Path)
    source.add_argument("--capture", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(main(args.database, args.output, args.capture))
