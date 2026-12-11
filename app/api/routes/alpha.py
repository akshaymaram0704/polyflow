"""Alpha product views; financial mutations reuse existing operator authorization."""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.alpha.presentation import decision_explanation
from app.api.routes.product import access, canonical
from app.config import settings
from app.db.alpha import (
    AlphaDecision,
    AlphaOrder,
    MarketSample,
    Markout,
    ModelArtifact,
    PaperOrderObservation,
    Specialization,
    TapeEvent,
)
from app.db.base import utcnow
from app.db.evidence import DataState
from app.db.models import Market
from app.db.session import get_session
from app.scoring.skill import utc
from app.services.health import feed_view

router = APIRouter(prefix="/product/alpha", tags=["alpha"])


@router.get("/status")
async def status(session=Depends(get_session)):
    counts = {}
    for name, model in (
        ("events", TapeEvent),
        ("samples", MarketSample),
        ("decisions", AlphaDecision),
        ("markouts", Markout),
        ("maker_observations", PaperOrderObservation),
        ("orders", AlphaOrder),
    ):
        counts[name] = (await session.execute(select(func.count()).select_from(model))).scalar_one()
    feed = feed_view(await session.get(DataState, "feed:alpha_market"), 30)
    return {
        "mode": "PAPER",
        "live_operational": False,
        "enabled": settings.alpha_enabled,
        "paper_execution_enabled": settings.alpha_paper_execute,
        "router_owns_entries": settings.alpha_router_owns_entries,
        "counts": counts,
        "feed": feed,
        "rest_verification": feed_view(await session.get(DataState, "feed:alpha_rest"), 20),
        "router": feed_view(await session.get(DataState, "feed:alpha_router"), 90),
        "coverage": {
            "market_limit": settings.alpha_market_limit,
            "sample_seconds": settings.alpha_sample_seconds,
            "selection": "owned markets, recently tracked activity, then liquid markets",
            "scope": f"Selected {settings.alpha_categories or 'all-category'} markets; "
            "not all Polymarket",
        },
        "profitability": "INSUFFICIENT EVIDENCE",
    }


