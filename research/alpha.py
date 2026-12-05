"""Reproducible alpha datasets, chronological model comparisons and honest abstention.

python -m research.alpha --database polyflow_live.db --output research/results/alpha
Uses a read-only consistent SQLite snapshot. No fitting from public price-history
interpolation, fixture data, unobserved quotes or fabricated maker labels.
"""

import argparse
import hashlib
import json
import math
import sqlite3
import subprocess
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from app.alpha.models import FEATURES
from app.copying.simulator import FeeSchedule, simulate_fill
from app.scoring.skill import utc


def fetch_rows(connection, table):
    return [dict(r) for r in connection.execute(f"SELECT * FROM {table}")]


def dataset(connection):
    """Join immutable predictions to labels; entry after one-second delay, depth-limited.

    Net economic labels use full recorded books at entry/exit, fees, 10% participation,
    10bps adverse execution buffer and minimum size. Missing observations stay missing.
    """
    decisions = {r["id"]: r for r in fetch_rows(connection, "alpha_decisions")}
    samples = {r["id"]: r for r in fetch_rows(connection, "alpha_samples")}
    anchors = {r["id"]: r for r in fetch_rows(connection, "alpha_anchors")}
    by_asset = defaultdict(list)
    for s in samples.values():
        by_asset[s["asset"]].append(s)
    for rows in by_asset.values():
        rows.sort(key=lambda s: utc(s["received_at"]))
    rows, missing = [], defaultdict(int)
    for m in fetch_rows(connection, "alpha_markouts"):
        a = anchors[m["anchor_id"]]
        if a["kind"] != "DECISION" or m["horizon"] not in (5, 30, 300):
            continue
        d = decisions.get(json.loads(a["features"]).get("decision_id"))
        if not d or d["strategy"] != "SMART_MONEY_DIRECTIONAL":
            continue
        detail = json.loads(d["detail"])
        if m["status"] != "OBSERVED" or not detail.get("fee"):
            missing["missing_label_or_fee"] += 1
            continue
        execute_at = utc(d["at"]) + timedelta(seconds=1)
        eligible = [
            s
            for s in by_asset[a["asset"]]
            if utc(s["persisted_at"]) <= execute_at
            and utc(s["source_at"]) <= execute_at
            and 0 <= (execute_at - utc(s["received_at"])).total_seconds() <= 2
        ]
        if not eligible:
            missing["missing_delayed_entry_book"] += 1
            continue
        entry = eligible[-1]
        exit_sample = samples[m["sample_id"]]
        entry_book, exit_book = json.loads(entry["book"]), json.loads(exit_sample["book"])
        if any(
            b.get("min_order_size") is None
            or not math.isfinite(float(b["min_order_size"]))
            or float(b["min_order_size"]) <= 0
            for b in (entry_book, exit_book)
        ):
            missing["missing_observed_minimum_order_size"] += 1
            continue
        fee = FeeSchedule(**detail["fee"])
        buy = simulate_fill(
            entry_book,
            side="BUY",
            budget=10,
            shares_limit=10 / entry["ask"],
            limit_price=min(0.999999, entry["ask"] * 1.02),
            fee=fee,
            execution_at=execute_at,
            max_age=2,
            participation=0.1,
            slippage_bps=10,
        )
        sell = simulate_fill(
            exit_book,
            side="SELL",
            budget=0,
            shares_limit=buy.shares,
            limit_price=max(0.000001, exit_sample["bid"] * 0.98),
            fee=fee,
            execution_at=utc(exit_sample["received_at"]),
            max_age=2,
            participation=0.1,
            slippage_bps=10,
        )
        if not buy.shares or sell.shares < buy.shares - 1e-6:
            missing["missing_full_roundtrip_depth"] += 1
            continue
        cost = buy.notional + buy.fees
        pnl = sell.notional - sell.fees - cost
        markout = m["value"] * (1 if a["side"] == "BUY" else -1)
        rows.append(
            dict(
                id=d["id"],
                market=a["market"],
                category=a["category"],
                horizon=m["horizon"],
                at=d["at"],
                known_at=m["known_at"],
                features=detail["features"],
                target=markout,
                net_return=pnl / cost,
                net_per_share=pnl / buy.shares,
                execution_cost_per_share=markout - pnl / buy.shares,
                entry_cost_allowance=detail["ask"]
                - detail["bid"]
                + 2 * fee.per_share(detail["ask"])
                + 0.002,
                entry_at=execute_at.isoformat(),
                entry_sample=entry["id"],
                exit_sample=exit_sample["id"],
                source="recorded_book_roundtrip",
                fees=buy.fees + sell.fees,
                capital=cost,
                limitations=[
                    "fee schedule held constant over horizon",
                    "paper depth, not live fills",
                    "independent scenario; overlapping capital must be simulated separately",
                ],
            )
        )
    return rows, dict(missing)


