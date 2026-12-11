"""Offline audit of immutable NBA paper evidence; never fits or changes a strategy."""

import argparse
import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

from app.nba.edge import forward_summary, settlement
from app.nba.journal import validate
from app.nba.model import timestamp


def close(actual, expected, label):
    if not math.isfinite(actual) or not math.isclose(actual, expected, abs_tol=1e-7):
        raise ValueError("Inconsistent " + label)


def score(rows):
    result = {"games": len(rows)}
    for name in ("model", "market"):
        result[name + "_log_loss"] = (
            mean(
                -math.log(max(1e-8, min(1 - 1e-8, r[name] if r["home_won"] else 1 - r[name])))
                for r in rows
            )
            if rows
            else None
        )
        result[name + "_brier"] = (
            mean((r[name] - r["home_won"]) ** 2 for r in rows) if rows else None
        )
    return result


def bet_summary(rows):
    settled = [r for r in rows if r["pnl"] is not None]
    cost = sum(r["cost"] for r in settled)
    pnl = sum(r["pnl"] for r in settled)
    fees = sum(r["fees"] for r in settled)
    return dict(
        entries=len(rows),
        settled_bets=len(settled),
        wins=sum(r["won"] for r in settled),
        losses=sum(not r["won"] for r in settled),
        pending_bets=len(rows) - len(settled),
        pending_stake=sum(r["cost"] for r in rows if r["pnl"] is None),
        settled_stake=cost,
        realized_pnl=pnl,
        settled_roi=pnl / cost if cost else None,
        fees=fees,
        slippage_cost_same_shares=sum(r["slippage_cost"] for r in settled),
        pnl_without_fees_same_shares=pnl + fees,
        model_expected_wins=sum(r["probability"] for r in settled),
        market_expected_wins=sum(r["market_probability"] for r in settled),
        model_expected_pnl=sum(r["expected_pnl"] for r in settled),
        confirmed_lineup_entries=sum(r["lineups_confirmed"] for r in rows),
        complete_official_entries=sum(r["official_complete"] for r in rows),
    )


def audit(payload):
    records = {r["key"]: r["value"] for r in validate(payload)}
    observations = {k: v for k, v in records.items() if k.startswith("nba:f:")}
    settlements = {
        k.replace("nba:s:", "nba:f:", 1): v for k, v in records.items() if k.startswith("nba:s:")
    }
    if settlements.keys() - observations.keys():
        raise ValueError("Settlement without a frozen forecast")
    grouped, seen = defaultdict(dict), set()
    for key, frozen in observations.items():
        identity = (frozen["policy"], frozen["model_id"], frozen["game"]["id"])
        if identity in seen:
            raise ValueError("Duplicate policy/model/game")
        seen.add(identity)
        grouped[identity[:2]][key] = frozen
    output = []
    for (policy, model), cohort in sorted(grouped.items()):
        bets, scores = [], []
        for key, frozen in sorted(cohort.items(), key=lambda x: (x[1]["game"]["at"], x[0])):
            result = settlements.get(key)
            outcomes = frozen["outcomes"]
            assets = [o["asset"] for o in outcomes]
            if len(assets) != 2 or len(set(assets)) != 2:
                raise ValueError("Ambiguous frozen outcomes")
            selected = next((o for o in outcomes if o["asset"] == frozen["selected_asset"]), None)
            if frozen["selected_asset"] is not None and selected is None:
                raise ValueError("Selected asset missing from outcomes")
            if result:
                recomputed = settlement(frozen, result["raw"])
                if not recomputed or result["source"] != "official_clob_resolution":
                    raise ValueError("Invalid official settlement evidence")
                for field in ("cost", "pnl", "market_home_probability"):
                    close(result[field], recomputed[field], field)
                for field in ("winning_asset", "home_won"):
                    if result[field] != recomputed[field]:
                        raise ValueError("Inconsistent " + field)
                scores.append(
                    dict(
                        game_id=frozen["game"]["id"],
                        model=frozen["home_probability"],
                        market=result["market_home_probability"],
                        home_won=int(result["home_won"]),
                    )
                )
            if selected is None:
                continue
            fill = selected["fill"]
            close(selected["cost"], fill["notional"] + fill["fees"], "entry cost")
            close(selected["break_even"], selected["cost"] / fill["shares"], "break even")
            close(
                selected["conditional_profit"],
                selected["probability"] * fill["shares"] - selected["cost"],
                "conditional profit",
            )
            close(
                selected["probability"],
                frozen["home_probability"]
                if selected["side"] == "home"
                else 1 - frozen["home_probability"],
                "outcome probability",
            )
            availability = frozen["availability"]
            teams = availability.get("teams", [])
            bets.append(
                dict(
                    game_id=frozen["game"]["id"],
                    day=timestamp(frozen["game"]["at"])
                    .astimezone(ZoneInfo("America/Chicago"))
                    .date()
                    .isoformat(),
                    matchup=frozen["game"]["away_name"] + " @ " + frozen["game"]["home_name"],
                    outcome=selected["outcome"],
                    frozen_at=frozen["frozen_at"],
                    probability=selected["probability"],
                    market_probability=selected["midpoint"] / sum(o["midpoint"] for o in outcomes),
                    ask=selected["ask"],
                    break_even=selected["break_even"],
                    expected_pnl=selected["conditional_profit"],
                    cost=selected["cost"],
                    shares=fill["shares"],
                    fees=fill["fees"],
                    slippage_cost=sum(
                        level["shares"] * (level["price"] - level["raw_price"])
                        for level in fill["levels"]
                    ),
                    pnl=result["pnl"] if result else None,
                    won=selected["asset"] == result["winning_asset"] if result else None,
                    lineups_confirmed=availability.get("lineups_confirmed") is True,
                    official_complete=len(teams) == 2
                    and all((t.get("official") or {}).get("status") == "SUBMITTED" for t in teams),
                )
            )
        days = {
            day: bet_summary([b for b in bets if b["day"] == day])
            for day in sorted({b["day"] for b in bets})
        }
        # End-of-day realized-only drawdown: pending positions have no assumed valuation.
        profit = peak = drawdown = 0.0
        for day in days.values():
            profit += day["realized_pnl"]
            peak = max(peak, profit)
            drawdown = max(drawdown, peak - profit)
        output.append(
            dict(
                policy=policy,
                model_id=model,
                forward=forward_summary(cohort, settlements),
                scoring=score(scores),
                bets=bet_summary(bets),
                by_day=days,
                realized_daily_max_drawdown=drawdown,
                entries=bets,
                resolved_forecasts=scores,
            )
        )
    return dict(
        generated_at=datetime.now(UTC).isoformat(),
        source_sha256=payload["sha256"],
        models=output,
        notes=[
            "Retrospective diagnosis, not an untouched test of any proposed adjustment.",
            "Proper scores include resolved no-bet forecasts; bet ROI excludes pending entries.",
            "Models and policies are alternative cohorts, never pooled bankrolls.",
            "Fee removal holds shares fixed; it is not a resized no-fee strategy backtest.",
            "Date-block intervals have few dates and do not remove team dependence.",
            "Coverage counts use saved evidence; missing lineups are not inferred as confirmed.",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = audit(json.loads(args.journal.read_text()))
    with args.out.open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(f"Verified {len(result['models'])} model/policy cohorts; wrote {args.out}")


if __name__ == "__main__":
    main()
