import json
from datetime import UTC, datetime, timedelta

import pytest

from research.overnight import atomic, train_pilot
from research.overnight_benchmark import cohorts, metrics, normalized_rows
from research.overnight_run import seal, verify


def test_primary_metric_requires_actual_top_40():
    assert metrics([1] * 39, [1] * 39)["ndcg"] is None
    assert metrics(list(range(40)), list(range(40)))["ndcg"] == pytest.approx(1)
    assert metrics(list(range(40)), list(reversed(range(40))))["ndcg"] < 1


def test_current_capture_never_creates_historical_features():
    at = datetime(2026, 11, 30, tzinfo=UTC)
    rows = [
        {
            "wallet": "w",
            "asset": str(i),
            "condition_id": str(i),
            "cost": 100.0,
            "pnl": 10.0,
            "event_at": (at - timedelta(days=i * 6)).isoformat(),
            "known_at": at.isoformat(),
        }
        for i in range(100)
    ]
    assert cohorts(rows) == []


def test_dedup_keeps_first_known_and_preserves_changed_revisions():
    r = {
        "wallet": "w",
        "asset": "a",
        "condition_id": "m",
        "cost": 100.0,
        "pnl": 2.0,
        "event_at": "2026-01-01T00:00:00+00:00",
        "known_at": "2026-01-02T00:00:00+00:00",
    }
    rows, counts = normalized_rows(
        [{**r, "known_at": "2026-01-03T00:00:00+00:00"}, r, {**r, "pnl": 3.0}]
    )
    assert len(rows) == 2 and counts["duplicate_revisions_removed"] == 1
    assert rows[0]["known_at"] == r["known_at"]


def test_checkpoint_detects_corruption(tmp_path):
    atomic(tmp_path / "model.json", {"a": 1})
    seal(tmp_path, "saved")
    verify(tmp_path)
    atomic(tmp_path / "model.json", {"a": 2})
    with pytest.raises(ValueError, match="checkpoint"):
        verify(tmp_path)


def test_failed_training_keeps_last_good_artifact(tmp_path, monkeypatch):
    import research.overnight as module

    old = {"working_model": "unchanged"}
    atomic(tmp_path / "pilot-model.json", old)
    monkeypatch.setattr(module, "rows_from", lambda root: [])
    with pytest.raises(ValueError):
        train_pilot(tmp_path)
    assert json.loads((tmp_path / "pilot-model.json").read_text()) == old


def test_mature_cohort_excludes_late_knowledge_and_repeated_markets():
    start = datetime(2024, 1, 1, tzinfo=UTC)
    rows = [
        {
            "wallet": "w",
            "asset": str(i),
            "condition_id": str(i),
            "cost": 100.0,
            "pnl": 5.0,
            "event_at": (start + timedelta(days=i * 3)).isoformat(),
            "known_at": (start + timedelta(days=i * 3)).isoformat(),
        }
        for i in range(101)
    ]
    rows[70]["condition_id"] = "0"
    rows[80]["known_at"] = (start + timedelta(days=310)).isoformat()
    result = cohorts(rows)
    assert len(result) == 1
    assert result[0]["features"]["markets"] == 61
    assert "0" not in result[0]["target_markets"]
    assert "80" not in result[0]["target_markets"]
    assert not set(result[0]["feature_markets"]) & set(result[0]["target_markets"])


def test_restore_preserves_work_and_rejects_different_commit(tmp_path, monkeypatch):
    from research.overnight_run import restore

    source = tmp_path / "source"
    atomic(
        source / "run.json",
        {"tested_sha": "a", "updated_at": "2026-11-30", "completed_chunks": ["done"]},
    )
    seal(source, "saved")
    monkeypatch.setenv("GITHUB_SHA", "b")
    with pytest.raises(ValueError, match="same-commit"):
        restore(source, tmp_path / "bad")
    monkeypatch.setenv("GITHUB_SHA", "a")
    restore(source, tmp_path / "restored")
    assert json.loads((tmp_path / "restored/run.json").read_text())["completed_chunks"] == ["done"]


def test_compact_archives_before_removing_and_preserves_training_rows(tmp_path):
    import gzip
    import zipfile

    from research.overnight_run import aggregate, compact

    root = tmp_path / "state"
    atomic(
        root / "run.json",
        {
            "completed_trials": ["first", "later"],
            "completed_chunks": ["done"],
            "failures": [],
            "early_stop": "Checkpoint storage cap reached",
        },
    )
    for trial in ("first", "later"):
        d = root / "captures" / trial
        atomic(d / "capture-manifest.json", {"trades_read": 2, "wallets": []})
        (d / "observations.jsonl.gz").write_bytes(gzip.compress(b""))
        (d / "raw").mkdir()
        (d / "raw/payload.json.gz").write_bytes(gzip.compress(trial.encode()))
    seal(root, "saved")
    result = compact(root, tmp_path / "archive.zip")
    assert result["removed_active_bytes"] > 0
    assert (root / "captures/first/raw/payload.json.gz").exists()
    assert not (root / "captures/later/raw/payload.json.gz").exists()
    with zipfile.ZipFile(tmp_path / "archive.zip") as z:
        assert gzip.decompress(z.read("captures/later/raw/payload.json.gz")) == b"later"
    verify(root)
    saved = json.loads((root / "captures/later/capture-manifest.json").read_text())["raw_archive"]
    compact(root, tmp_path / "second.zip")
    assert (
        json.loads((root / "captures/later/capture-manifest.json").read_text())["raw_archive"]
        == saved
    )
    state = json.loads((root / "run.json").read_text())
    assert "early_stop" not in state and state["completed_chunks"] == ["done"]
    assert json.loads((root / "heartbeat.json").read_text())["completed"] == 2
    assert aggregate(root) == []


def test_compact_refuses_unverified_archive_without_deleting_raw(tmp_path, monkeypatch):
    import zipfile

    from research.overnight_run import compact

    root = tmp_path / "state"
    atomic(root / "run.json", {"completed_trials": []})
    seal(root, "saved")
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *a, **k: b"corrupted")
    with pytest.raises(ValueError, match="verification"):
        compact(root, tmp_path / "bad.zip")
    assert not (tmp_path / "bad.zip").exists()
    verify(root)
