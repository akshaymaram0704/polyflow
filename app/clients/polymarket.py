"""Polymarket read-only API client.

Wraps the three public, key-less Polymarket data surfaces:

* Gamma      (``gamma-api.polymarket.com``)  — market / event catalog + metadata
* Data API   (``data-api.polymarket.com``)   — trades, positions, holders, value
* CLOB reads (``clob.polymarket.com``)        — spot price, order book, price history

Every method returns **normalized dicts** with stable snake_case keys so the rest
of PolyFlow is insulated from Polymarket's raw field naming (which mixes camelCase
and JSON-encoded string arrays). Parsing is defensive: missing/renamed fields
degrade to sane defaults rather than raising.
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, datetime
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import Settings, settings
from app.logging import get_logger

log = get_logger(__name__)


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #
def _as_list(value: Any) -> list:
    """Gamma encodes arrays as JSON strings (e.g. '["Yes","No"]'). Normalize."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else [parsed]
        except (json.JSONDecodeError, ValueError):
            return [value] if value else []
    return [value]


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _as_dt(value: Any) -> datetime | None:
    """Parse either a unix timestamp (Data API) or ISO string (Gamma)."""
    if value in (None, "", 0):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            try:
                return datetime.fromtimestamp(float(value), tz=UTC)
            except ValueError:
                return None
    return None


def normalize_market(raw: dict) -> dict:
    tags = list(raw.get("tags") or [])
    for event in raw.get("events") or []:
        tags.extend(event.get("tags") or [])
    category = raw.get("category") or next(
        (
            t
            for t in tags
            if isinstance(t, dict)
            and (t.get("slug") or "").lower()
            in {
                "sports",
                "politics",
                "crypto",
                "economics",
                "finance",
                "business",
                "culture",
                "science",
                "technology",
            }
        ),
        None,
    )
    category = category or (tags[0] if tags else None)
    if isinstance(category, dict):
        category = category.get("label") or category.get("slug")
    return {
        "condition_id": raw.get("conditionId") or raw.get("condition_id") or raw.get("id"),
        "question": raw.get("question") or raw.get("title") or "",
        "slug": raw.get("slug"),
        "category": str(category) if category is not None else None,
        "outcomes": _as_list(raw.get("outcomes")),
        "clob_token_ids": _as_list(raw.get("clobTokenIds") or raw.get("clob_token_ids")),
        "outcome_prices": [_as_float(p) for p in _as_list(raw.get("outcomePrices"))],
        "volume": _as_float(raw.get("volumeNum") or raw.get("volume")),
        "liquidity": _as_float(raw.get("liquidityNum") or raw.get("liquidity")),
        "active": bool(raw.get("active", True)),
        "closed": bool(raw.get("closed", False)),
        "start_date": _as_dt(raw.get("startDate") or raw.get("start_date")),
        "end_date": _as_dt(raw.get("endDate") or raw.get("end_date")),
    }


def normalize_position(raw: dict) -> dict:
    raw = data_api_aliases(raw)
    return {
        "proxy_wallet": raw.get("proxyWallet") or raw.get("user") or raw.get("wallet"),
        "username": raw.get("name") or raw.get("pseudonym"),
        "asset": str(raw.get("asset") or raw.get("tokenId") or ""),
        "condition_id": raw.get("conditionId") or raw.get("condition_id"),
        "outcome": raw.get("outcome"),
        "size": _as_float(raw.get("size")),
        "avg_price": _as_float(raw.get("avgPrice")),
        "cur_price": _as_float(raw.get("curPrice")),
        "initial_value": _as_float(raw.get("initialValue")),
        "current_value": _as_float(raw.get("currentValue")),
        "cash_pnl": _as_float(raw.get("cashPnl")),
        # Canonical fraction, derived from amounts; do not guess upstream units.
        "percent_pnl": (
            _as_float(raw.get("cashPnl")) / _as_float(raw.get("initialValue"))
            if _as_float(raw.get("initialValue")) > 0
            else 0.0
        ),
        "realized_pnl": _as_float(raw.get("realizedPnl")),
        "redeemable": bool(raw.get("redeemable", False)),
    }


