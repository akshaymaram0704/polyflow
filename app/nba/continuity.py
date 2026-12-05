"""Observed collection outages; records gaps without manufacturing pregame evidence."""

from app.nba.model import timestamp


def update(previous, now, error=None):
    state = dict(previous or {})
    last = state.get("last_success_at")
    gap = state.get("active_gap")
    if error or (last and (now - timestamp(last)).total_seconds() > 90):
        gap = dict(gap or {"after": last, "first_detected_at": now.isoformat()})
        gap["reason"] = error or gap.get("reason") or "Successful collection interrupted"
    if error:
        state.update(active_gap=gap, last_attempt_at=now.isoformat())
    else:
        if gap:
            gap["recovered_at"] = now.isoformat()
            state["gaps"] = [*state.get("gaps", []), gap][-20:]
        state.update(
            active_gap=None, last_success_at=now.isoformat(), last_attempt_at=now.isoformat()
        )
    return state


def failed_windows(slate, now, reason):
    """Preserve the observed cause when a whole collection fails during a lock window."""
    value = dict(slate)
    games = dict(value.get("games", {}))
    for gid, saved in games.items():
        if 900 <= (timestamp(saved["game"]["at"]) - now).total_seconds() <= 1800:
            games[gid] = {
                **saved,
                "window_attempt": {
                    "at": now.isoformat(),
                    "baseline_reason": reason,
                    "availability_reason": reason,
                },
            }
    value["games"] = games
    return value
