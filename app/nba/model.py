"""Portable, causal NBA features. No numpy/sklearn dependency in the application."""

import math
from collections import defaultdict, deque
from datetime import datetime, timedelta

FEATURES = ["elo_difference", "recent_margin_difference", "rest_difference"]


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def season(at):
    return at.year if at.month >= 10 else at.year - 1


def features(games):
    ratings = defaultdict(lambda: 1500.0)
    margins = defaultdict(lambda: deque(maxlen=10))
    last = {}
    pending = deque()
    output = []
    previous_season = None
    for game in sorted(games, key=lambda g: (g["at"], g["id"])):
        at = timestamp(game["at"])
        while pending and pending[0][0] <= at:
            _, old, prob = pending.popleft()
            change = 10 * (old["target"] - prob)
            h, a = old["home"], old["away"]
            ratings[h] += change
            ratings[a] -= change
            margin = old["home_score"] - old["away_score"]
            margins[h].append(margin)
            margins[a].append(-margin)
        if previous_season is not None and season(at) != previous_season:
            ratings = defaultdict(
                lambda: 1500.0, {k: 1500 + 0.67 * (v - 1500) for k, v in ratings.items()}
            )
            margins.clear()
        previous_season = season(at)
        h, a = game["home"], game["away"]
        rest = lambda team, at=at: (  # noqa: E731
            min(7, max(0, (at - last[team]).total_seconds() / 86400)) if team in last else 7
        )
        mean = lambda team: sum(margins[team]) / len(margins[team]) if margins[team] else 0  # noqa: E731
        x = [(ratings[h] - ratings[a]) / 400, (mean(h) - mean(a)) / 10, (rest(h) - rest(a)) / 7]
        prob = 1 / (1 + 10 ** (-(ratings[h] - ratings[a] + 50) / 400))
        output.append(dict(id=game["id"], x=x, elo=prob))
        last[h] = last[a] = at
        if "target" in game:
            pending.append((at + timedelta(hours=48), game, prob))
    return output


def probability(artifact, x):
    z = artifact["intercept"] + sum(
        c * (v - m) / s
        for c, v, m, s in zip(artifact["coef"], x, artifact["mean"], artifact["scale"], strict=True)
    )
    return 1 / (1 + math.exp(-max(-35, min(35, z))))