def normalize_trade(raw: dict) -> dict:
    raw = data_api_aliases(raw)
    return {
        "tx_hash": raw.get("transactionHash") or raw.get("txHash"),
        "upstream_id": raw.get("id") or raw.get("tradeId"),
        "title": raw.get("title") or raw.get("question") or "",
        "event_slug": raw.get("eventSlug"),
        "wallet": raw.get("proxyWallet") or raw.get("user") or raw.get("wallet"),
        "asset": str(raw.get("asset") or raw.get("tokenId") or ""),
        "condition_id": raw.get("conditionId") or raw.get("condition_id"),
        "outcome": raw.get("outcome"),
        "side": (raw.get("side") or "").upper() or None,
        "price": _as_float(raw.get("price")),
        "size": _as_float(raw.get("size")),
        "usd_value": _as_float(raw.get("usdcSize"))
        if raw.get("usdcSize") is not None
        else _as_float(raw.get("size")) * _as_float(raw.get("price")),
        "timestamp": _as_dt(raw.get("timestamp")),
    }


def normalize_holder(raw: dict) -> dict:
    raw = data_api_aliases(raw)
    return {
        "wallet": raw.get("proxyWallet") or raw.get("user") or raw.get("wallet"),
        "amount": _as_float(raw.get("amount") or raw.get("shares") or raw.get("balance")),
    }


def data_api_aliases(raw: dict) -> dict:
    """Adapt documented v2 fields while preserving raw fields and v1 captures.

    current_size is the open holding; total_size is lifetime bought shares.
    In particular, a CLOSED position's near-zero entry_cost_usdc must never be
    substituted for its historical total_size * avg_price opportunity basis.
    """
    aliases = {
        "proxy_wallet": "proxyWallet",
        "token_id": "asset",
        "condition_id": "conditionId",
        "transaction_hash": "transactionHash",
        "event_slug": "eventSlug",
        "current_size": "size",
        "avg_price": "avgPrice",
        "current_price": "curPrice",
        "entry_cost_usdc": "initialValue",
        "current_value": "currentValue",
        "unrealized_pnl": "cashPnl",
        "realized_pnl": "realizedPnl",
        "total_size": "totalBought",
        "last_event_at": "timestamp",
    }
    return {**raw, **{old: raw[new] for new, old in aliases.items() if new in raw}}


def _flatten_holders(data: Any) -> list[dict]:
    """Normalize the several shapes the Data API /holders endpoint returns.

    Seen in the wild:
      * ``[{"token": "...", "holders": [ {proxyWallet, amount}, ... ]}, ...]``  (per-token groups)
      * ``{"holders": [ ... ]}``
      * a bare ``[ {proxyWallet, amount}, ... ]``
    Returns a flat list of holder dicts.
    """
    if data is None:
        return []
    if isinstance(data, dict):
        data = data.get("holders", [])
    out: list[dict] = []
    for item in data or []:
        if isinstance(item, dict) and isinstance(item.get("holders"), list):
            out.extend(item["holders"])
        elif isinstance(item, dict):
            out.append(item)
    return out


# --------------------------------------------------------------------------- #
# Client interface + live implementation
# --------------------------------------------------------------------------- #
class BasePolymarketClient:
    """Interface shared by the live and fixture clients."""

    async def get_markets(
        self,
        limit: int = 500,
        active: bool = True,
        min_volume: float = 0.0,
        order: str = "volumeNum",
        ascending: bool = False,
        extra_params: dict | None = None,
    ) -> list[dict]:
        raise NotImplementedError

    async def get_market(self, condition_id: str) -> dict | None:
        raise NotImplementedError

    async def get_trades(
        self, condition_id: str | None = None, user: str | None = None, limit: int = 100
    ) -> list[dict]:
        raise NotImplementedError

    async def get_positions(self, user: str, limit: int = 100) -> list[dict]:
        raise NotImplementedError

    async def get_holders(self, condition_id: str, limit: int = 50) -> list[dict]:
        raise NotImplementedError

    async def get_price(self, token_id: str, side: str = "buy") -> float | None:
        raise NotImplementedError

    async def aclose(self) -> None:  # pragma: no cover - trivial
        pass


