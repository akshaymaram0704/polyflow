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
from app.nba import bankroll, continuity, lineups, market_model, nightly
from app.nba.availability_model import live_features
from app.nba.edge import compare, forward_summary, freeze_candidate, settlement
from app.nba.model import features, probability, timestamp
from app.nba.sources import ESPN, Sources, availability, digest, event_slug, games, match_market

log = get_logger(__name__)
DATA = Path(__file__).parent / "data"
_source = None
_running = asyncio.Lock()
_settling = asyncio.Lock()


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
            async with asyncio.timeout(90):
                await collect()
        except Exception as exc:
            reason = str(exc)[:250] or type(exc).__name__
            log.warning("NBA refresh failed: %s", reason)
            async with SessionLocal() as session:
                await lock(session)
                now = utcnow()
                prior = await session.get(DataState, "nba:continuity")
                await upsert(
                    session,
                    "nba:continuity",
                    continuity.update(prior.value if prior else None, now, reason),
                )
                key = "nba:slate:" + now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
                slate = await session.get(DataState, key)
                if slate:
                    await upsert(session, key, continuity.failed_windows(slate.value, now, reason))
                await upsert(
                    session,
                    "nba:health",
                    dict(status="ERROR", at=now.isoformat(), error=reason),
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
    market_artifact, market_error = market_model.current()
    market_active = (
        market_artifact is not None
        and bool(market_artifact.get("activation_date"))
        and (local.date().isoformat() >= market_artifact["activation_date"])
    )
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
                    if market_active:
                        row["market_challenger"] = dict(
                            model_id=market_artifact["model_id"], outcomes=[], recommendation=False
                        )
                        try:
                            inputs = market_model.inputs(
                                game,
                                row["availability"],
                                reports,
                                roles,
                                row["home_probability"],
                                row["outcomes"],
                                utcnow(),
                            )
                            inputs["team_model_id"] = artifact["model_id"]
                            mp = market_model.probability(
                                market_artifact, inputs["market_home_probability"], inputs["x"]
                            )
                            row["market_challenger"].update(
                                inputs=inputs,
                                home_probability=mp,
                                trained=market_artifact["trained"],
                                status="PAPER TEST ONLY"
                                if market_artifact["trained"]
                                else "COLLECTING TRAINING DATA; MARKET-ONLY CONTROL",
                            )
                            for o in row["outcomes"]:
                                book = next(b for b in books if b["asset_id"] == o["asset"])
                                quote = dict(
                                    asset=o["asset"],
                                    outcome=o["outcome"],
                                    side=o["side"],
                                    **compare(
                                        mp if o["side"] == "home" else 1 - mp, book, fee, utcnow()
                                    ),
                                )
                                if not market_artifact["trained"]:
                                    quote["cost_qualified"] = False
                                    quote["blockers"].append(
                                        "Training data only; learned model not fitted"
                                    )
                                row["market_challenger"]["outcomes"].append(quote)
                        except (ValueError, KeyError, TypeError) as exc:
                            row["market_challenger"].update(
                                status="UNAVAILABLE", reason=str(exc)[:250], outcomes=[]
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
                    if row.get("market_challenger"):
                        row["market_challenger"]["outcomes"] = []
                return row

        comparisons = await asyncio.gather(*(one(g) for g in upcoming))
    now = utcnow()
    _archive(dict(kind="cycle", at=now.isoformat(), games=comparisons))
    async with SessionLocal() as session:
        await lock(session)
        observations = {
            r.key: r.value
            for r in (await session.scalars(select(DataState).where(DataState.key.like("nba:f:%"))))
        }
        settlements = {
            r.key.replace("nba:s:", "nba:f:", 1): r.value
            for r in (await session.scalars(select(DataState).where(DataState.key.like("nba:s:%"))))
        }
        slate_key = "nba:slate:" + local.date().isoformat()
        previous_slate = await session.get(DataState, slate_key)
        slate_games = [g for g in games(today) if nightly.game_day(g) == local.date().isoformat()]
        if slate_games:
            slate_value = dict(previous_slate.value) if previous_slate else {}
            slate_value.setdefault("paper_plan", dict(bankroll.PLAN))
            slate_value.setdefault(
                "models",
                [
                    dict(key="baseline", label="Team model", id=artifact["model_id"]),
                    dict(
                        key="availability",
                        label="Availability challenger",
                        id=candidate["model_id"],
                    ),
                ],
            )
            if market_active and market_artifact["model_id"] not in {
                m["id"] for m in slate_value["models"]
            }:
                slate_value["models"].append(
                    dict(
                        key="market",
                        label="Market + confirmed lineups",
                        id=market_artifact["model_id"],
                        window_seconds=list(market_model.WINDOW),
                    )
                )
            await upsert(
                session,
                slate_key,
                nightly.update_slate(slate_value, slate_games, comparisons, now),
            )
        for row in sorted(comparisons, key=lambda r: (r["game"]["at"], r["game"]["id"])):
            frozen = freeze_candidate(row, now)
            key = bankroll.journal_key(artifact["model_id"], row["game"]["id"])
            if frozen and not await session.get(DataState, key):
                frozen = bankroll.reserve(frozen, observations, settlements)
                session.add(DataState(key=key, value=frozen))
                observations[key] = frozen
            challenger = row.get("challenger", {})
            if len(challenger.get("outcomes", [])) == 2:
                alternative = {
                    **row,
                    **challenger,
                    "sources": {**row["sources"], "availability_inputs": challenger["inputs"]},
                }
                frozen = freeze_candidate(alternative, now)
                key = bankroll.journal_key(candidate["model_id"], row["game"]["id"])
                if frozen and not await session.get(DataState, key):
                    frozen = bankroll.reserve(frozen, observations, settlements)
                    session.add(DataState(key=key, value=frozen))
                    observations[key] = frozen
            market = row.get("market_challenger", {})
            if len(market.get("outcomes", [])) == 2:
                alternative = {
                    **row,
                    **market,
                    "sources": {**row["sources"], "market_inputs": market["inputs"]},
                }
                frozen = freeze_candidate(alternative, now, window=market_model.WINDOW)
                key = bankroll.journal_key(market_artifact["model_id"], row["game"]["id"])
                if frozen and not await session.get(DataState, key):
                    if not market_artifact["trained"]:
                        frozen["selected_asset"] = None
                        frozen["no_bet_reason"] = (
                            "Confirmed training snapshot; learned model not fitted"
                        )
                    frozen = bankroll.reserve(frozen, observations, settlements)
                    session.add(DataState(key=key, value=frozen))
                    observations[key] = frozen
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
        prior_continuity = await session.get(DataState, "nba:continuity")
        await upsert(
            session,
            "nba:continuity",
            continuity.update(prior_continuity.value if prior_continuity else None, now),
        )
        await session.commit()


async def reconcile():
    """Settlement collection runs even when the schedule/injury collector fails."""
    if not settings.nba_enabled or settings.use_fixtures or _settling.locked():
        return
    async with _settling:
        try:
            async with asyncio.timeout(90):
                counts = await resolve()
            status = dict(
                status="DEGRADED" if counts["errors"] else "CHECKED",
                at=utcnow().isoformat(),
                **counts,
            )
        except Exception as exc:
            status = dict(status="ERROR", at=utcnow().isoformat(), error=str(exc)[:250])
            log.warning("NBA settlement pass failed: %s", str(exc)[:250])
        async with SessionLocal() as session:
            await upsert(session, "nba:settlement_health", status)
            await session.commit()


def _archive(value):
    root = Path(settings.nba_archive_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / ("comparisons-" + utcnow().strftime("%Y%m%d-%H") + ".jsonl.gz")
    with gzip.open(path, "at") as stream:
        stream.write(json.dumps(value) + "\n")


async def resolve():
    counts = dict(checked=0, resolved=0, errors=0)
    async with SessionLocal() as session:
        rows = (
            (await session.execute(select(DataState).where(DataState.key.like("nba:f:%"))))
            .scalars()
            .all()
        )
        pending = []
        for r in rows:
            if timestamp(r.value["game"]["at"]) < utcnow() - timedelta(
                hours=2
            ) and not await session.get(DataState, r.key.replace("nba:f:", "nba:s:", 1)):
                checked = await session.get(DataState, r.key.replace("nba:f:", "nba:c:", 1))
                pending.append((checked.value["at"] if checked else "", r.key, r.value))
    for _, key, frozen in sorted(pending, key=lambda r: (r[0], r[1]))[:30]:
        counts["checked"] += 1
        try:
            raw = await get_client().get_resolution(frozen["condition"])
            result = settlement(frozen, raw)
            if result:
                counts["resolved"] += 1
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
            counts["errors"] += 1
            log.warning("NBA settlement unavailable: %s", str(exc)[:200])
        finally:
            async with SessionLocal() as session:
                await upsert(
                    session, key.replace("nba:f:", "nba:c:", 1), dict(at=utcnow().isoformat())
                )
                await session.commit()
    return counts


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
        for outcome in (
            row["outcomes"]
            + row.get("challenger", {}).get("outcomes", [])
            + row.get("market_challenger", {}).get("outcomes", [])
        ):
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
    slate_rows = (
        await session.scalars(
            select(DataState)
            .where(DataState.key.like("nba:slate:%"))
            .order_by(DataState.key.desc())
        )
    ).all()
    observed = {r.key: r.value for r in observations}
    resolutions = {r.key.replace("nba:s:", "nba:f:", 1): r.value for r in settled}
    models = [
        dict(
            key="baseline",
            label="Team model",
            id=json.loads((DATA / "model.json").read_text())["model_id"],
        ),
        dict(
            key="availability",
            label="Availability challenger",
            id=json.loads((DATA / "availability-model.json").read_text())["model_id"],
        ),
    ]
    settlement_health = await session.get(DataState, "nba:settlement_health")
    settlement_status = (
        dict(settlement_health.value) if settlement_health else {"status": "NOT STARTED"}
    )
    if (
        settlement_health
        and not 0 <= (now - timestamp(settlement_status["at"])).total_seconds() <= 300
    ):
        settlement_status["status"] = "STALE"
    night_reports = [
        nightly.report(
            s.key.split(":")[-1],
            s.value,
            observed,
            resolutions,
            s.value.get("models", models),
            now,
        )
        for s in slate_rows
    ]
    from app.nba.worker import recorder_health

    continuity_row = await session.get(DataState, "nba:continuity")
    market_artifact, market_error = market_model.current()
    all_models = list(models)
    if market_artifact:
        all_models.append(
            dict(key="market", label="Market + confirmed lineups", id=market_artifact["model_id"])
        )
    return {
        **value,
        "recorder": recorder_health(settings.nba_archive_dir)
        if settings.nba_external_worker
        else {"status": "IN PROCESS", "supervised": False},
        "continuity": continuity_row.value if continuity_row else {},
        "health": health_view,
        "paper_plan": dict(bankroll.PLAN),
        "market_challenger": market_model.summary(
            market_artifact, observed, resolutions, market_error
        ),
        "overall": nightly.overall(observed, resolutions, all_models),
        "nightly": night_reports[:7],
        "weekly": nightly.week_report(night_reports, now),
        "settlement_health": settlement_status,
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
                and r.value.get("policy") == bankroll.POLICY
            },
            {r.key.replace("nba:s:", "nba:f:", 1): r.value for r in settled},
        ),
        "forward": forward_summary(
            {
                r.key: r.value
                for r in observations
                if r.value["model_id"] == value.get("model_id")
                and r.value.get("policy") == bankroll.POLICY
            },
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
