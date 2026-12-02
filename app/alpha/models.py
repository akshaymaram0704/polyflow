"""Portable, versioned inference; JSON artifacts only, no untrusted pickle execution."""

import math

from app.scoring.skill import utc

FEATURES = (
    "midpoint",
    "spread",
    "imbalance",
    "momentum",
    "volatility",
    "log_depth",
    "log_volume",
    "flow_ratio",
    "consensus",
    "log_time_remaining",
)


def feature_vector(sample, flow):
    f = sample.features
    buy, sell = f.get("buy_volume_60s") or 0, f.get("sell_volume_60s") or 0
    return [
        sample.midpoint,
        sample.ask - sample.bid,
        f.get("imbalance"),
        f.get("momentum"),
        f.get("volatility"),
        math.log1p(f.get("bid_depth", 0) + f.get("ask_depth", 0)),
        math.log1p(f.get("volume_60s") or 0),
        (buy - sell) / (buy + sell) if buy + sell else 0,
        flow.get("pressure"),
        math.log1p(max(0, f.get("time_to_resolution") or 0)),
    ]


def portable_predict(artifact, values):
    med = artifact["impute"]
    values = [med[i] if v is None else v for i, v in enumerate(values)]
    z = [(v - m) / s for v, m, s in zip(values, artifact["center"], artifact["scale"], strict=True)]
    if artifact["kind"] == "gradient_boosting":
        result = artifact["intercept"]
        for tree in artifact["trees"]:
            node = 0
            while tree["left"][node] != -1:
                node = (
                    tree["left"][node]
                    if z[tree["feature"][node]] <= tree["threshold"][node]
                    else tree["right"][node]
                )
            result += artifact["learning_rate"] * tree["value"][node]
        return result
    return artifact["intercept"] + sum(a * b for a, b in zip(z, artifact["coef"], strict=True))


def baseline_comparison(artifact):
    """Describe saved test evidence; never infer trading validity from price error."""
    evaluation = artifact.get("evaluation") if isinstance(artifact, dict) else None
    test = evaluation.get("test") if isinstance(evaluation, dict) else None
    test = test if isinstance(test, dict) else {}
    names = ("rmse", "zero_move_rmse", "mean_baseline_rmse")
    values = [test.get(name) for name in names]
    if any(type(v) not in (float, int) or not math.isfinite(v) or v < 0 for v in values):
        return {"status": "NOT EVALUATED", "beats_both": None, "profitability_validated": False}
    model, zero, mean = values
    return {
        "status": "LOWER TEST ERROR" if model < min(zero, mean) else "BASELINES NOT BEATEN",
        "beats_both": model < min(zero, mean),
        "zero_baseline_rmse_improvement": zero - model,
        "mean_baseline_rmse_improvement": mean - model,
        "profitability_validated": False,
    }


def predict(row, values, at, category, horizon):
    missing = dict(
        status="INSUFFICIENT DATA", mean=None, uncertainty=None, horizon=horizon, model_id=None
    )
    if row is None:
        return missing
    try:
        a = row.artifact
        if (
            not row.enabled
            or row.status != "VALIDATED"
            or row.category != category
            or row.horizon != horizon
        ):
            return {**missing, "status": "UNVALIDATED ARTIFACT", "model_id": row.id}
        if utc(row.created_at) > at or utc(a["outcomes_known_through"]) >= at:
            return {**missing, "status": "FUTURE ARTIFACT"}
        if a["features"] != list(FEATURES) or len(values) != len(FEATURES):
            raise ValueError("feature contract mismatch")
        for i, v in enumerate(values):
            if v is not None and (not math.isfinite(v) or not a["min"][i] <= v <= a["max"][i]):
                return {**missing, "status": "OUT OF TRAINING RANGE"}
        mean, penalty = portable_predict(a, values), a["uncertainty_penalty"]
        if not math.isfinite(mean) or not math.isfinite(penalty) or penalty < 0:
            raise ValueError("nonfinite prediction")
        return dict(
            status="VALIDATED",
            mean=mean,
            uncertainty=penalty,
            horizon=horizon,
            model_id=row.id,
            target="future midpoint movement",
            validation=a["validation"],
        )
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return {**missing, "status": "INVALID ARTIFACT"}


def research_prediction(row, sample, at):
    """Display-only pilot inference. Never accepted by the execution router."""
    missing = {"status": "UNAVAILABLE", "mean": None, "recommendation": False}
    if row is None or sample is None:
        return missing
    try:
        a = row.artifact
        if row.status != "RESEARCH PILOT" or row.enabled or row.category != sample.category:
            return missing
        if utc(row.created_at) > at or utc(a["outcomes_known_through"]) >= at:
            return {**missing, "status": "FUTURE ARTIFACT"}
        if (
            sample.market not in a["market_ids"]
            or sample.features.get("source") != "polymarket_market_websocket"
        ):
            return {**missing, "status": "OUTSIDE PILOT DOMAIN"}
        if not 0 <= (at - utc(sample.source_at)).total_seconds() <= 10:
            return {**missing, "status": "WAITING FOR FRESH STREAM SAMPLE"}
        values = feature_vector(sample, {"pressure": None})
        if a["features"] != list(FEATURES):
            return missing
        if any(
            v is not None and (not math.isfinite(v) or not a["min"][i] <= v <= a["max"][i])
            for i, v in enumerate(values)
        ):
            return {**missing, "status": "OUT OF TRAINING RANGE"}
        mean = portable_predict(a, values)
        if not math.isfinite(mean):
            return missing
        return {
            "status": "RESEARCH PILOT",
            "mean": mean,
            "horizon": row.horizon,
            "uncertainty": a["uncertainty_penalty"],
            "model_id": row.id,
            "at": at.isoformat(),
            "sample_id": sample.id,
            "recommendation": False,
            "baseline_comparison": baseline_comparison(a),
            "note": (
                "Gross midpoint movement; no proven after-cost edge. "
                + {
                    "LOWER TEST ERROR": "Lower saved test error than both price baselines.",
                    "BASELINES NOT BEATEN": "The saved test did not beat both price baselines.",
                    "NOT EVALUATED": "Saved baseline comparison is unavailable.",
                }[baseline_comparison(a)["status"]]
            ),
        }
    except (KeyError, ValueError, TypeError, IndexError, ZeroDivisionError):
        return {**missing, "status": "INVALID ARTIFACT"}