class LivePolymarketClient(BasePolymarketClient):
    """Live client hitting the public Polymarket HTTP APIs."""

    def __init__(self, cfg: Settings | None = None) -> None:
        self.cfg = cfg or settings
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0),
            headers={"User-Agent": "PolyFlow/0.1 (+analytics)"},
            limits=httpx.Limits(max_connections=self.cfg.http_concurrency * 2),
        )
        self._sem = asyncio.Semaphore(self.cfg.http_concurrency)

    @retry(
        retry=retry_if_exception(
            lambda exc: (
                isinstance(exc, httpx.TransportError)
                or (
                    isinstance(exc, httpx.HTTPStatusError)
                    and (exc.response.status_code in (408, 429) or exc.response.status_code >= 500)
                )
            )
        ),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, max=20),
        reraise=True,
    )
    async def _get(self, url: str, params: dict | None = None) -> Any:
        async with self._sem:
            resp = await self._client.get(url, params=params)
            # Honor Retry-After on 429 before tenacity's own back-off.
            if resp.status_code == 429:
                delay = float(resp.headers.get("retry-after", 0) or 0)
                if delay:
                    await asyncio.sleep(min(delay, 20))
            resp.raise_for_status()
            return resp.json()

    async def get_markets(
        self,
        limit: int = 500,
        active: bool = True,
        min_volume: float = 0.0,
        order: str = "volumeNum",
        ascending: bool = False,
        extra_params: dict | None = None,
    ) -> list[dict]:
        """Page through Gamma /markets. ``order``/``ascending`` control sorting —
        e.g. ``order='endDate', ascending=True`` surfaces soonest-resolving (live/
        in-play) markets. ``extra_params`` passes Gamma filters like
        ``end_date_max`` to restrict to markets ending soon."""
        collected: list[dict] = []
        offset, page = 0, min(limit, 100)
        while len(collected) < limit:
            params = {
                "limit": page,
                "offset": offset,
                "active": str(active).lower(),
                "closed": "false",
                "order": order,
                "ascending": str(ascending).lower(),
            }
            if min_volume:
                params["volume_num_min"] = min_volume
            if extra_params:
                params.update(extra_params)
            batch = await self._get(f"{self.cfg.gamma_url}/markets", params)
            if not batch:
                break
            collected.extend(normalize_market(m) for m in batch)
            offset += page
            if len(batch) < page:
                break
        return collected[:limit]

    async def get_sports_markets(self, limit: int = 300) -> list[dict]:
        """Use official event tags, not ambiguous words such as 'win' or 'champion'."""
        tag = await self._get(f"{self.cfg.gamma_url}/tags/slug/sports")
        if tag.get("slug") != "sports" or not tag.get("id"):
            raise ValueError("Official sports tag unavailable")
        from datetime import timedelta

        from app.db.base import utcnow

        by_condition = {}
        now = utcnow()
        for extra in (
            {"order": "liquidity", "ascending": "false"},
            {
                "order": "endDate",
                "ascending": "true",
                "end_date_min": now.isoformat(),
                "end_date_max": (now + timedelta(days=2)).isoformat(),
            },
        ):
            events = await self._get(
                f"{self.cfg.gamma_url}/events",
                {"tag_id": tag["id"], "active": "true", "closed": "false", "limit": 40, **extra},
            )
            for event in events:
                if not any(str(t.get("id")) == str(tag["id"]) for t in event.get("tags", [])):
                    continue
                for raw in event.get("markets", []):
                    if raw.get("closed") or not raw.get("active", True):
                        continue
                    row = normalize_market({**raw, "tags": event["tags"]})
                    row["category"] = "Sports"  # explicit official event membership
                    row["_event_slug"] = event.get("slug")
                    by_condition[row["condition_id"]] = row
        return sorted(by_condition.values(), key=lambda m: m["liquidity"], reverse=True)[:limit]

    async def get_market(self, condition_id: str) -> dict | None:
        params = {"condition_ids": condition_id}
        batch = await self._get(f"{self.cfg.gamma_url}/markets", params)
        if not batch:
            return None
        raw = batch[0]
        if not raw.get("tags") and raw.get("id") is not None:
            raw["tags"] = await self._get(f"{self.cfg.gamma_url}/markets/{raw['id']}/tags")
        return normalize_market(raw)

    async def get_trades(
        self, condition_id: str | None = None, user: str | None = None, limit: int = 100
    ) -> list[dict]:
        params: dict[str, Any] = {"limit": min(limit, 1000), "taker_only": "false"}
        if condition_id:
            params["condition"] = condition_id
        if user:
            params["user"] = user
        data, _ = await self._data_page("trades", params)
        return [normalize_trade(t) for t in data]

    async def get_recent_trades(self, user: str, since: int) -> list[dict]:
        end = int(datetime.now(UTC).timestamp())
        rows = await self._pages(
            "trades", user, page=500, cap=2000, start=since, end=end, taker_only="false"
        )
        return [normalize_trade(t) for t in rows]

    async def get_price_history(self, asset: str, start: int, end: int) -> list[dict]:
        raw = await self._get(
            f"{self.cfg.clob_url}/prices-history",
            {"market": asset, "startTs": start, "endTs": end, "fidelity": 1},
        )
        if not isinstance(raw, dict) or not isinstance(raw.get("history"), list):
            raise ValueError("Price history unavailable")
        return raw["history"]

    async def get_positions(self, user: str, limit: int = 100) -> list[dict]:
        # Never replace a complete book with a silently truncated page.
        data = await self._pages(
            "positions",
            user,
            page=500,
            cap=10500,
            sort_by="TOKENS",
            sort_direction="DESC",
            filter_amount=0,
        )
        return [normalize_position(p) for p in data]

    async def _data_page(self, endpoint: str, params: dict) -> tuple[list[dict], str | None]:
        base = self.cfg.data_api_url.rstrip("/").removesuffix("/v2")
        payload = await self._get(f"{base}/v2/{endpoint}", params)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise ValueError("Unexpected Data API v2 response envelope")
        pagination = payload.get("pagination")
        if not isinstance(pagination, dict) or "next_cursor" not in pagination:
            raise ValueError("Data API v2 pagination proof unavailable")
        cursor = pagination["next_cursor"]
        if cursor is not None and (not isinstance(cursor, str) or not cursor):
            raise ValueError("Invalid Data API v2 cursor")
        if pagination.get("has_more") and cursor is None:
            raise ValueError("Data API v2 returned incomplete pagination")
        if any(not isinstance(row, dict) for row in payload["data"]):
            raise ValueError("Invalid Data API v2 row")
        return payload["data"], cursor

    async def _pages(
        self, endpoint: str, user: str, *, page: int, cap: int, complete: bool = True, **params
    ) -> list[dict]:
        rows = []
        cursor = None
        seen = set()
        while len(rows) < cap:
            query = {"user": user, "limit": min(page, cap - len(rows)), **params}
            if cursor:
                query["cursor"] = cursor
            batch, next_cursor = await self._data_page(endpoint, query)
            rows.extend(batch)
            if next_cursor is None:
                if len(rows) > cap and complete:
                    raise ValueError(f"{endpoint} coverage cap reached; snapshot not replaced")
                return rows[:cap]
            if next_cursor in seen or not batch:
                raise ValueError("Data API v2 cursor failed to advance")
            seen.add(next_cursor)
            cursor = next_cursor
        if not complete:
            return rows[:cap]
        raise ValueError(f"{endpoint} coverage cap reached; snapshot not replaced")

    async def get_closed_positions(self, user: str) -> list[dict]:
        # A bounded recent history is allowed, but never described as complete.
        rows = await self._pages(
            "positions",
            user,
            page=50,
            cap=self.cfg.history_positions_limit,
            complete=False,
            status="CLOSED",
            sort_by="TIMESTAMP",
            sort_direction="DESC",
        )
        return [data_api_aliases(row) for row in rows]

    async def get_book(self, token_id: str) -> dict:
        rows = await self.get_books([token_id])
        if len(rows) != 1 or rows[0].get("asset_id") != token_id:
            raise ValueError("Executable order book unavailable for requested token")
        return rows[0]

    async def get_books(self, token_ids: list[str]) -> list[dict]:
        # Official read-only batch endpoint avoids reusing cached GET query responses.
        response = await self._client.post(
            f"{self.cfg.clob_url}/books",
            json=[{"token_id": token_id} for token_id in token_ids],
            timeout=8,
            headers={"Cache-Control": "no-cache"},
        )
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list) or any(r.get("asset_id") not in token_ids for r in rows):
            raise ValueError("Unexpected book identities")
        from app.db.base import utcnow

        received = utcnow().isoformat()
        return [
            {**r, "verified_at": received, "verification_source": "official_clob_rest"}
            for r in rows
        ]

    async def get_fee_info(self, condition_id: str) -> dict:
        return await self._get(f"{self.cfg.clob_url}/clob-markets/{condition_id}")

    async def get_resolution(self, condition_id: str) -> dict:
        return await self._get(f"{self.cfg.clob_url}/markets/{condition_id}")

    async def get_holders(self, condition_id: str, limit: int = 50) -> list[dict]:
        params = {"condition": condition_id, "limit": min(limit, 20)}
        data, _ = await self._data_page("holders", params)
        return [normalize_holder(h) for h in _flatten_holders(data)]

    async def get_price(self, token_id: str, side: str = "buy") -> float | None:
        params = {"token_id": token_id, "side": side}
        data = await self._get(f"{self.cfg.clob_url}/price", params)
        return _as_float(data.get("price")) if isinstance(data, dict) else None

    async def aclose(self) -> None:
        await self._client.aclose()


_client: BasePolymarketClient | None = None


def get_client() -> BasePolymarketClient:
    """Return the process-wide client, honoring fixtures mode."""
    global _client
    if _client is None:
        if settings.use_fixtures:
            from app.clients.fixtures import FixturePolymarketClient

            _client = FixturePolymarketClient()
            log.info("Polymarket client: FIXTURES mode")
        else:
            _client = LivePolymarketClient()
            log.info("Polymarket client: LIVE mode (%s)", settings.gamma_url)
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None