def train_group(rows):
    import numpy as np
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import ElasticNet, LinearRegression, Ridge
    from sklearn.preprocessing import StandardScaler

    rows = [
        r
        for r in rows
        if r.get("source") == "recorded_book_roundtrip"
        and utc(r["known_at"]) > utc(r["at"])
        and len(r.get("features", [])) == len(FEATURES)
        and math.isfinite(r["target"])
        and math.isfinite(r["net_per_share"])
    ]
    rows = sorted(rows, key=lambda r: utc(r["at"]))
    # Conservative one opportunity per condition in each category/horizon dataset.
    groups = {}
    for r in rows:
        groups.setdefault(r["market"], r)
    rows = list(groups.values())
    result = {
        "status": "INSUFFICIENT DATA",
        "eligible_markets": len(rows),
        "train": None,
        "validation": None,
        "test": None,
        "walk_forward": [],
        "artifact": None,
        "method": "chronological 60/20/20; one condition/example; label-horizon purge",
    }
    if len(rows) < 160:
        return result
    a, b = int(0.6 * len(rows)), int(0.8 * len(rows))
    sets = [
        [r for r in rows[:a] if utc(r["known_at"]) < utc(rows[a]["at"])],
        [r for r in rows[a:b] if utc(r["known_at"]) < utc(rows[b]["at"])],
        rows[b:],
    ]
    if min(map(len, sets)) < 30:
        result["reason"] = "insufficient data after label purge"
        return result

    def xy(rs):
        return np.array(
            [[float(v) if v is not None else np.nan for v in r["features"]] for r in rs]
        ), np.array([r["target"] for r in rs])

    x, y = xy(sets[0])
    xv, yv = xy(sets[1])
    xt, yt = xy(sets[2])
    impute = np.array(
        [
            np.median(x[np.isfinite(x[:, i]), i]) if np.isfinite(x[:, i]).any() else 0
            for i in range(len(FEATURES))
        ]
    )

    def fill(xx):
        return np.where(np.isfinite(xx), xx, impute)

    scaler = StandardScaler().fit(fill(x))
    x, xv, xt = [scaler.transform(fill(xx)) for xx in (x, xv, xt)]
    definitions = {
        "linear": LinearRegression(),
        "ridge": Ridge(alpha=10),
        "elastic_net": ElasticNet(alpha=0.001, l1_ratio=0.5, max_iter=3000),
        "gradient_boosting": GradientBoostingRegressor(
            n_estimators=30, max_depth=2, random_state=7
        ),
    }
    # Restricted-feature linear baselines have exactly the same split/fees/selection rules.
    for label, index in (("momentum", 3), ("imbalance", 2), ("smart_money", 8)):
        definitions[label] = (LinearRegression(), index)
    models, val_metrics = {}, {}
    for name, model in definitions.items():
        index = model[1] if isinstance(model, tuple) else None
        estimator = model[0] if isinstance(model, tuple) else model
        estimator.fit(x[:, [index]] if index is not None else x, y)
        pred = estimator.predict(xv[:, [index]] if index is not None else xv)
        penalty = max(0, float(np.quantile(pred - yv, 0.95)))
        metrics = economic_metrics(sets[1], pred, penalty)
        models[name] = (estimator, index, penalty)
        val_metrics[name] = metrics
    selected = max(val_metrics, key=lambda k: val_metrics[k]["net_pnl_per_opportunity"])
    model, index, penalty = models[selected]

    def inference(xx):
        return model.predict(xx[:, [index]] if index is not None else xx)

    result.update(
        status="RESEARCH ONLY",
        selected=selected,
        validation=val_metrics,
        train=economic_metrics(sets[0], inference(x), penalty),
        test={
            k: economic_metrics(sets[2], m.predict(xt[:, [i]] if i is not None else xt), p)
            for k, (m, i, p) in models.items()
        },
    )
    result["test"]["zero_move"] = economic_metrics(sets[2], np.zeros(len(sets[2])), 0)
    test = result["test"][selected]
    # No automatic promotion even if this criterion passes; multiple trials/dependence remain.
    result["holdout_positive"] = test["selected"] >= 30 and (test["mean_net_lower"] or -1) > 0
    artifact = dict(
        kind=selected,
        features=list(FEATURES),
        impute=impute.tolist(),
        center=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        min=fill(xy(sets[0])[0]).min(axis=0).tolist(),
        max=fill(xy(sets[0])[0]).max(axis=0).tolist(),
        uncertainty_penalty=penalty,
        validation=val_metrics[selected],
        outcomes_known_through=max(r["known_at"] for r in rows),
        windows={
            name: {"start": rs[0]["at"], "end": rs[-1]["at"], "markets": len(rs)}
            for name, rs in zip(("train", "validation", "test"), sets, strict=True)
        },
        enabled=False,
        status="RESEARCH ONLY",
        hyperparameters=model.get_params(),
    )
    if selected == "gradient_boosting":
        artifact.update(
            intercept=float(model.init_.constant_[0, 0]),
            learning_rate=model.learning_rate,
            trees=[
                dict(
                    left=e[0].tree_.children_left.tolist(),
                    right=e[0].tree_.children_right.tolist(),
                    feature=e[0].tree_.feature.tolist(),
                    threshold=e[0].tree_.threshold.tolist(),
                    value=e[0].tree_.value[:, 0, 0].tolist(),
                )
                for e in model.estimators_
            ],
        )
    else:
        coef = (
            model.coef_.tolist()
            if index is None
            else [float(model.coef_[0]) if i == index else 0 for i in range(len(FEATURES))]
        )
        artifact.update(intercept=float(model.intercept_), coef=coef)
    result["artifact"] = artifact
    # Hyperparameters and selected model frozen at validation boundary; later folds only.
    from sklearn.base import clone

    for start in range(b, len(rows), 30):
        past = [r for r in rows[:start] if utc(r["known_at"]) < utc(rows[start]["at"])]
        future = rows[start : start + 30]
        if len(past) < 50 or len(future) < 10:
            continue
        px, py = xy(past)
        fx, _ = xy(future)
        norm = StandardScaler().fit(fill(px))
        px, fx = norm.transform(fill(px)), norm.transform(fill(fx))
        fitted = clone(model).fit(px[:, [index]] if index is not None else px, py)
        pred = fitted.predict(fx[:, [index]] if index is not None else fx)
        result["walk_forward"].append(economic_metrics(future, pred, penalty))
    result["limitations"] = [
        "normal lower bound is not dependence/multiple-testing adjusted",
        "minimum sample counts are engineering gates, not statistical proof",
        "paper execution utility is not portfolio return; untouched future confirmation required",
    ]
    return result


