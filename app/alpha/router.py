"""Unified candidate evaluation. Every candidate, including skips, is persisted."""

from datetime import timedelta

from sqlalchemy import func, select

from app.alpha.edge import complete_set, directional_edge, route_options
from app.alpha.feed import digest
from app.alpha.intelligence import smart_flow
from app.alpha.models import feature_vector, predict
from app.alpha.orders import observe_orders
from app.config import settings
from app.copying.simulator import FeeSchedule, evidence_time
from app.db.alpha import (
    AlphaDecision,
    MarketDefinition,
    MarketSample,
    MarkoutAnchor,
    ModelArtifact,
    PaperOrderObservation,
)
from app.db.base import utcnow
from app.db.evidence import DataState
from app.db.session import SessionLocal
from app.scoring.skill import utc
from app.services.health import feed_update


async def evaluate_cycle(now=None):
    if settings.use_fixtures or not settings.alpha_enabled:
        return {"status": "DISABLED"}
    realtime = now is None
    now = utc(now or utcnow())
    async with SessionLocal() as session:
        latest = (
            select(MarketSample.asset, func.max(MarketSample.received_at).label("at"))
            .where(MarketSample.persisted_at <= now)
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
                    .where(MarketSample.received_at >= now - timedelta(minutes=2))
                )
            ).scalars()
        )
        definitions = {
            d.market: d for d in (await session.execute(select(MarketDefinition))).scalars()
        }
        models = list(
            (
                await session.execute(
                    select(ModelArtifact)
                    .where(ModelArtifact.enabled.is_(True), ModelArtifact.created_at <= now)
                    .order_by(ModelArtifact.created_at.desc())
                )
            ).scalars()
        )
        grouped = {}
        candidates = []
        control = await session.get(DataState, "copy_control")
        paused = control is None or control.value.get("paused", True)
        for sample in samples:
            grouped.setdefault(sample.market, []).append(sample)
            definition = definitions.get(sample.market)
            tokens = definition.proof.get("contract", {}).get("tokens", []) if definition else []
            token_ids = {str(t.get("token_id")) for t in tokens}
            opposite = (
                next(iter(token_ids - {sample.asset}), None)
                if len(token_ids) == 2 and sample.asset in token_ids
                else None
            )
            flow = await smart_flow(
                session, sample.asset, sample.category, now, opposite_asset=opposite
            )
            vector = feature_vector(sample, flow)
            model = next(
                (
                    m
                    for m in models
                    if m.name == "markout" and m.category == sample.category and m.horizon == 30
                ),
                None,
            )
            forecast = predict(model, vector, now, sample.category, 30)
            definition = definitions.get(sample.market)
            fee = None
            if definition and 0 <= (now - utc(definition.observed_at)).total_seconds() <= 300:
                try:
                    fd = definition.proof["fee"]["fd"]
                    fee = FeeSchedule(float(fd["r"]), float(fd["e"]))
                except (KeyError, ValueError, TypeError):
                    pass
            edge = directional_edge(
                sample, forecast, fee, buffer=settings.alpha_risk_buffer_per_share
            )
            choice = route_options(edge.get("expected_profit"))
            try:
                quote_time = evidence_time(sample.book)
            except (ValueError, KeyError, TypeError):
                quote_time = now - timedelta(days=1)
            fresh = 0 <= (now - quote_time).total_seconds() <= settings.alpha_quote_age_seconds
            status = "GLOBALLY PAUSED" if paused else "STALE DATA" if not fresh else edge["status"]
            # Forecast alone is insufficient until executable-size/exit/provider risk is approved.
            action = (
                "WAIT" if edge.get("net_edge", 0) and edge["net_edge"] > 0 and fresh else "SKIP"
            )
            details = dict(
                sample_id=sample.id,
                title=sample.features.get("market_title"),
                outcome=sample.outcome,
                features=vector,
                feature_names=list(__import__("app.alpha.models", fromlist=["FEATURES"]).FEATURES),
                features_known_at=now.isoformat(),
                source_at=utc(sample.source_at).isoformat(),
                received_at=utc(sample.received_at).isoformat(),
                bid=sample.bid,
                ask=sample.ask,
                midpoint=sample.midpoint,
                microstructure=sample.features,
                smart_money=flow,
                prediction=forecast,
                edge=edge,
                execution=choice,
                capacity=None,
                predicted_fill_probability=None,
                predicted_adverse_selection=None,
                risk={"global_paused": paused, "fresh": fresh, "approval": "OBSERVATION ONLY"},
                model_versions={
                    "router": "alpha-router-v1",
                    "features": "microstructure-v1",
                    "markout": forecast.get("model_id"),
                    "consensus": flow["version"],
                },
                fee={"rate": fee.rate, "exponent": fee.exponent} if fee else None,
                category=sample.category,
                reason=edge.get("reason"),
                horizon=30,
            )
            candidates.append(
                (sample, "SMART_MONEY_DIRECTIONAL", action, status, edge.get("net_edge"), details)
            )
        for market, pair in grouped.items():
            if len(pair) != 2:
                continue
            edge = complete_set(
                pair, definitions.get(market), now=now, buffer=settings.alpha_risk_buffer_per_share
            )
            action = (
                "WAIT" if edge.get("expected_profit", 0) > settings.alpha_min_profit_usd else "SKIP"
            )
            candidates.append(
                (
                    pair[0],
                    "ARBITRAGE",
                    action,
                    "GLOBALLY PAUSED" if paused else edge["status"],
                    edge.get("net_edge"),
                    dict(
                        edge=edge,
                        sample_ids=[s.id for s in pair],
                        bid=pair[0].bid,
                        ask=pair[0].ask,
                        outcome="Complete set",
                        category=pair[0].category,
                        model_versions={
                            "arbitrage": "verified-complete-set-v1",
                            "router": "alpha-router-v1",
                        },
                        risk={"global_paused": paused, "atomic_live_execution": False},
                        features_known_at=now.isoformat(),
                        reason=edge["reason"],
                    ),
                )
            )
        # Net expected dollars at examined size. No probability/confidence multipliers.
        candidates.sort(key=lambda c: c[5]["edge"].get("expected_profit") or -1e30, reverse=True)
        saved = []
        for rank, (sample, strategy, action, status, net, detail) in enumerate(candidates, 1):
            ready = utcnow() if realtime else now
            ready = max(now, ready)
            detail["evaluation_started_at"] = now.isoformat()
            detail["decision_ready_at"] = ready.isoformat()
            detail["calculation_seconds"] = (ready - now).total_seconds()
            key = digest(
                [strategy, sample.asset, int(now.timestamp() / settings.alpha_decision_seconds)]
            )
            if await session.get(AlphaDecision, key):
                continue
            detail["router_rank"] = rank
            session.add(
                AlphaDecision(
                    id=key,
                    at=ready,
                    market=sample.market,
                    asset=sample.asset,
                    strategy=strategy,
                    action=action,
                    status=status,
                    net_edge=net,
                    detail=detail,
                )
            )
            # A complete-set outcome has one label per leg; never assign binary payout to a basket.
            anchor_samples = grouped[sample.market] if strategy == "ARBITRAGE" else [sample]
            for leg in anchor_samples:
                session.add(
                    MarkoutAnchor(
                        id="decision:" + digest([key, leg.asset]),
                        kind="DECISION",
                        asset=leg.asset,
                        market=leg.market,
                        category=leg.category,
                        side=detail["edge"].get("side", "BUY"),
                        event_at=ready,
                        known_at=ready,
                        price=leg.midpoint,
                        features={
                            "decision_id": key,
                            "sample_id": leg.id,
                            "action": action,
                            "reference": "midpoint label; not an executable entry",
                        },
                    )
                )
            if (
                strategy == "SMART_MONEY_DIRECTIONAL"
                and detail["risk"]["fresh"]
                and sample.features.get("source") == "polymarket_market_websocket"
            ):
                # Observe simple maker baseline even for skipped trades; no ledger debit.
                qty = max(5, min(10, 5 / sample.bid))
                session.add(
                    PaperOrderObservation(
                        id=digest([key, "maker"]),
                        decision_id=key,
                        asset=sample.asset,
                        side="BUY",
                        placed_at=ready,
                        expires_at=ready + timedelta(seconds=30),
                        limit_price=sample.bid,
                        shares=qty,
                        queue_ahead=sample.features["bid_depth_1"],
                        state="OBSERVING",
                        detail={
                            "connection": sample.connection,
                            "market": sample.market,
                            "category": sample.category,
                            "features": detail,
                            "prediction": None,
                            "mode": "OBSERVATIONAL ONLY; no portfolio order",
                            "queue_assumption": "visible bid size ahead; cancellations ignored",
                        },
                    )
                )
            saved.append(key)
        await session.commit()
        await observe_orders(session, now)
        await session.commit()
    await feed_update(
        "alpha_router",
        status="CONNECTED",
        source="alpha-router-v1",
        decisions=len(saved),
        markets=len(grouped),
        execution="paper only; gated",
    )
    return {"decisions": len(saved), "markets": len(grouped), "ids": saved}
