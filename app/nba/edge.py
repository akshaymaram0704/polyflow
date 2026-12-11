"""Executable cost comparisons, isolated from any trading recommendation engine."""

import math
from dataclasses import asdict

from app.copying.simulator import evidence_time, simulate_fill
from app.nba.bankroll import PLAN, POLICY
from app.nba.model import timestamp
from app.nba.sources import digest


def compare(probability, book, fee, now):
    if not math.isfinite(probability) or not 0 < probability < 1:
        raise ValueError("Invalid NBA probability")
    bid = max(float(x["price"]) for x in book["bids"])
    ask = min(float(x["price"]) for x in book["asks"])
    if not all(math.isfinite(p) and 0 < p < 1 for p in (bid, ask)):
        raise ValueError("Invalid NBA book touch")
    fee.per_share(ask)  # Validate before including the fee parameters in JSON evidence.
    fill = simulate_fill(
        book,
        side="BUY",
        budget=PLAN["entry_budget"],
        shares_limit=1e6,
        limit_price=min(0.999, ask + 0.03),
        fee=fee,
        execution_at=now,
        max_age=10,
        participation=0.1,
        slippage_bps=10,
    )
    cost = fill.notional + fill.fees
    breakeven = cost / fill.shares if fill.shares else None
    blockers = []
    if not fill.shares:
        blockers.append(fill.reason)
    if ask - bid > 0.03000001:
        blockers.append("Spread exceeds 3 cents")
    # Six-decimal share precision can leave less than one microdollar unspent.
    if cost < PLAN["minimum_stake"] - 1e-6:
        blockers.append("Insufficient depth for the $20 minimum including fees")
    if cost > PLAN["maximum_stake"]:
        blockers.append("Cost exceeds the $100 stake ceiling")
    if not 0.12 <= ask <= 0.65:
        blockers.append("Outside the 12–65 cent research range")
    if breakeven is not None and probability - breakeven < 0.03:
        blockers.append("Less than 3 percentage points above break-even")
    return dict(
        probability=probability,
        entry_budget=PLAN["entry_budget"],
        bid=bid,
        ask=ask,
        midpoint=(bid + ask) / 2,
        break_even=breakeven,
        conditional_edge=probability - breakeven if breakeven is not None else None,
        conditional_profit=probability * fill.shares - cost if fill.shares else None,
        fill=asdict(fill),
        fee=asdict(fee),
        cost=cost,
        quoted_at=evidence_time(book).isoformat(),
        cost_qualified=not blockers,
        blockers=blockers,
    )


def freeze_candidate(row, now, *, window=(900, 1800)):
    """One observation per game in a predeclared window, including no-bet outcomes."""
    seconds = (timestamp(row["game"]["at"]) - now).total_seconds()
    outcomes = row.get("outcomes", [])
    if not window[0] <= seconds <= window[1] or len(outcomes) != 2 or row.get("error"):
        return None
    if any(
        not 0 < o["bid"] < o["ask"] < 1
        or not 0 <= (now - timestamp(o["quoted_at"])).total_seconds() <= 10
        for o in outcomes
    ):
        return None
    eligible = [o for o in outcomes if o["cost_qualified"]]
    selected = (
        max(eligible, key=lambda o: (o["conditional_profit"], o["asset"])) if eligible else None
    )
    return dict(
        policy=POLICY,
        model_id=row["model_id"],
        game=row["game"],
        condition=row["condition"],
        rules_sha256=row["rules_sha256"],
        frozen_at=now.isoformat(),
        home_probability=row["home_probability"],
        outcomes=outcomes,
        selected_asset=selected["asset"] if selected else None,
        availability=row["availability"],
        sources=row.get("sources", {}),
        recommendation=False,
    )


def settlement(frozen, resolution):
    """No inferred payout from ESPN scores or last-traded prices."""
    if (
        resolution.get("condition_id") != frozen["condition"]
        or resolution.get("closed") is not True
    ):
        return None
    if digest(resolution.get("description")) != frozen["rules_sha256"]:
        return None
    tokens = resolution.get("tokens", [])
    if {str(t.get("token_id")) for t in tokens} != {o["asset"] for o in frozen["outcomes"]}:
        return None
    winners = [str(t["token_id"]) for t in tokens if t.get("winner") is True]
    if len(winners) != 1:
        return None  # void/split/ambiguous outcomes require explicit payout evidence
    selected = next((o for o in frozen["outcomes"] if o["asset"] == frozen["selected_asset"]), None)
    home = next(o for o in frozen["outcomes"] if o["side"] == "home")
    mids = sum(o["midpoint"] for o in frozen["outcomes"])
    return dict(
        winning_asset=winners[0],
        home_won=home["asset"] == winners[0],
        market_home_probability=home["midpoint"] / mids,
        pnl=(selected["fill"]["shares"] if selected["asset"] == winners[0] else 0)
        - selected["cost"]
        if selected
        else 0,
        cost=selected["cost"] if selected else 0,
        source="official_clob_resolution",
        raw=resolution,
    )


def forward_summary(observations, settlements):
    """One game per frozen policy/model; unresolved observations stay in the denominator."""
    import random
    from collections import defaultdict
    from zoneinfo import ZoneInfo

    pairs = [(r, settlements[k]) for k, r in observations.items() if k in settlements]
    blocks = defaultdict(list)
    for frozen, result in pairs:
        p = max(1e-8, min(1 - 1e-8, frozen["home_probability"]))
        q = max(1e-8, min(1 - 1e-8, result["market_home_probability"]))
        y = int(result["home_won"])
        improvement = -(y * math.log(q) + (1 - y) * math.log(1 - q)) + (
            y * math.log(p) + (1 - y) * math.log(1 - p)
        )
        day = (
            timestamp(frozen["game"]["at"])
            .astimezone(ZoneInfo("America/New_York"))
            .date()
            .isoformat()
        )
        blocks[day].append((result["pnl"], improvement))
    intervals = None
    if len(blocks) >= 2:
        rng = random.Random(7)
        values = list(blocks.values())
        samples = [[], []]
        for _ in range(2000):
            selected = [row for block in rng.choices(values, k=len(values)) for row in block]
            for i in range(2):
                samples[i].append(sum(v[i] for v in selected) / len(selected))
        intervals = {
            name: [sorted(sample)[49], sorted(sample)[1949]]
            for name, sample in zip(["pnl_per_game", "log_loss_improvement"], samples, strict=True)
        }
    return dict(
        frozen_games=len(observations),
        settled_games=len(pairs),
        unresolved_games=len(observations) - len(pairs),
        settled_dates=len(blocks),
        cost=sum(r["cost"] for _, r in pairs),
        pnl=sum(r["pnl"] for _, r in pairs),
        date_block_intervals=intervals,
        promotion_enabled=False,
    )
