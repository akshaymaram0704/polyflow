"""Bounded current NBA collection and durable forward evidence. Never places orders."""

import asyncio
import gzip
import json
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from app.clients.polymarket import get_client, normalize_market
from app.config import settings
from app.copying.service import lock
from app.copying.simulator import FeeSchedule
from app.db.base import utcnow
from app.db.evidence import DataState
from app.db.models import Market
from app.db.session import SessionLocal
from app.logging import get_logger
from app.nba import lineups
from app.nba.availability_model import live_features
from app.nba.edge import compare, forward_summary, freeze_candidate, settlement
from app.nba.model import features, probability, timestamp
from app.nba.sources import ESPN, Sources, availability, digest, event_slug, games, match_market

log = get_logger(__name__)
DATA = Path(__file__).parent / "data"
_source = None
_running = asyncio.Lock()


async def upsert(session, key, value):
    row = await session.get(DataState, key)
    if row:
        row.value = value
        row.updated_at = utcnow()
    else:
        session.add(DataState(key=key, value=value))


async def refresh():
    if not settings.nba_enabled or settings.use_fixtures or _running.locked():
        return
    async with _running:
        try:
            await collect()
        except Exception as exc:
            log.warning("NBA refresh failed: %s", str(exc)[:250])
            async with SessionLocal() as session:
                await upsert(
                    session,
                    "nba:health",
                    dict(status="ERROR", at=utcnow().isoformat(), error=str(exc)[:250]),
                )
                await session.commit()


