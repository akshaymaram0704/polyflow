"""Engineering fixtures: these test temporal integrity, never investment performance."""

from datetime import timedelta

import httpx
import pytest

from app.db.base import utcnow
from app.scoring.correlation import overlap
from app.scoring.follower import FEATURES, VERSION, predict


def artifact(now):
    return {
        "version": VERSION,
        "enabled": True,
        "validation_status": "PASSED",
        "trained_at": (now - timedelta(days=1)).isoformat(),
        "training_cutoff": (now - timedelta(days=2)).isoformat(),
        "center": [0] * 8,
        "scale": [1] * 8,
        "min": [0] * 8,
        "max": [1] * 8,
        "coefficients": [0] * 8,
        "intercept": 0.1,
        "residual_std": 0.2,
        "uncertainty_penalty": 0.05,
    }


def test_model_abstains_without_valid_temporal_and_statistical_support():
    now = utcnow()
    assert predict(None, None, at=now)["mean"] is None
    model = artifact(now)
    assert predict(model, [0.5] * len(FEATURES), at=now)["lower"] == pytest.approx(0.05)
    for key, value in [
        ("enabled", False),
        ("validation_status", "FAILED"),
        ("trained_at", (now + timedelta(days=1)).isoformat()),
        ("scale", [0] * 8),
        ("coefficients", []),
        ("intercept", float("nan")),
    ]:
        assert predict({**model, key: value}, [0.5] * 8, at=now)["mean"] is None
    assert predict(model, [2] * 8, at=now)["status"] == "OUT OF TRAINING RANGE"


def test_training_rejects_synthetic_labels_and_purges_unknown_outcomes():
    pytest.importorskip("sklearn")
    from research.follower_model import train

    now = utcnow() - timedelta(days=400)
    rows = [
        {
            "source": "synthetic",
            "market": str(i),
            "features": [0.5] * 8,
            "features_known_at": (now + timedelta(days=i)).isoformat(),
            "entered_at": (now + timedelta(days=i)).isoformat(),
            "outcome_known_at": (now + timedelta(days=i + 100)).isoformat(),
            "return_net": 0.1,
        }
        for i in range(200)
    ]
    assert train(rows)["eligible_markets"] == 0
    for row in rows:
        row["source"] = "observed_paper_roundtrip"
    result = train(rows)
    assert result["validation_status"] == "INSUFFICIENT EVIDENCE"
    assert result["test"] is None and not result["enabled"]


def test_overlapping_traders_require_distinct_opportunities():
    left = [{"condition_id": str(i), "asset": str(i), "side": "BUY"} for i in range(20)]
    assert overlap(left, left)["directional_jaccard"] == 1
    assert not overlap(left, [left[0]] * 1000)["sufficient"]
    right = [{**r, "side": "SELL"} for r in left]
    assert overlap(left, right)["market_jaccard"] == 1
    assert overlap(left, right)["directional_jaccard"] == 0
    assert overlap(left, right)["return_correlation"] is None


@pytest.mark.asyncio
async def test_public_wallet_pages_and_books_preserve_upstream_timestamps():
    from app.clients.polymarket import LivePolymarketClient

    requests = []
    raw = {
        "proxyWallet": "0xabc",
        "asset": "123",
        "conditionId": "c",
        "side": "BUY",
        "price": 0.5,
        "size": 1,
        "timestamp": 1700000000,
        "transactionHash": "0xtx",
        "outcome": "Under",
    }

    def handler(request):
        requests.append(request)
        if request.url.path == "/books":
            assert request.method == "POST"
            return httpx.Response(200, json=[{"asset_id": "123", "timestamp": "1700000000000"}])
        assert request.url.path == "/v2/trades"
        first = "cursor" not in request.url.params
        return httpx.Response(
            200,
            json={
                "data": [raw] * (500 if first else 1),
                "pagination": {"next_cursor": "page-2" if first else None},
            },
        )

    client = LivePolymarketClient()
    await client._client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        rows = await client.get_recent_trades("0xabc", 1699999000)
        assert len(rows) == 501 and rows[-1]["outcome"] == "Under"
        assert requests[0].url.params["taker_only"] == "false"
        assert requests[0].url.params["end"] == requests[1].url.params["end"]
        assert requests[1].url.params["cursor"] == "page-2"
        book = await client.get_book("123")
        assert book["timestamp"] == "1700000000000"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_recorded_replay_never_uses_a_future_quote():
    from research.copy_validation import replay_capture

    now = utcnow()
    trade = {
        "wallet": "0x" + "ab" * 20,
        "asset": "a",
        "condition_id": "m",
        "tx_hash": "t",
        "timestamp": now.isoformat(),
        "side": "BUY",
        "price": 0.5,
        "size": 100,
    }
    event = {
        **trade,
        "id": "e",
        "event_at": now.isoformat(),
        "title": "test",
        "outcome": "Under",
        "raw": trade,
    }
    data = {
        "events": [event],
        "rankings": [
            {
                "wallet": trade["wallet"],
                "as_of": (now - timedelta(seconds=1)).isoformat(),
                "model_version": "test",
                "eligible": True,
                "score": 60,
                "evidence": {"confidence_weight": 0.9},
            }
        ],
        "quotes": [
            {
                "asset": "a",
                "fee": {"rate": 0},
                "observed_at": (now + timedelta(seconds=6)).isoformat(),
                "quote_at": (now + timedelta(seconds=6)).isoformat(),
            }
        ],
        "resolutions": [],
    }
    result = await replay_capture(data, 5)
    assert result["missing_quote"] == 1 and result["net_return"] is None
    assert result["copied"] == 0
