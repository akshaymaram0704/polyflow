"""Versioned paper sizing preference; each model is an alternative $300 experiment."""

from app.nba.sources import digest

POLICY = "nba-forward-v2-bankroll300-flat20"
PLAN = dict(
    policy=POLICY,
    initial_capital=300.0,
    minimum_stake=20.0,
    maximum_stake=100.0,
    entry_budget=20.0,
    sizing="flat",
    review_after_days=7,
    automatic_live_promotion=False,
)


def journal_key(model_id, game_id):
    # Full identities remain in the value; keys fit PostgreSQL's varchar(64).
    return "nba:f:" + digest([POLICY, model_id, game_id])[:48]


def balance(observations, settlements, model_id):
    """Cash rolls across dates; an unresolved position cannot finance another entry."""
    cash = PLAN["initial_capital"]
    pending = profit = 0.0
    for key, entry in observations.items():
        if entry.get("policy") != POLICY or entry["model_id"] != model_id:
            continue
        selected = next(
            (o for o in entry["outcomes"] if o["asset"] == entry["selected_asset"]), None
        )
        if not selected:
            continue
        result = settlements.get(key)
        if result:
            cash += result["pnl"]
            profit += result["pnl"]
        else:
            cash -= selected["cost"]
            pending += selected["cost"]
    return dict(
        initial_capital=PLAN["initial_capital"],
        available_cash=cash,
        pending_cost=pending,
        realized_pnl=profit,
        equity_at_cost=cash + pending,
    )


def reserve(entry, observations, settlements):
    """Called under the journal write lock; never lift an unaffordable stake to $20."""
    before = balance(observations, settlements, entry["model_id"])
    entry = {**entry, "paper_plan": dict(PLAN), "bankroll_before": before}
    selected = next((o for o in entry["outcomes"] if o["asset"] == entry["selected_asset"]), None)
    if selected and before["available_cash"] + 1e-6 < PLAN["entry_budget"]:
        entry["selected_asset"] = None
        entry["no_bet_reason"] = "Insufficient uncommitted cash for the $20 minimum"
    return entry