async def collect():
    global _source
    if _source is None:
        _source = Sources(settings.nba_archive_dir)
    now = utcnow()
    local = now.astimezone(ZoneInfo("America/New_York"))
    artifact = json.loads((DATA / "model.json").read_text())
    history = json.loads((DATA / "history.json").read_text())
    current = {}
    receipts = []
    official_path = Path(settings.nba_archive_dir) / "official-injuries.json"
    official = json.loads(official_path.read_text()) if official_path.exists() else None
    candidate = json.loads((DATA / "availability-model.json").read_text())
    role_path = Path(settings.nba_archive_dir) / "player-roles.json"
    roles = json.loads(role_path.read_text()) if role_path.exists() else None
    async with SessionLocal() as session:
        previous = await session.get(DataState, "nba:lineups")
        previous_lineups = previous.value if previous else None
        prior = await session.get(DataState, "nba:official")
        reports = prior.value.get("reports", []) if prior else []
    if official and official.get("sha256") not in {r.get("sha256") for r in reports}:
        reports.append(official)
    reports = [r for r in reports if now - timedelta(days=2) <= timestamp(r["published_at"]) <= now]
    lineup_snapshot = None
    lineup_error = None
    async with httpx.AsyncClient() as http:
        try:
            html, lreceipt = await _source.get_text(http, lineups.URL, ttl=60)
            lineup_snapshot = lineups.parse(html, lreceipt, previous_lineups)
        except Exception as exc:
            lineup_error = str(exc)[:250]
        start_year = local.year if local.month >= 10 else local.year - 1
        # Limit collection to the current season, including prior calendar year.
        year, month = start_year, 10
        while (year, month) <= (local.year, local.month):
            payload, receipt = await _source.get(
                http,
                ESPN + "/scoreboard",
                params=dict(dates=f"{year}{month:02d}", limit=1000),
                ttl=1800,
            )
            receipts.append(receipt)
            for g in games(payload, completed=True):
                if timestamp(g["at"]) < now:
                    current[g["id"]] = g
            month += 1
            if month == 13:
                year += 1
                month = 1
        today, game_receipt = await _source.get(
            http,
            ESPN + "/scoreboard",
            params=dict(dates=local.strftime("%Y%m%d"), limit=1000),
            ttl=60,
        )
        upcoming = [
            g
            for g in games(today, completed=False)
            if g["state"] == "pre" and now < timestamp(g["at"]) <= now + timedelta(hours=24)
        ]
        injuries, injury_receipt = await _source.get(http, ESPN + "/injuries", ttl=300)
        all_games = {g["id"]: g for g in history}
        all_games.update(current)
        rows = features(sorted([*all_games.values(), *upcoming], key=lambda g: (g["at"], g["id"])))
        predictions = {r["id"]: probability(artifact, r["x"]) for r in rows}
        base_features = {r["id"]: r["x"] for r in rows}
        gate = asyncio.Semaphore(3)

        async def one(game):
            async with gate:
                row = dict(
                    game=game,
                    model_id=artifact["model_id"],
                    home_probability=predictions[game["id"]],
                    sources=dict(schedule=game_receipt, results=receipts),
                    outcomes=[],
                    recommendation=False,
                    blockers=[
                        "Model has no validated injury or lineup adjustment",
                        "No settled forward evidence of an after-fee edge",
                    ],
                )
                try:
                    summary, sreceipt = await _source.get(
                        http, ESPN + "/summary", params=dict(event=game["id"]), ttl=300
                    )
                    row["availability"] = availability(
                        game, injuries, injury_receipt, summary, sreceipt, official
                    )
                    lineups.attach(row["availability"], game, lineup_snapshot, utcnow())
                    if not row["availability"]["lineups_confirmed"]:
                        row["blockers"].append(
                            "Starting lineups are not confirmed or have a source conflict"
                        )
                    row["challenger"] = dict(
                        model_id=candidate["model_id"], outcomes=[], recommendation=False
                    )
                    try:
                        extra, inputs = live_features(
                            game, row["availability"], reports, roles, utcnow()
                        )
                        row["challenger"].update(
                            home_probability=probability(
                                candidate, base_features[game["id"]] + extra
                            ),
                            inputs=inputs,
                            status="EXPERIMENTAL; no demonstrated improvement",
                        )
                    except ValueError as exc:
                        row["challenger"].update(status="UNAVAILABLE", reason=str(exc))
                    if (
                        official is None
                        or not 0
                        <= (utcnow() - timestamp(official["published_at"])).total_seconds()
                        <= 3600
                    ):
                        row["blockers"].append(
                            "Official injury report missing or more than one hour old"
                        )
                    elif any(
                        t.get("official", {}).get("status") != "SUBMITTED"
                        for t in row["availability"]["teams"]
                        if t.get("official")
                    ) or any(not t.get("official") for t in row["availability"]["teams"]):
                        row["blockers"].append("Official injury reports are incomplete")
                    events, ereceipt = await _source.get(
                        http,
                        settings.gamma_url + "/events",
                        params=dict(slug=event_slug(game)),
                        ttl=300,
                    )
                    if not isinstance(events, list) or len(events) != 1:
                        raise ValueError("Exact NBA event unavailable")
                    market = match_market(game, events[0])
                    raw = market.pop("raw")
                    row.update({k: v for k, v in market.items() if k != "outcomes"})
                    row["market_source"] = ereceipt
                    client = get_client()
                    resolution = await client.get_resolution(market["condition"])
                    if (
                        resolution.get("condition_id") != market["condition"]
                        or resolution.get("active") is not True
                        or resolution.get("closed") is not False
                        or resolution.get("accepting_orders") is not True
                        or {str(t.get("token_id")) for t in resolution.get("tokens", [])}
                        != set(market["tokens"])
                    ):
                        raise ValueError("CLOB contract is closed or does not match both outcomes")
                    if digest(resolution.get("description")) != market["rules_sha256"]:
                        raise ValueError("CLOB and Gamma settlement rules disagree")
                    minimum = float(resolution["minimum_order_size"])
                    if not 0 < minimum < 1e6:
                        raise ValueError("Invalid official order minimum")
                    info = await client.get_fee_info(market["condition"])
                    if (
                        info.get("c") != market["condition"]
                        or {str(t.get("t")) for t in info.get("t", [])} != set(market["tokens"])
                        or info.get("ao") is not True
                    ):
                        raise ValueError("CLOB order acceptance unavailable")
                    fee = FeeSchedule(float(info["fd"]["r"]), float(info["fd"]["e"]))
                    books = await client.get_books(market["tokens"])
                    if len(books) != 2 or {b.get("asset_id") for b in books} != set(
                        market["tokens"]
                    ):
                        raise ValueError("Missing outcome book")
                    for token, outcome in zip(market["tokens"], market["outcomes"], strict=True):
                        book = next(b for b in books if b["asset_id"] == token)
                        if book.get("market") != market["condition"]:
                            raise ValueError("Book condition mismatch")
                        book["min_order_size"] = minimum
                        side = "home" if outcome == game["home_outcome"] else "away"
                        p = (
                            row["home_probability"]
                            if side == "home"
                            else 1 - row["home_probability"]
                        )
                        row["outcomes"].append(
                            dict(
                                asset=token,
                                outcome=outcome,
                                side=side,
                                **compare(p, book, fee, utcnow()),
                            )
                        )
                        if "home_probability" in row["challenger"]:
                            cp = row["challenger"]["home_probability"]
                            row["challenger"]["outcomes"].append(
                                dict(
                                    asset=token,
                                    outcome=outcome,
                                    side=side,
                                    **compare(
                                        cp if side == "home" else 1 - cp, book, fee, utcnow()
                                    ),
                                )
                            )
                    # Ensure exact NBA outcomes are available in the existing manual paper flow.
                    async with SessionLocal() as session:
                        normalized = normalize_market({**raw, "category": "Sports"})
                        m = await session.get(Market, market["condition"])
                        if m:
                            for key, value in normalized.items():
                                setattr(m, key, value)
                        else:
                            session.add(Market(**normalized))
                        await session.commit()
                    # Full execution evidence stays on disk, separate from compact dashboard JSON.
                    _archive(
                        dict(
                            kind="comparison",
                            at=utcnow().isoformat(),
                            row=row,
                            books=books,
                            fee_info=info,
                            resolution=resolution,
                        )
                    )
                except Exception as exc:
                    row["error"] = str(exc)[:250]
                    row["outcomes"] = []
                    if row.get("challenger"):
                        row["challenger"]["outcomes"] = []
                return row

        comparisons = await asyncio.gather(*(one(g) for g in upcoming))
    now = utcnow()
    _archive(dict(kind="cycle", at=now.isoformat(), games=comparisons))
    async with SessionLocal() as session:
        await lock(session)
        for row in comparisons:
            frozen = freeze_candidate(row, now)
            key = f"nba:f:{artifact['model_id'][:16]}:{row['game']['id']}"
            if frozen and not await session.get(DataState, key):
                session.add(DataState(key=key, value=frozen))
            challenger = row.get("challenger", {})
            if len(challenger.get("outcomes", [])) == 2:
                alternative = {
                    **row,
                    **challenger,
                    "sources": {**row["sources"], "availability_inputs": challenger["inputs"]},
                }
                frozen = freeze_candidate(alternative, now)
                key = f"nba:f:{candidate['model_id'][:16]}:{row['game']['id']}"
                if frozen and not await session.get(DataState, key):
                    session.add(DataState(key=key, value=frozen))
        await upsert(session, "nba:official", dict(reports=reports))
        # A failed fetch revokes active confirmation, but preserves prior first-observed evidence.
        if lineup_snapshot:
            await upsert(session, "nba:lineups", lineup_snapshot)
        await upsert(
            session,
            "nba:board",
            dict(
                at=now.isoformat(),
                games=comparisons,
                current_season_games=len(current),
                result_sources=receipts,
                schedule_source=game_receipt,
                model_id=artifact["model_id"],
                lineup_error=lineup_error,
                challenger_model_id=candidate["model_id"],
                challenger_available=sum(
                    len(r.get("challenger", {}).get("outcomes", [])) == 2 for r in comparisons
                ),
            ),
        )
        await upsert(
            session,
            "nba:health",
            dict(
                status=(
                    "WAITING FOR GAMES"
                    if not comparisons
                    else "COLLECTING"
                    if all(len(r["outcomes"]) == 2 for r in comparisons)
                    else "DEGRADED"
                ),
                at=now.isoformat(),
                games=len(comparisons),
                matched=sum(len(r["outcomes"]) == 2 for r in comparisons),
            ),
        )
        await session.commit()
    await resolve()