@router.get("/opportunities")
async def opportunities(
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=100),
    strategy: str = "",
    current: bool = True,
    session=Depends(get_session),
):
    q = select(AlphaDecision)
    if strategy:
        q = q.where(AlphaDecision.strategy == strategy)
    if current:
        latest = (
            select(
                AlphaDecision.asset,
                AlphaDecision.strategy,
                func.max(AlphaDecision.at).label("latest_at"),
            )
            .group_by(AlphaDecision.asset, AlphaDecision.strategy)
            .subquery()
        )
        q = q.join(
            latest,
            (AlphaDecision.asset == latest.c.asset)
            & (AlphaDecision.strategy == latest.c.strategy)
            & (AlphaDecision.at == latest.c.latest_at),
        ).where(AlphaDecision.at >= utcnow() - timedelta(seconds=90))
    total = (await session.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    ordering = (
        (
            AlphaDecision.detail["edge"]["expected_profit"].as_float().desc().nulls_last(),
            AlphaDecision.at.desc(),
        )
        if current
        else (AlphaDecision.at.desc(), AlphaDecision.net_edge.desc())
    )
    rows = list(
        (await session.execute(q.order_by(*ordering).offset(offset).limit(limit))).scalars()
    )
    markets = {
        m.condition_id: m.question
        for m in (
            await session.execute(
                select(Market).where(Market.condition_id.in_({r.market for r in rows}))
            )
        ).scalars()
    }
    return {
        "total": total,
        "items": [
            {
                "id": r.id,
                "at": utc(r.at),
                "title": markets.get(r.market),
                "market": r.market,
                "asset": r.asset,
                "strategy": r.strategy,
                "action": r.action,
                "status": r.status,
                "net_edge": r.net_edge,
                "detail": r.detail,
                "explanation": decision_explanation(r),
            }
            for r in rows
        ],
    }


@router.get("/traders/{wallet}")
async def trader_intelligence(wallet: str, session=Depends(get_session)):
    rows = list(
        (
            await session.execute(
                select(Specialization)
                .where(Specialization.wallet == wallet)
                .order_by(Specialization.as_of.desc())
                .limit(1000)
            )
        ).scalars()
    )
    latest = {}
    for r in rows:
        latest.setdefault((r.category, r.horizon), r)
    return {
        "wallet": wallet,
        "status": "RESEARCH ESTIMATES" if latest else "INSUFFICIENT DATA",
        "items": [
            {
                "category": r.category,
                "horizon": r.horizon,
                "as_of": utc(r.as_of),
                "version": r.version,
                "evidence": r.evidence,
            }
            for r in latest.values()
        ],
    }


@router.get("/research")
async def research(session=Depends(get_session)):
    from app.alpha.research_view import model_report, sample_window

    coverage = (
        await session.execute(
            select(Markout.horizon, Markout.status, func.count(), func.avg(Markout.value)).group_by(
                Markout.horizon, Markout.status
            )
        )
    ).all()
    order_counts = (
        await session.execute(
            select(PaperOrderObservation.state, func.count()).group_by(PaperOrderObservation.state)
        )
    ).all()
    models = list(
        (
            await session.execute(
                select(ModelArtifact).order_by(ModelArtifact.created_at.desc()).limit(100)
            )
        ).scalars()
    )
    samples = list(
        (
            await session.execute(
                select(MarketSample).order_by(MarketSample.received_at.desc()).limit(1000)
            )
        ).scalars()
    )
    latencies = sorted((utc(s.received_at) - utc(s.source_at)).total_seconds() for s in samples)
    lags = sorted((utc(s.persisted_at) - utc(s.received_at)).total_seconds() for s in samples)
    window = sample_window(samples, utcnow())
    window["recorder"] = feed_view(await session.get(DataState, "feed:alpha_market"), 30)
    total, markets, first, last = (
        await session.execute(
            select(
                func.count(),
                func.count(func.distinct(MarketSample.market)),
                func.min(MarketSample.received_at),
                func.max(MarketSample.received_at),
            ).select_from(MarketSample)
        )
    ).one()
    import math

    def quantile(xs, q):
        return xs[max(0, math.ceil(q * len(xs)) - 1)] if xs else None

    return {
        "profitability": "INSUFFICIENT EVIDENCE",
        "recorded_data": {
            "samples": total,
            "markets": markets,
            "first_received_at": utc(first) if first else None,
            "last_received_at": utc(last) if last else None,
        },
        "sample_window": window,
        "markout_coverage": [
            {"horizon": h, "status": s, "count": n, "mean_signed_movement": v}
            for h, s, n, v in coverage
        ],
        "models": [model_report(m) for m in models],
        "model_readiness": {
            name: next((m.status for m in models if m.name == name), "INSUFFICIENT DATA")
            for name in (
                "markout_pilot",
                "markout",
                "fill_probability",
                "adverse_selection",
                "slippage",
                "fair_value",
            )
        },
        "maker_observations": dict(order_counts),
        "latency": {
            "sample_count": len(samples),
            "ingestion_median": quantile(latencies, 0.5),
            "ingestion_p95": quantile(latencies, 0.95),
            "persistence_median": quantile(lags, 0.5),
            "persistence_p95": quantile(lags, 0.95),
            "scope": "latest 1000 derived samples",
        },
        "calibration_status": "Requires frozen predictions and independent future outcomes",
        "warning": "Markout means mix selected/skipped directions and are not portfolio returns.",
    }


@router.get("/orders")
async def orders(session=Depends(get_session)):
    rows = list(
        (
            await session.execute(
                select(AlphaOrder).order_by(AlphaOrder.created_at.desc()).limit(100)
            )
        ).scalars()
    )
    return {
        "items": [
            {
                "id": r.id,
                "decision_id": r.decision_id,
                "state": r.state,
                "mode": r.mode,
                "at": utc(r.created_at),
                "detail": r.detail,
            }
            for r in rows
        ]
    }


class Execute(BaseModel):
    decision_id: str


@router.get("/markets")
async def market_board(
    search: str = Query("", max_length=100),
    min_price: float = Query(0.12, ge=0.01, le=0.95),
    max_price: float = Query(0.65, ge=0.01, le=0.95),
    offset: int = Query(0, ge=0),
    limit: int = Query(40, ge=1, le=100),
    session=Depends(get_session),
):
    from app.alpha.market_view import sports_quotes

    if min_price > max_price:
        raise HTTPException(422, "Minimum price must not exceed maximum price")
    now = utcnow()
    observed = await sports_quotes(session, now)
    items = [
        x
        for x in observed
        if min_price <= x["ask"] <= max_price
        and search.casefold() in (x["title"] + " " + x["outcome"]).casefold()
    ]
    return dict(
        items=items[offset : offset + limit],
        total=len(items),
        observed_outcomes=len(observed),
        fresh_outcomes=sum(x["fresh"] for x in observed),
        as_of=now,
        refresh_seconds=5,
        stream=feed_view(await session.get(DataState, "feed:alpha_market"), 30),
        verification=feed_view(await session.get(DataState, "feed:alpha_rest"), 20),
        scope="Selected sports markets; not the entire Polymarket catalog",
        recommendations=[],
        live_execution_available=False,
    )


@router.post("/execute", dependencies=[Depends(access)])
async def execute(body: Execute, session=Depends(get_session)):
    from app.alpha.execution import PaperExecutionProvider

    f = await canonical(session)
    if not f:
        raise HTTPException(409, "Set up paper capital first")
    fid = f.id
    await session.rollback()
    return await PaperExecutionProvider().execute(body.decision_id, fid)


@router.get("/paper/markets")
async def paper_markets(session=Depends(get_session)):
    from app.alpha.models import research_prediction

    now = utcnow()
    latest = (
        select(MarketSample.asset, func.max(MarketSample.received_at).label("at"))
        .where(MarketSample.category == "Sports")
        .group_by(MarketSample.asset)
        .subquery()
    )
    samples = list(
        (
            await session.execute(
                select(MarketSample)
                .join(
                    latest,
                    (MarketSample.asset == latest.c.asset)
                    & (MarketSample.received_at == latest.c.at),
                )
                .where(MarketSample.received_at >= now - timedelta(minutes=5))
                .order_by(MarketSample.market, MarketSample.outcome)
            )
        ).scalars()
    )
    pilot = (
        await session.execute(
            select(ModelArtifact)
            .where(ModelArtifact.name == "markout_pilot")
            .order_by(ModelArtifact.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    items = []
    for s in samples:
        stream = (
            await session.execute(
                select(MarketSample)
                .where(
                    MarketSample.asset == s.asset,
                    MarketSample.features["source"].as_string() == "polymarket_market_websocket",
                )
                .order_by(MarketSample.received_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        items.append(
            {
                "asset": s.asset,
                "market": s.market,
                "title": s.features.get("market_title"),
                "outcome": s.outcome,
                "bid": s.bid,
                "ask": s.ask,
                "observed_at": utc(s.received_at),
                "prediction": research_prediction(pilot, stream, now),
            }
        )
    # NBA collection is independent of the small general-purpose streaming universe.
    # Include only its exact matched outcomes with a recent official book receipt.
    nba = await session.get(DataState, "nba:board")
    seen = {item["asset"] for item in items}
    for game in nba.value.get("games", []) if nba else []:
        if game.get("error") or utc(game["game"]["at"]) <= now:
            continue
        for outcome in game.get("outcomes", []):
            if (
                outcome["asset"] in seen
                or not 0 <= (now - utc(outcome["quoted_at"])).total_seconds() <= 45
            ):
                continue
            items.append(
                {
                    "asset": outcome["asset"],
                    "market": game["condition"],
                    "title": game["game"]["away_name"] + " at " + game["game"]["home_name"],
                    "outcome": outcome["outcome"],
                    "bid": outcome["bid"],
                    "ask": outcome["ask"],
                    "observed_at": utc(outcome["quoted_at"]),
                    "prediction": None,
                }
            )
            seen.add(outcome["asset"])
    return {
        "items": items,
        "mode": "PAPER EXPERIMENT",
        "recommendations": [],
        "note": (
            "No validated model recommendations currently. Choose an outcome to test "
            "the paper workflow; every submission refreshes official execution data."
        ),
    }


class PaperPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    asset: str | None = Field(None, max_length=80)
    budget: float = Field(10, gt=0, le=100000)
    position_id: int | None = Field(None, gt=0)


class PaperSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str = Field(pattern="^[0-9a-f]{32}$")


@router.post("/paper/preview", dependencies=[Depends(access)])
async def paper_preview(body: PaperPreview, session=Depends(get_session)):
    from app.alpha.paper_lab import preview

    f = await canonical(session)
    if not f:
        raise HTTPException(409, "Initialize the paper account first")
    fid = f.id
    await session.rollback()
    try:
        return await preview(fid, **body.model_dump())
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Official quote unavailable: {type(exc).__name__}") from exc


@router.post("/paper/submit", dependencies=[Depends(access)])
async def paper_submit(body: PaperSubmit, session=Depends(get_session)):
    from app.alpha.paper_lab import execute

    f = await canonical(session)
    if not f:
        raise HTTPException(409, "Initialize the paper account first")
    fid = f.id
    await session.rollback()
    try:
        return await execute(body.ticket_id, fid)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            502,
            (
                f"Paper submission unavailable: {type(exc).__name__}; "
                "retrying the same preview is idempotent"
            ),
        ) from exc


@router.get("/nba")
async def nba_view(session=Depends(get_session)):
    from app.nba.service import view

    return await view(session)
