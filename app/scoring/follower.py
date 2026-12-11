"""Frozen follower-return model contract. Missing or unsupported evidence means abstention."""

import math

from app.scoring.skill import utc

VERSION = "follower-ridge-v1"
FEATURES = (
    "quant_score",
    "copyability",
    "leader_price",
    "price_deterioration",
    "spread",
    "signal_age",
    "log_capacity",
    "log_order_size",
)


def features(
    *,
    score,
    copyability_score,
    leader_price,
    current_price,
    spread,
    signal_age,
    capacity,
    order_size,
):
    raw = [
        score,
        copyability_score,
        leader_price,
        current_price - leader_price,
        spread,
        signal_age,
        math.log1p(max(0, capacity)),
        math.log1p(max(0, order_size)),
    ]
    if any(x is None or not math.isfinite(x) for x in raw):
        return None
    return raw


def _predict(model, values, *, at):
    if not model or model.get("version") != VERSION or values is None:
        return {"mean": None, "lower": None, "risk": None, "status": "UNAVAILABLE"}
    if utc(model["trained_at"]) > utc(at) or utc(model["training_cutoff"]) >= utc(at):
        return {"mean": None, "lower": None, "risk": None, "status": "FUTURE MODEL"}
    if model.get("validation_status") != "PASSED" or model.get("enabled") is not True:
        return {"mean": None, "lower": None, "risk": None, "status": "NOT VALIDATED"}
    if any(x < lo or x > hi for x, lo, hi in zip(values, model["min"], model["max"], strict=True)):
        return {"mean": None, "lower": None, "risk": None, "status": "OUT OF TRAINING RANGE"}
    z = [(x - m) / s for x, m, s in zip(values, model["center"], model["scale"], strict=True)]
    mean = model["intercept"] + sum(a * b for a, b in zip(z, model["coefficients"], strict=True))
    risk = model["residual_std"]
    lower = mean - model["uncertainty_penalty"]
    return {
        "mean": mean,
        "lower": lower,
        "risk": risk,
        "status": "VALIDATED MODEL",
        "version": VERSION,
        "target": "matched follower round-trip net return",
    }


def predict(model, values, *, at):
    """Malformed, nonfinite or temporally unsupported artifacts fail closed."""
    try:
        if model and model.get("version") == VERSION and values is not None:
            if len(values) != len(FEATURES) or not all(math.isfinite(x) for x in values):
                raise ValueError("invalid feature vector")
            for key in ("center", "scale", "min", "max", "coefficients"):
                if len(model[key]) != len(FEATURES) or not all(
                    math.isfinite(x) for x in model[key]
                ):
                    raise ValueError("invalid model vector")
            if any(s <= 0 for s in model["scale"]):
                raise ValueError("invalid scale")
            if any(
                not math.isfinite(model[k])
                for k in ("intercept", "residual_std", "uncertainty_penalty")
            ):
                raise ValueError("invalid model parameter")
            if model["residual_std"] < 0 or model["uncertainty_penalty"] < 0:
                raise ValueError("invalid uncertainty")
        return _predict(model, values, at=at)
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return {"mean": None, "lower": None, "risk": None, "status": "INVALID MODEL"}
