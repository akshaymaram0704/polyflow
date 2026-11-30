"""Explain the strategy result separately from the account's execution pause."""

from app.db.base import utcnow
from app.scoring.skill import utc


def decision_explanation(decision, now=None):
    d = decision.detail
    edge = d.get("edge", {})
    risk = d.get("risk", {})
    now = utc(now or utcnow())
    code = "NO_EDGE"
    label = "No net edge"
    reason = d.get("reason") or edge.get("reason") or "No positive after-cost estimate."
    next_step = "Wait for prices or costs to improve."
    age = (now - utc(decision.at)).total_seconds()
    if risk.get("fresh") is False or edge.get("reason") == "stale book":
        code, label, reason, next_step = (
            "STALE_DATA",
            "Refreshing quote",
            "A recent verified book is required.",
            "Refresh the market; no stale-price execution is allowed.",
        )
    elif (
        decision.strategy == "SMART_MONEY_DIRECTIONAL"
        and d.get("prediction", {}).get("status") != "VALIDATED"
    ):
        code, label = "MODEL_NOT_READY", "Model not validated"
        reason = "There is no validated after-cost directional model for this market."
        next_step = "Inspect research predictions or run a clearly labeled paper experiment."
    elif edge.get("status") == "INSUFFICIENT DEPTH":
        code, label = "INSUFFICIENT_DEPTH", "Insufficient depth"
        next_step = "Use a smaller paper size or wait for more liquidity."
    elif decision.strategy == "MANUAL_PAPER_EXPERIMENT":
        code, label = "PAPER_EXPERIMENT", "User-directed paper experiment"
        next_step = "View its fill in Activity and its open position in Portfolio."
    elif edge.get("status") == "UNVERIFIED":
        code, label = "CONTRACT_UNVERIFIED", "Contract check needed"
        next_step = "Refresh official market and fee metadata."
    elif edge.get("net_edge") is not None and edge["net_edge"] > 0:
        code, label = "PAPER_CANDIDATE", "Positive paper candidate"
        reason = "The examined trade has positive estimated edge after modeled costs."
        next_step = "Review a fresh paper quote and the account risk checks."
    return dict(
        code=code,
        label=label,
        reason=reason,
        next_step=next_step,
        execution_paused=bool(risk.get("global_paused")),
        model_recommendation=decision.strategy == "SMART_MONEY_DIRECTIONAL"
        and d.get("prediction", {}).get("status") == "VALIDATED",
        paper_candidate=code == "PAPER_CANDIDATE",
        age_seconds=max(0, age),
        historical=age > 90,
    )