def economic_metrics(rows, pred, penalty):
    import numpy as np
    from scipy.stats import spearmanr

    y = np.array([r["target"] for r in rows])
    net = np.array([r["net_per_share"] for r in rows])
    dollars = np.array([r["net_return"] * r["capital"] for r in rows])
    # Decision gate uses conservative entry-time spread/fees proxy, never future realized costs.
    costs = np.array([max(0.002, float(r["entry_cost_allowance"])) for r in rows])
    chosen = np.asarray(pred) > costs + penalty
    outcomes = net[chosen]
    mean = float(outcomes.mean()) if len(outcomes) else None
    lower = (
        mean - 1.96 * float(outcomes.std(ddof=1)) / math.sqrt(len(outcomes))
        if len(outcomes) > 1
        else None
    )
    variable = np.std(pred) > 1e-12 and np.std(y) > 1e-12
    return dict(
        markets=len(rows),
        selected=int(chosen.sum()),
        correlation=float(np.corrcoef(pred, y)[0, 1]) if variable else None,
        rank_ic=float(spearmanr(pred, y).statistic) if variable else None,
        directional_accuracy=float(np.mean(np.sign(pred) == np.sign(y))),
        calibration_bias=float(np.mean(pred - y)),
        rmse=float(np.sqrt(np.mean((pred - y) ** 2))),
        mean_net_per_share=mean,
        mean_net_lower=lower,
        net_pnl_per_opportunity=float(np.sum(dollars[chosen]) / len(rows)),
        baseline_always_buy_net_per_share=float(net.mean()),
        economic_gate="move > observed spread + observed fee allowance + uncertainty",
    )


