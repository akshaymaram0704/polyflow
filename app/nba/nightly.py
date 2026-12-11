"""Per-night accounting of the immutable NBA research journal, including omissions."""

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from app.nba import bankroll
from app.nba.model import timestamp


def game_day(game):
    return timestamp(game["at"]).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def overall(observations, settlements, models):
    """All-time results for each alternative model, beyond the initial seven-day card."""
    result = []
    for model in models:
        entries = {
            k: r
            for k, r in observations.items()
            if r["model_id"] == model["id"]
            and r.get("policy") == bankroll.POLICY
            and r.get("selected_asset")
        }
        resolved = [(r, settlements[k]) for k, r in entries.items() if k in settlements]
        wins = sum(r["selected_asset"] == s["winning_asset"] for r, s in resolved)
        result.append(
            dict(
                model=model["label"],
                model_id=model["id"],
                bets=len(entries),
                wins=wins,
                losses=len(resolved) - wins,
                pending_bets=len(entries) - len(resolved),
                bankroll=bankroll.balance(observations, settlements, model["id"]),
            )
        )
    return result


def update_slate(previous, games, comparisons, now):
    """Track coverage before outcomes are known; never erase a previously observed game."""
    slate = dict(previous or {})
    saved = dict(slate.get("games", {}))
    for game in games:
        saved[game["id"]] = {
            **saved.get(game["id"], {}),
            "game": game,
            "observed_at": now.isoformat(),
        }
    for row in comparisons:
        gid = row["game"]["id"]
        if gid not in saved:
            continue
        remaining = (timestamp(row["game"]["at"]) - now).total_seconds()
        if 900 <= remaining <= 1800:
            candidate = row.get("challenger", {})
            saved[gid]["window_attempt"] = {
                **saved[gid].get("window_attempt", {}),
                "at": now.isoformat(),
                "baseline_reason": row.get("error") or "No valid fresh paired quote captured",
                "availability_reason": candidate.get("reason")
                or row.get("error")
                or "No valid fresh paired quote captured",
            }
        if 300 <= remaining <= 900:
            saved[gid]["window_attempt"] = {
                **saved[gid].get("window_attempt", {}),
                "market_reason": row.get("market_challenger", {}).get("reason")
                or row.get("error")
                or "No confirmed fresh paired quote captured",
                "market_at": now.isoformat(),
            }
    return {
        **slate,
        "games": saved,
        "updated_at": now.isoformat(),
        "first_observed_at": slate.get("first_observed_at", now.isoformat()),
    }


