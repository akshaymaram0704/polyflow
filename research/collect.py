"""Reproducible public Polymarket capture, preserving raw payloads and collection time.

python -m research.collect --output research/data/capture-YYYYMMDD --wallets 30
Current-wallet sampling is NOT a historical investable universe. Closed-position
records are cumulative and their timestamp is not certified as known-at time.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx


async def collect(output: Path, wallets: int = 30, pages: int = 6):
    output.mkdir(parents=True, exist_ok=False)
    started = datetime.now(UTC).isoformat()
    manifest = {
        "started_at": started,
        "source": "official_polymarket_public_apis",
        "wallet_selection": "first distinct wallets in latest public trades; current-activity bias",
        "wallet_limit": wallets,
        "closed_pages_limit": pages,
        "requests": [],
        "limitations": [
            "not point-in-time historical universe",
            "bounded API pages",
            "closed positions are cumulative, not trade-level realized cashflows",
            "no historical book depth, fees, opening inventory, deposits or withdrawals",
            "all records known_at collection time; no retrospective timestamp substitution",
        ],
    }
    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=25) as client:

        async def get(name, url, params):
            async with sem:
                entry = {
                    "file": name + ".json",
                    "url": url,
                    "params": params,
                    "requested_at": datetime.now(UTC).isoformat(),
                }
                data = None
                for attempt in range(3):
                    try:
                        response = await client.get(url, params=params)
                        entry["status"] = response.status_code
                        if response.status_code == 429 or response.status_code >= 500:
                            await asyncio.sleep(2**attempt)
                            continue
                        response.raise_for_status()
                        data = response.json()
                        break
                    except (httpx.HTTPError, ValueError) as exc:
                        entry["error_type"] = type(exc).__name__
                entry["observed_at"] = datetime.now(UTC).isoformat()
                if data is not None:
                    payload = json.dumps(data, sort_keys=True, indent=2).encode()
                    (output / entry["file"]).write_bytes(payload)
                    entry["sha256"] = hashlib.sha256(payload).hexdigest()
                    entry["rows"] = len(data) if isinstance(data, list) else None
                manifest["requests"].append(entry)
                return data, entry["observed_at"]

        trades, _ = await get(
            "discovery-trades",
            "https://data-api.polymarket.com/trades",
            {"limit": 1000, "takerOnly": "false"},
        )
        markets, _ = await get(
            "markets",
            "https://gamma-api.polymarket.com/markets",
            {"limit": 100, "active": "true", "closed": "false"},
        )
        addresses = list(
            dict.fromkeys(t["proxyWallet"].lower() for t in trades or [] if t.get("proxyWallet"))
        )[:wallets]
        observations = []

        async def wallet_history(wallet):
            closed_count = 0
            for page in range(pages):
                batch, known = await get(
                    f"closed-{wallet}-{page}",
                    "https://data-api.polymarket.com/closed-positions",
                    {
                        "user": wallet,
                        "limit": 50,
                        "offset": page * 50,
                        "sortBy": "TIMESTAMP",
                        "sortDirection": "DESC",
                    },
                )
                if batch is None:
                    break
                for raw in batch:
                    try:
                        cost = float(raw["avgPrice"]) * float(raw["totalBought"])
                        observations.append(
                            {
                                "wallet": wallet,
                                "asset": raw["asset"],
                                "condition_id": raw["conditionId"],
                                "event_at": datetime.fromtimestamp(
                                    raw["timestamp"], UTC
                                ).isoformat(),
                                "known_at": known,
                                "cost": cost,
                                "pnl": float(raw["realizedPnl"]),
                                "source": "polymarket_closed_positions",
                            }
                        )
                    except (KeyError, TypeError, ValueError, OverflowError):
                        continue
                closed_count += len(batch)
                if len(batch) < 50:
                    break
            await get(
                f"trades-{wallet}",
                "https://data-api.polymarket.com/trades",
                {"user": wallet, "limit": 500, "takerOnly": "false"},
            )
            return {
                "wallet": wallet,
                "closed_rows": closed_count,
                "possibly_truncated": closed_count >= pages * 50,
            }

        manifest["wallets"] = await asyncio.gather(*(wallet_history(w) for w in addresses))
        if markets:
            for market in markets[:3]:
                tokens = market.get("clobTokenIds", [])
                tokens = json.loads(tokens) if isinstance(tokens, str) else tokens
                if tokens:
                    await get(
                        "book-" + tokens[0],
                        "https://clob.polymarket.com/book",
                        {"token_id": tokens[0]},
                    )
                    await get(
                        "prices-" + tokens[0],
                        "https://clob.polymarket.com/prices-history",
                        {"market": tokens[0], "interval": "max", "fidelity": 60},
                    )
    observations.sort(key=lambda r: (r["wallet"], r["event_at"], r["asset"]))
    (output / "observations.jsonl").write_text("".join(json.dumps(r) + "\n" for r in observations))
    manifest["finished_at"] = datetime.now(UTC).isoformat()
    manifest["observation_rows"] = len(observations)
    manifest["event_start"] = min((r["event_at"] for r in observations), default=None)
    manifest["event_end"] = max((r["event_at"] for r in observations), default=None)
    manifest["closed_markets"] = len({r["condition_id"] for r in observations})
    manifest["requests"].sort(key=lambda r: r["file"])
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(
        json.dumps(
            {k: v for k, v in manifest.items() if k not in ("requests", "wallets")}, indent=2
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wallets", type=int, default=30, choices=range(1, 101))
    parser.add_argument("--pages", type=int, default=6, choices=range(1, 101))
    args = parser.parse_args()
    asyncio.run(collect(args.output, args.wallets, args.pages))
