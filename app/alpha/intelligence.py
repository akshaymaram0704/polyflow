"""Descriptive specialization and independence-aware flow; neither is fair probability."""

import math
import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select

from app.db.alpha import Markout, MarkoutAnchor, Specialization
from app.db.base import utcnow
from app.db.product import LeaderEvent
from app.db.session import SessionLocal
from app.scoring.skill import utc

VERSION = "market-grouped-zero-prior-v1-unvalidated"


def estimate(rows):
    """One average per condition, avoiding artificial sample growth from split fills.

    Zero-centered normal prior with 20 equivalent observations and 0.05 SD.
    Fixed research assumptions, not fitted probabilities or calibrated intervals.
    Related conditions and common news shocks can still reduce effective evidence.
    """
    grouped = defaultdict(list)
    for row in rows:
        if row.get("value") is not None and math.isfinite(row["value"]):
            grouped[row["market"]].append(row["value"])
    values = [statistics.fmean(v) for v in grouped.values()]
    n = len(values)
    mean = statistics.fmean(values) if values else None
    sd = statistics.stdev(values) if n > 1 else 0.05
    weight = n / (n + 20)
    posterior = weight * mean if n else None
    se = math.sqrt((n * sd**2 + 20 * 0.05**2) / (n + 20) ** 2)
    lower = posterior - 1.645 * se if n else None
    eligible = n >= 20
    score = 100 / (1 + math.exp(-max(-60, min(60, lower / 0.01)))) if eligible else None
    return dict(
        status="RESEARCH ESTIMATE" if eligible else "INSUFFICIENT DATA",
        version=VERSION,
        independent_market_groups=n,
        observations=sum(map(len, grouped.values())),
        mean=mean,
        median=statistics.median(values) if n else None,
        positive_frequency=sum(x > 0 for x in values) / n if n else None,
        dispersion=sd if n > 1 else None,
        mean_over_sd=mean / sd if n and sd else None,
        posterior_mean=posterior,
        lower=lower,
        uncertainty=se if n else None,
        evidence_weight=weight,
        information_edge_score=score,
        confidence_status="UNCALIBRATED; cross-market dependence unresolved",
        min_markets=20,
        prior_markets=20,
        prior_sd=0.05,
    )


async def update_specializations(now=None):
    now = utc(now or utcnow())
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(MarkoutAnchor, Markout)
                .join(Markout)
                .where(
                    MarkoutAnchor.kind == "TRADER_TRADE",
                    Markout.known_at <= now,
                    MarkoutAnchor.known_at <= now,
                    Markout.value.is_not(None),
                    MarkoutAnchor.event_at >= now - timedelta(days=90),
                )
            )
        ).all()
        groups = defaultdict(list)
        for a, m in rows:
            groups[(a.wallet, a.category, m.horizon)].append({"market": a.market, "value": m.value})
        for (wallet, category, horizon), group in groups.items():
            session.add(
                Specialization(
                    wallet=wallet,
                    category=category,
                    horizon=horizon,
                    as_of=now,
                    version=VERSION,
                    evidence=estimate(group),
                )
            )
        await session.commit()
    return len(groups)


async def historical_category_evidence(now=None):
    """Reuse realized Quant evidence per known category; never label it timing skill.

    These are current research estimates using metadata available now. They must not
    be backdated into historical features. Unknown category histories remain unknown.
    """
    import asyncio

    from app.db.evidence import RealizedObservation
    from app.db.models import Market
    from app.db.product import TrackedTrader
    from app.scoring.skill import skill_score

    now = utc(now or utcnow())
    async with SessionLocal() as session:
        wallets = list(
            (
                await session.execute(
                    select(TrackedTrader.wallet).where(TrackedTrader.enabled.is_(True))
                )
            ).scalars()
        )
        categories = {
            m.condition_id: m.category or "unknown"
            for m in (await session.execute(select(Market))).scalars()
        }
    count = 0
    for wallet in wallets:
        async with SessionLocal() as session:
            observations = list(
                (
                    await session.execute(
                        select(RealizedObservation).where(
                            RealizedObservation.wallet == wallet,
                            RealizedObservation.known_at <= now,
                        )
                    )
                ).scalars()
            )
        groups = defaultdict(list)
        for o in observations:
            groups[categories.get(o.condition_id, "unknown")].append(
                {
                    "condition_id": o.condition_id,
                    "asset": o.asset,
                    "event_at": o.event_at,
                    "known_at": o.known_at,
                    "cost": o.cost,
                    "pnl": o.pnl,
                }
            )
        for category, rows in groups.items():
            evidence = await asyncio.to_thread(skill_score, rows, now)
            evidence = {
                **evidence,
                "status": "UNVALIDATED CLOSED-RETURN EVIDENCE"
                if evidence["eligible"]
                else "INSUFFICIENT DATA",
                "resolution_evidence_score": evidence["score"],
                "information_edge_score": None,
                "independent_market_groups": evidence["markets"],
                "mean": None,
                "category_known_at": now.isoformat(),
                "interpretation": "closed return evidence; not resolution accuracy or timing alpha",
            }
            async with SessionLocal() as session:
                session.add(
                    Specialization(
                        wallet=wallet,
                        category=category,
                        horizon=-2,
                        as_of=now,
                        version=evidence["model_version"],
                        evidence=evidence,
                    )
                )
                await session.commit()
            count += 1
    return count


