import pytest


@pytest.mark.asyncio
async def test_leaderboard_provenance_and_no_fabricated_skill(client):
    response = await client.get("/traders/leaderboard")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    rows = response.json()
    assert rows and all(r["data_source"] == "synthetic" for r in rows)
    assert all(r["skill_score"] is None and r["copyability_score"] is None for r in rows)
    assert all(r["model_version"] == "realized-nig-v2-loss-aware-unvalidated" for r in rows)
    assert [r["proxy_wallet"] for r in rows] == sorted(r["proxy_wallet"] for r in rows)


@pytest.mark.asyncio
async def test_unknown_window_rejected(client):
    assert (await client.get("/traders/leaderboard?window=7d")).status_code == 422


@pytest.mark.asyncio
async def test_read_status_and_empty_pagination(client):
    assert (await client.get("/traders/status")).json()["model_status"] == "unvalidated"
    assert (await client.get("/traders/leaderboard?offset=1000000")).json() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/trading/status", "/trading/orders", "/copy/followers"])
async def test_operator_reads_require_authentication(client, path):
    assert (await client.get(path, headers={"Authorization": ""})).status_code == 401


@pytest.mark.asyncio
async def test_no_operator_token_fails_closed(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "operator_token", "")
    assert (await client.post("/trading/execute")).status_code == 503


@pytest.mark.asyncio
async def test_portfolio_creation_policy_validation_and_pause(client):
    result = await client.post("/copy/followers", json={"capital": 1000})
    assert result.status_code == 201
    follower = result.json()
    assert follower["policy"]["paused"]
    invalid = {**follower["policy"], "max_market_fraction": 2}
    assert (
        await client.put(f"/copy/followers/{follower['id']}/policy", json=invalid)
    ).status_code == 422
    detail = (await client.get(f"/copy/followers/{follower['id']}")).json()
    assert detail["cash"] == 1000 and detail["net_asset_value"] is None
    response = await client.post("/copy/pause-all", json={"paused": True})
    assert response.json()["paused"]
    await client.post("/copy/pause-all", json={"paused": False})


@pytest.mark.asyncio
async def test_synthetic_backtest_clearly_labeled(client):
    data = (await client.get("/backtest")).json()
    assert data["params"]["data_source"] == "synthetic"
    assert not data["params"]["costs_included"]


@pytest.mark.asyncio
async def test_api_datetimes_have_utc_offset(client):
    row = (await client.get("/traders/leaderboard?limit=1")).json()[0]
    assert row["computed_at"].endswith(("Z", "+00:00"))
    market = (await client.get("/markets?limit=1")).json()[0]
    assert market["updated_at"].endswith(("Z", "+00:00"))
