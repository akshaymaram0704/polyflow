"""Dataset exclusions reconcile without inventing labels from stale or other tokens."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from research.pilot import examples


@pytest.mark.parametrize(
    "future_time,connection,eligible", [(5, "one", True), (7, "one", False), (5, "two", False)]
)
def test_example_coverage_reconciles_and_preserves_label_rules(
    tmp_path, future_time, connection, eligible
):
    path = tmp_path / "tape.db"
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE alpha_samples (id TEXT, asset TEXT, market TEXT, category TEXT, "
            "source_at TEXT, persisted_at TEXT, connection TEXT, bid REAL, ask REAL, "
            "midpoint REAL, features TEXT)"
        )
        for ident, asset, seconds, mid, conn, lag, source, category in (
            ("a", "yes", 0, 0.4, "one", 0, "polymarket_market_websocket", "Sports"),
            ("b", "no", 1, 0.9, "one", 0, "polymarket_market_websocket", "Sports"),
            ("c", "yes", future_time, 0.5, connection, 0, "polymarket_market_websocket", "Sports"),
            ("d", "yes", 20, 0.6, "one", 3, "polymarket_market_websocket", "Sports"),
            ("e", "yes", 30, 0.6, "one", 0, "REST", "Sports"),
            ("f", "yes", 40, 0.6, "one", 0, "polymarket_market_websocket", "Politics"),
        ):
            db.execute(
                "INSERT INTO alpha_samples VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    ident,
                    asset,
                    "m",
                    category,
                    (now + timedelta(seconds=seconds - lag)).isoformat(),
                    (now + timedelta(seconds=seconds)).isoformat(),
                    conn,
                    mid - 0.01,
                    mid + 0.01,
                    mid,
                    json.dumps({"source": source}),
                ),
            )
    rows, coverage = examples(path)
    assert len(rows) == int(eligible)
    if eligible:
        assert rows[0]["asset"] == "yes"
        assert rows[0]["future_sample_id"] == "c"
        assert rows[0]["target"] == pytest.approx(0.1)
    assert coverage["total_samples"] == 6
    assert coverage["samples_examined"] == 3
    assert (
        sum(coverage[k] for k in ("other_category", "unverified_source", "source_age_rejected"))
        == 3
    )
    assert (
        coverage["examples"] + coverage["overlapping_horizons"] + coverage["uncovered_targets"] == 3
    )
    assert coverage["connection_changes"] == int(connection == "two")
