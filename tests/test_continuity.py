"""Bad outcomes recover without interrupting other outcomes or crossing label gaps."""

import json
from datetime import timedelta

from app.alpha.continuity import ContinuousRecorder
from app.db.base import utcnow


def book(asset, at, bid=0.4, ask=0.6):
    return dict(
        event_type="book",
        asset_id=asset,
        market="m",
        timestamp=str(int(at.timestamp() * 1000)),
        bids=[dict(price=bid, size=100)],
        asks=[dict(price=ask, size=100)],
    )


def recorder():
    return ContinuousRecorder(
        {a: dict(market="m", outcome=a, category="Sports") for a in ("a", "b")}, "transport", 1
    )


async def test_local_recovery_preserves_healthy_outcome_and_resets_label_segment():
    r = recorder()
    now = utcnow()
    _, first = r.consume(book("a", now), now)
    r.consume(book("b", now), now)
    tape, samples = r.consume(
        book("a", now + timedelta(seconds=2), bid=0.8), now + timedelta(seconds=2)
    )
    assert not samples and tape[0]["valid"] is False
    assert "crossed" in tape[0]["raw"]["_recording_rejection"]
    _, healthy = r.consume(
        book("b", now + timedelta(seconds=3), bid=0.45), now + timedelta(seconds=3)
    )
    assert healthy[0]["connection"] == "transport"
    assert healthy[0]["features"]["rolling_window_seconds"] == 3

    class Socket:
        sent = []

        async def send(self, message):
            self.sent.append(json.loads(message))

    ws = Socket()
    await r.recover(ws, float("inf"))
    assert ws.sent == [
        {"assets_ids": ["a"], "operation": "unsubscribe"},
        {"assets_ids": ["a"], "operation": "subscribe"},
    ]
    _, recovered = r.consume(book("a", now + timedelta(seconds=4)), now + timedelta(seconds=4))
    assert recovered[0]["connection"] != first[0]["connection"]
    assert recovered[0]["features"]["rolling_window_seconds"] == 0
    assert r.diagnostics()["outcome_recoveries"] == 1
    assert r.diagnostics()["outcomes_waiting_for_snapshot"] == 0


def test_bad_asset_in_multi_outcome_delta_does_not_discard_good_asset():
    r = recorder()
    now = utcnow()
    for asset in ("a", "b"):
        r.consume(book(asset, now), now)
    event = dict(
        event_type="price_change",
        market="m",
        timestamp=str(int((now + timedelta(seconds=2)).timestamp() * 1000)),
        price_changes=[
            dict(asset_id="a", price=0.7, size=1, side="BUY"),
            dict(asset_id="b", price=0.4, size=50, side="BUY", best_bid=0.4, best_ask=0.6),
        ],
    )
    tape, samples = r.consume(event, now + timedelta(seconds=2))
    assert [s["asset"] for s in samples] == ["b"]
    assert sorted(t["valid"] for t in tape) == [False, True]
    assert r.diagnostics()["rejected_events"] == 1


def test_catalog_update_does_not_reset_existing_book():
    r = recorder()
    now = utcnow()
    r.consume(book("a", now), now)
    before = r.recorders["a"]
    added, removed = r.update_metadata(
        {
            "a": dict(market="m", outcome="A", category="Sports"),
            "c": dict(market="m", outcome="C", category="Sports"),
        }
    )
    assert added == {"c"} and removed == {"b"}
    assert r.recorders["a"] is before and "a" in before.books


def test_capture_deadline_expires_after_wall_clock_jump(monkeypatch):
    from research import record_sports

    monkeypatch.setattr(record_sports.time, "monotonic", lambda: 100)
    assert record_sports.remaining_seconds(99, utcnow() - timedelta(minutes=21), 20) == 0
