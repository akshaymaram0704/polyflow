"""Fit a market-logit offset using only frozen, confirmed, officially settled observations."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.nba import market_model as mm
from app.nba.edge import settlement
from app.nba.journal import validate
from app.nba.model import timestamp
from app.nba.sources import digest


def dataset(payload):
    records = {r["key"]: r["value"] for r in validate(payload)}
    rows, seen = [], set()
    for key, frozen in records.items():
        if not key.startswith("nba:f:"):
            continue
        inputs = frozen.get("sources", {}).get("market_inputs")
        if not inputs or inputs.get("version") != mm.VERSION:
            continue
        # One game, not one polling tick or model version, is a training observation.
        if frozen["game"]["id"] in seen:
            raise ValueError("Duplicate confirmed game across model versions; select one cohort")
        seen.add(frozen["game"]["id"])
        result = records.get(key.replace("nba:f:", "nba:s:", 1))
        if not result:
            continue
        official = settlement(frozen, result["raw"])
        if not official or official["home_won"] != result["home_won"]:
            raise ValueError("Invalid resolved training label")
        at, captured = timestamp(frozen["game"]["at"]), timestamp(frozen["frozen_at"])
        if (
            inputs["features"] != mm.FEATURES
            or not mm.WINDOW[0] <= (at - captured).total_seconds() <= mm.WINDOW[1]
            or not 0 <= (captured - timestamp(inputs["as_of"])).total_seconds() <= 10
            or not frozen["availability"].get("lineups_confirmed")
        ):
            raise ValueError("Invalid confirmed training cutoff or features")
        # Validate probabilities, finite vector and dimension using the unfitted control.
        mm.probability({"trained": False}, inputs["market_home_probability"], inputs["x"])
        rows.append(
            dict(
                game_id=frozen["game"]["id"],
                at=frozen["game"]["at"],
                frozen_at=frozen["frozen_at"],
                day=at.astimezone(ZoneInfo("America/New_York")).date().isoformat(),
                x=inputs["x"],
                q=inputs["market_home_probability"],
                y=int(result["home_won"]),
                observed_at=result["observed_at"],
            )
        )
    return sorted(rows, key=lambda r: (r["at"], r["game_id"]))


def fit(rows):
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit

    x = np.array([r["x"] for r in rows], dtype=float)
    y = np.array([r["y"] for r in rows], dtype=float)
    offset = np.array([mm.logit(r["q"]) for r in rows])
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-8] = 1.0
    design = np.column_stack([np.ones(len(x)), (x - center) / scale])

    def objective(beta):
        z = offset + design @ beta
        # Fixed L2=10, including intercept; no search on forward-test outcomes.
        loss = np.logaddexp(0, z).sum() - y @ z + 5 * (beta @ beta)
        gradient = design.T @ (expit(z) - y) + 10 * beta
        return loss, gradient

    result = minimize(objective, np.zeros(design.shape[1]), jac=True, method="L-BFGS-B")
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError("Market residual fit did not converge")
    return dict(
        coef=result.x[1:].tolist(),
        intercept=float(result.x[0]),
        mean=center.tolist(),
        scale=scale.tolist(),
        trained=True,
    )


def evaluate(rows, fitted):
    import math

    result = {"games": len(rows)}
    for name in ("market", "team", "challenger"):
        probabilities = [
            r["q"]
            if name == "market"
            else 1 / (1 + math.exp(-max(-35, min(35, mm.logit(r["q"]) + r["x"][0]))))
            if name == "team"
            else mm.probability(fitted, r["q"], r["x"])
            for r in rows
        ]
        result[name + "_log_loss"] = sum(
            -(r["y"] * math.log(max(p, 1e-8)) + (1 - r["y"]) * math.log(max(1 - p, 1e-8)))
            for r, p in zip(rows, probabilities, strict=True)
        ) / len(rows)
        result[name + "_brier"] = sum(
            (r["y"] - p) ** 2 for r, p in zip(rows, probabilities, strict=True)
        ) / len(rows)
    return result


def train(payload, template):
    rows = dataset(payload)
    dates = sorted({r["day"] for r in rows})
    report = dict(
        generated_at=datetime.now(UTC).isoformat(),
        source_sha256=payload["sha256"],
        eligible_games=len(rows),
        eligible_dates=len(dates),
        minimum_games=mm.MIN_GAMES,
        minimum_dates=mm.MIN_DATES,
        status="INSUFFICIENT CONFIRMED FORWARD DATA",
        production_promotion=False,
        reason="Old unconfirmed entries cannot be relabeled as confirmed training observations.",
    )
    if len(rows) < mm.MIN_GAMES or len(dates) < mm.MIN_DATES:
        return report, None
    validation_start = dates[-10]
    validation = [r for r in rows if r["day"] >= validation_start]
    first_validation_capture = min(timestamp(r["frozen_at"]) for r in validation)
    training = [
        r
        for r in rows
        if r["day"] < validation_start and timestamp(r["observed_at"]) < first_validation_capture
    ]
    if len(training) < 140 or len(validation) < 40 or len({r["y"] for r in training}) < 2:
        report["reason"] = (
            "Need 140 earlier training games, both classes, and 40 games on last 10 dates."
        )
        return report, None
    fitted = fit(training)
    metrics = evaluate(validation, fitted)
    report.update(
        status="CHRONOLOGICAL DEVELOPMENT EVALUATION",
        validation=metrics,
        training_games=len(training),
        validation_start=validation_start,
    )
    if (
        metrics["challenger_log_loss"] >= metrics["market_log_loss"]
        or metrics["challenger_brier"] >= metrics["market_brier"]
    ):
        report["status"] = "REJECTED: DID NOT IMPROVE MARKET BENCHMARK"
        return report, None
    # Freeze the trained coefficients used on validation; no retrospective P&L claim.
    artifact = {k: v for k, v in template.items() if k != "model_id"}
    artifact.update(
        fitted,
        training_games=len(training),
        validation_games=len(validation),
        training_journal_sha256=payload["sha256"],
        frozen_at=report["generated_at"],
        validation=metrics,
        activation_date=None,
    )
    artifact["model_id"] = digest(artifact)
    report["status"] = "CANDIDATE FOR SEPARATE FUTURE PAPER TEST; MANUAL ACTIVATION REQUIRED"
    return report, artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise ValueError("Refusing to overwrite an existing experiment")
    report, artifact = train(json.loads(args.journal.read_text()), mm.load())
    args.out.mkdir(parents=True)
    (args.out / "evaluation.json").write_text(json.dumps(report, indent=2, allow_nan=False))
    if artifact:
        (args.out / "model.json").write_text(json.dumps(artifact, indent=2, allow_nan=False))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