def independence(events, wallets):
    """Connected components of repeated co-trading. Unknown wallets share one cluster.

    Each wallet contributes at most once per market/direction. >=10 distinct markets
    on both sides required. >=0.6 directional overlap OR >=0.5 timed overlap links.
    Thresholds are conservative research parameters, not evidence of common ownership.
    """
    patterns, timed = defaultdict(set), defaultdict(set)
    for e in events:
        patterns[e["wallet"]].add((e["market"], e["asset"], e["side"]))
        timed[e["wallet"]].add(
            (e["market"], e["asset"], e["side"], int(utc(e["at"]).timestamp() / 10))
        )
    parent = {w: w for w in wallets}

    def root(w):
        while parent[w] != w:
            w = parent[w]
        return w

    unknown = [w for w in wallets if len({x[0] for x in patterns[w]}) < 10]
    for w in unknown[1:]:
        parent[root(w)] = root(unknown[0])
    links = []
    for i, a in enumerate(wallets):
        for b in wallets[i + 1 :]:
            if a in unknown or b in unknown:
                continue
            overlap = len(patterns[a] & patterns[b]) / len(patterns[a] | patterns[b])
            timing = len(timed[a] & timed[b]) / max(1, len(timed[a] | timed[b]))
            if overlap >= 0.6 or timing >= 0.5:
                parent[root(a)] = root(b)
                links.append(
                    {"a": a, "b": b, "directional_overlap": overlap, "timing_overlap": timing}
                )
    groups = defaultdict(list)
    for w in wallets:
        groups[root(w)].append(w)
    return {w: 1 / len(groups[root(w)]) for w in wallets}, list(groups.values()), links, unknown


def consensus(flows, historical, skills):
    wallets = sorted({e["wallet"] for e in flows})
    weights, clusters, links, unknown = independence(historical, wallets)
    net = defaultdict(float)
    for e in flows:
        net[e["wallet"]] += (1 if e["side"] == "BUY" else -1) * e["size"] * e["price"]
    components = []
    for w in wallets:
        evidence = skills.get(w, {})
        # Magnitude expresses observed timing advantage in dollars/share, not probability.
        strength = (
            max(0, evidence.get("lower") or 0)
            if evidence.get("information_edge_score") is not None
            else 0
        )
        direction = 1 if net[w] > 0 else -1 if net[w] < 0 else 0
        components.append(
            dict(
                wallet=w,
                direction=direction,
                net_notional=net[w],
                independence_weight=weights[w],
                evidence=evidence,
                weight=strength * weights[w],
                contribution=direction * strength * weights[w],
            )
        )
    denom = sum(c["weight"] for c in components)
    return dict(
        status="RESEARCH SIGNAL" if denom else "INSUFFICIENT DATA",
        pressure=sum(c["contribution"] for c in components) / denom if denom else None,
        skilled_buying=sum(c["direction"] > 0 and c["weight"] > 0 for c in components),
        skilled_selling=sum(c["direction"] < 0 and c["weight"] > 0 for c in components),
        net_observed_notional=sum(net.values()),
        components=components,
        clusters=clusters,
        links=links,
        unknown_independence=unknown,
        method="signed net wallet flow, positive shrunken markout lower estimate / cluster size",
        fair_probability=None,
        version="consensus-v1-unvalidated",
    )


async def smart_flow(session, asset, category, at, horizon=30, opposite_asset=None):
    rows = list(
        (
            await session.execute(
                select(LeaderEvent)
                .where(
                    LeaderEvent.detected_at <= at,
                    LeaderEvent.event_at <= at,
                    LeaderEvent.event_at >= at - timedelta(days=7),
                )
                .order_by(LeaderEvent.event_at.desc())
                .limit(20000)
            )
        ).scalars()
    )
    history = [
        dict(
            wallet=e.wallet,
            market=e.condition_id,
            asset=e.asset,
            side=e.side,
            at=e.event_at,
            size=e.size,
            price=e.price,
        )
        for e in rows
    ]
    flows = [
        e
        for e in history
        if e["asset"] in {asset, opposite_asset} and utc(e["at"]) >= at - timedelta(seconds=60)
    ]
    flows = [
        {**e, "side": ("SELL" if e["side"] == "BUY" else "BUY")}
        if e["asset"] == opposite_asset
        else e
        for e in flows
    ]
    specs = list(
        (
            await session.execute(
                select(Specialization)
                .where(
                    Specialization.wallet.in_({e["wallet"] for e in flows}),
                    Specialization.category == category,
                    Specialization.horizon == horizon,
                    Specialization.as_of <= at,
                )
                .order_by(Specialization.as_of.desc())
            )
        ).scalars()
    )
    skills = {}
    for s in specs:
        skills.setdefault(s.wallet, s.evidence)
    result = consensus(flows, history, skills)
    result["opposite_asset_normalized"] = opposite_asset
    return result