def report(day, slate, observations, settlements, models, now):
    """P&L is realized only from recorded entry costs and official CLOB settlements."""
    summaries = []
    plan = slate.get("paper_plan")
    games = {gid: value["game"] for gid, value in slate.get("games", {}).items()}
    for model in models:
        window = model.get("window_seconds", [900, 1800])
        frozen = {
            r["game"]["id"]: (key, r)
            for key, r in observations.items()
            if r["model_id"] == model["id"]
            and game_day(r["game"]) == day
            and (not plan or r.get("policy") == plan["policy"])
        }
        # The journal remains visible even if schedule collection missed a later restart.
        cohort = {**games, **{gid: r["game"] for gid, (_, r) in frozen.items()}}
        rows = []
        for gid, game in sorted(cohort.items(), key=lambda item: (item[1]["at"], item[0])):
            key, entry = frozen.get(gid, (None, None))
            result = settlements.get(key) if key else None
            selected = (
                next((o for o in entry["outcomes"] if o["asset"] == entry["selected_asset"]), None)
                if entry
                else None
            )
            row = dict(
                game=game,
                frozen_at=entry["frozen_at"] if entry else None,
                outcome=selected["outcome"] if selected else None,
                entry_price=selected["fill"]["price"] if selected else None,
                shares=selected["fill"]["shares"] if selected else None,
                cost=selected["cost"] if selected else None,
                fees=selected["fill"]["fees"] if selected else None,
                pnl=None,
                settled_at=result.get("observed_at") if result else None,
                winner=None,
                reason=None,
            )
            if entry and not selected:
                row.update(
                    status="NO BET",
                    reason=entry.get("no_bet_reason")
                    or "No outcome passed the frozen cost filters",
                )
            elif selected and result:
                won = selected["asset"] == result["winning_asset"]
                winner = next(
                    o["outcome"] for o in entry["outcomes"] if o["asset"] == result["winning_asset"]
                )
                row.update(status="WON" if won else "LOST", pnl=result["pnl"], winner=winner)
            elif selected:
                row["status"] = "PENDING SETTLEMENT" if now >= timestamp(game["at"]) else "LOCKED"
            elif now > timestamp(game["at"]) - timedelta(seconds=window[0]):
                attempt = slate.get("games", {}).get(gid, {}).get("window_attempt", {})
                row.update(
                    status="MISSED SNAPSHOT",
                    reason=attempt.get(model["key"] + "_reason")
                    or "No pregame snapshot was captured; no hindsight bet added",
                )
            else:
                row["status"] = "WAITING FOR LOCK"
                row["lock_starts_at"] = (
                    timestamp(game["at"]) - timedelta(seconds=window[1])
                ).isoformat()
            rows.append(row)
        settled = [r for r in rows if r["status"] in ["WON", "LOST"]]
        bets = [r for r in rows if r["outcome"] is not None]
        stake = sum(r["cost"] for r in bets)
        settled_stake = sum(r["cost"] for r in settled)
        profit = sum(r["pnl"] for r in settled)
        summaries.append(
            dict(
                model_id=model["id"],
                model=model["label"],
                window_minutes=[window[0] / 60, window[1] / 60],
                bankroll=bankroll.balance(observations, settlements, model["id"])
                if plan and plan["policy"] == bankroll.POLICY
                else None,
                games=rows,
                expected_games=len(rows),
                frozen_games=len(frozen),
                bets=len(bets),
                wins=sum(r["status"] == "WON" for r in settled),
                losses=sum(r["status"] == "LOST" for r in settled),
                settled_bets=len(settled),
                pending_bets=len(bets) - len(settled),
                no_bets=sum(r["status"] == "NO BET" for r in rows),
                missed_games=sum(r["status"] == "MISSED SNAPSHOT" for r in rows),
                waiting_games=sum(r["status"] == "WAITING FOR LOCK" for r in rows),
                total_stake=stake,
                settled_stake=settled_stake,
                pending_stake=stake - settled_stake,
                fees=sum(r["fees"] for r in bets),
                realized_pnl=profit if settled else None,
                settled_roi=profit / settled_stake if settled_stake else None,
                complete=bool(rows)
                and all(r["status"] in ["WON", "LOST", "NO BET", "MISSED SNAPSHOT"] for r in rows),
            )
        )
    return dict(
        day=day,
        models=summaries,
        paper_only=True,
        policy=plan["policy"] if plan else "nba-forward-v1",
        paper_plan=plan,
        note="Simulated entries include observed taker fees and a slippage buffer. "
        "Pending bets are excluded from settled ROI. A single night cannot establish an edge.",
    )


def week_report(nights, now):
    """Initial seven calendar dates, grouped by exact policy/model with weighted ROI."""
    eligible = sorted((n for n in nights if n["policy"] == bankroll.POLICY), key=lambda n: n["day"])
    if not eligible:
        return None
    start = date.fromisoformat(eligible[0]["day"])
    end = start + timedelta(days=6)
    nights = [n for n in eligible if n["day"] <= end.isoformat()]
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    recorded = {n["day"] for n in nights}
    elapsed = [start + timedelta(days=i) for i in range(7) if start + timedelta(days=i) <= today]
    models = {}
    additive = (
        "bets",
        "wins",
        "losses",
        "settled_bets",
        "pending_bets",
        "no_bets",
        "missed_games",
        "waiting_games",
        "total_stake",
        "settled_stake",
        "pending_stake",
        "fees",
    )
    for night in nights:
        for model in night["models"]:
            total = models.setdefault(
                model["model_id"],
                dict(
                    model_id=model["model_id"],
                    model=model["model"],
                    days=[],
                    realized_pnl=0,
                    **dict.fromkeys(additive, 0),
                ),
            )
            total["days"].append(
                {
                    "day": night["day"],
                    **{k: model[k] for k in additive},
                    "realized_pnl": model["realized_pnl"],
                }
            )
            for key in additive:
                total[key] += model[key]
            total["realized_pnl"] += model["realized_pnl"] or 0
    for total in models.values():
        total["realized_pnl"] = total["realized_pnl"] if total["settled_bets"] else None
        total["settled_roi"] = (
            total["realized_pnl"] / total["settled_stake"] if total["settled_stake"] else None
        )
    return dict(
        start=start.isoformat(),
        end=end.isoformat(),
        policy=bankroll.POLICY,
        recorded_days=len(recorded),
        unrecorded_days=[d.isoformat() for d in elapsed if d.isoformat() not in recorded],
        models=list(models.values()),
        paper_only=True,
        note="Initial seven-day paper test. Fees are already included in entry costs and P&L. "
        "Pending stakes are excluded from settled ROI; "
        "missing dates are not treated as zero-return days.",
    )