def report(database, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(f"file:{Path(database).resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("BEGIN")
    rows, missing = dataset(connection)
    groups = defaultdict(list)
    for r in rows:
        groups[(r["category"], r["horizon"])].append(r)
    training = {f"{category}:{h}": train_group(group) for (category, h), group in groups.items()}
    capture = {
        table: fetch_rows(connection, table)
        for table in ("alpha_decisions", "alpha_anchors", "alpha_markouts", "alpha_models")
    }
    counts = {
        t: connection.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        for t in (
            "alpha_tape",
            "alpha_samples",
            "alpha_decisions",
            "alpha_markouts",
            "alpha_paper_orders",
        )
    }
    connection.close()
    strategies = (
        "pure_copy",
        "smart_money_filtered",
        "smart_money_markout",
        "arbitrage",
        "fair_value",
        "market_making",
        "combined_router",
    )
    missing_metrics = {
        k: None
        for k in (
            "gross_return",
            "net_return",
            "volatility",
            "drawdown",
            "sharpe",
            "sortino",
            "turnover",
            "fees",
            "slippage",
            "capital_utilization",
            "trade_count",
            "average_edge",
            "realized_edge",
            "worst_period",
            "capacity",
            "log_growth",
        )
    }
    results = dict(
        profitability="INSUFFICIENT EVIDENCE",
        counts=counts,
        eligible_labels=len(rows),
        missing=missing,
        models=training,
        fill_model="UNTRAINED",
        adverse_selection="UNTRAINED",
        strategies={
            s: {"status": "INSUFFICIENT COMPLETE PORTFOLIO COVERAGE", **missing_metrics}
            for s in strategies
        },
        small_capital={
            str(n): {"status": "INSUFFICIENT COMPLETE PORTFOLIO COVERAGE", "net_return": None}
            for n in (500, 1000, 2500, 5000, 10000)
        },
        risk_of_ruin={
            "status": "INSUFFICIENT INDEPENDENT REALIZED PORTFOLIO OUTCOMES",
            "probability_10pct_drawdown": None,
            "probability_20pct_drawdown": None,
            "probability_30pct_drawdown": None,
            "major_impairment": None,
        },
        interpretation="Dependent paper scenarios are not completed portfolio trades.",
    )
    try:
        results["source_commit"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip()
        results["source_working_tree_dirty"] = bool(
            subprocess.check_output(["git", "status", "--porcelain"], text=True).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        results["source_commit"] = None
    payload = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows)
    (output / "dataset.jsonl").write_text(payload)
    results["dataset_sha256"] = hashlib.sha256(payload.encode()).hexdigest()
    (output / "evaluation.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    (output / "decision-capture.json").write_text(json.dumps(capture, indent=2))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    result = report(args.database, args.output)
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k in ("profitability", "counts", "eligible_labels", "missing")
            },
            indent=2,
        )
    )