def _archive(value):
    root = Path(settings.nba_archive_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / ("comparisons-" + utcnow().strftime("%Y%m%d-%H") + ".jsonl.gz")
    with gzip.open(path, "at") as stream:
        stream.write(json.dumps(value) + "\n")


async def resolve():
    async with SessionLocal() as session:
        rows = (
            (await session.execute(select(DataState).where(DataState.key.like("nba:f:%"))))
            .scalars()
            .all()
        )
        pending = []
        for r in rows:
            if timestamp(r.value["game"]["at"]) < utcnow() - timedelta(
                hours=4
            ) and not await session.get(DataState, r.key.replace("nba:f:", "nba:s:", 1)):
                pending.append((r.key, r.value))
    for key, frozen in pending[:30]:
        try:
            raw = await get_client().get_resolution(frozen["condition"])
            result = settlement(frozen, raw)
            if result:
                async with SessionLocal() as session:
                    await lock(session)
                    settled_key = key.replace("nba:f:", "nba:s:", 1)
                    if not await session.get(DataState, settled_key):
                        session.add(
                            DataState(
                                key=settled_key,
                                value={**result, "observed_at": utcnow().isoformat()},
                            )
                        )
                    await session.commit()
        except Exception as exc:
            log.warning("NBA settlement unavailable: %s", str(exc)[:200])


async def view(session):
    board = await session.get(DataState, "nba:board")
    health = await session.get(DataState, "nba:health")
    value = json.loads(json.dumps(board.value)) if board else dict(games=[], at=None)
    now = utcnow()
    health_view = dict(health.value) if health else {"status": "NOT STARTED"}
    if health and not 0 <= (now - timestamp(health.value["at"])).total_seconds() <= 90:
        health_view["status"] = "STALE"
    for row in value["games"]:
        if timestamp(row["game"]["at"]) <= now:
            row["blockers"].append("Game has started; pregame comparison expired")
        context = row.get("availability", {})
        observed = context.get("lineup_source", {}).get("received_at")
        if (
            not observed
            or not 0 <= (now - timestamp(observed)).total_seconds() <= 300
            or timestamp(row["game"]["at"]) <= now
        ):
            context["lineups_confirmed"] = False
            for team in context.get("teams", []):
                team["lineup_status"] = "EXPIRED" if observed else "UNAVAILABLE"
        for outcome in row["outcomes"] + row.get("challenger", {}).get("outcomes", []):
            outcome["fresh"] = (
                0 <= (now - timestamp(outcome["quoted_at"])).total_seconds() <= 45
                and timestamp(row["game"]["at"]) > now
            )
    observations = (
        (await session.execute(select(DataState).where(DataState.key.like("nba:f:%"))))
        .scalars()
        .all()
    )
    settled = (
        (await session.execute(select(DataState).where(DataState.key.like("nba:s:%"))))
        .scalars()
        .all()
    )
    return {
        **value,
        "health": health_view,
        "official_refresh": json.loads(
            (Path(settings.nba_archive_dir) / "official-refresh.json").read_text()
        )
        if (Path(settings.nba_archive_dir) / "official-refresh.json").exists()
        else {"status": "NOT STARTED"},
        "evaluation": json.loads((DATA / "evaluation.json").read_text()),
        "availability_evaluation": json.loads((DATA / "availability-evaluation.json").read_text()),
        "availability_forward": forward_summary(
            {
                r.key: r.value
                for r in observations
                if r.value["model_id"] == value.get("challenger_model_id")
            },
            {r.key.replace("nba:s:", "nba:f:", 1): r.value for r in settled},
        ),
        "forward": forward_summary(
            {r.key: r.value for r in observations if r.value["model_id"] == value.get("model_id")},
            {r.key.replace("nba:s:", "nba:f:", 1): r.value for r in settled},
        ),
        "recommendations": [],
        "promotion_enabled": False,
        "note": (
            "Research comparisons only. An apparent price difference is not a validated edge. "
            "The team model is unchanged. The separate availability challenger "
            "has not demonstrated improvement."
        ),
    }
