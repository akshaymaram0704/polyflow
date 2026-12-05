"""Public event recorder. Source time is never replaced with ingestion time.

Raw snapshots/deltas form a replayable tape. Derived full-depth samples are throttled
per token; trades are always retained. Reconnects require a fresh complete book.
No price-change event is interpreted as a trade or a cancellation as a maker fill.
"""

import asyncio
import hashlib
import json
import math
import statistics
import time
import uuid
from collections import Counter, defaultdict, deque
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.clients.polymarket import get_client
from app.clients.websocket import PriceStreamer
from app.config import settings
from app.copying.simulator import book_time
from app.db.alpha import MarketDefinition, MarketSample, TapeEvent
from app.db.base import utcnow
from app.db.evidence import CopyPosition
from app.db.models import Market
from app.db.product import LeaderEvent
from app.db.session import SessionLocal
from app.services.health import feed_update


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def levels(rows, reverse=False):
    result = {}
    for row in rows:
        p, q = float(row["price"]), float(row["size"])
        if not math.isfinite(p) or not math.isfinite(q) or not 0 < p < 1 or q < 0:
            raise ValueError("invalid book price/size")
        if p in result:
            raise ValueError("duplicate book level")
        if q:
            result[p] = q
    return dict(sorted(result.items(), reverse=reverse))


class BookRecorder:
    def __init__(self, metadata, connection=None, sample_seconds=1):
        self.metadata = metadata
        self.connection = connection or uuid.uuid4().hex
        self.sample_seconds = sample_seconds
        self.books = {}
        self.last_sample = {}
        self.trades = defaultdict(lambda: deque(maxlen=20000))
        self.prices = defaultdict(lambda: deque(maxlen=5000))
        self.seen = set()

    def consume(self, event, received):
        """Return raw tape and derived samples; reject bad data before changing state."""
        kind = event.get("event_type")
        if kind not in ("book", "price_change", "last_trade_price"):
            return [], []
        source = book_time(event)
        if source > received + timedelta(seconds=1):
            raise ValueError("future source timestamp")
        changes = event.get("price_changes", []) if kind == "price_change" else [event]
        by_asset = defaultdict(list)
        for change in changes:
            by_asset[str(change.get("asset_id", ""))].append(change)
        tape, samples = [], []
        for asset, updates in by_asset.items():
            meta = self.metadata.get(asset)
            if not meta:
                continue
            if event.get("market") != meta["market"]:
                raise ValueError("market/token mismatch")
            raw = {**event, "price_changes": updates} if kind == "price_change" else event
            identity = digest([asset, raw])
            if identity in self.seen:
                continue
            self.seen.add(identity)
            if len(self.seen) > 100000:
                self.seen = {identity}  # database natural keys still deduplicate
            tape.append(
                dict(
                    id=identity,
                    asset=asset,
                    market=meta["market"],
                    kind=kind,
                    source_at=source,
                    received_at=received,
                    connection=self.connection,
                    raw=raw,
                    valid=True,
                )
            )
            if kind == "last_trade_price":
                p, q, side = float(event["price"]), float(event["size"]), event.get("side")
                if not (math.isfinite(p) and math.isfinite(q) and 0 < p < 1 and q > 0):
                    raise ValueError("invalid market trade")
                if side not in ("BUY", "SELL"):
                    side = None
                self.trades[asset].append((source, p, q, side, received))
                continue
            previous = self.books.get(asset)
            if previous and source < previous["source"]:
                raise ValueError("out of order book event; resnapshot required")
            if kind == "book":
                bids, asks = levels(event["bids"], True), levels(event["asks"])
            elif not previous:
                continue  # tape retained, delta cannot initialize a book
            else:
                bids, asks = dict(previous["bids"]), dict(previous["asks"])
                for update in updates:
                    p, q = float(update["price"]), float(update["size"])
                    if not (math.isfinite(p) and math.isfinite(q) and 0 < p < 1 and q >= 0):
                        raise ValueError("invalid delta")
                    if update.get("side") not in ("BUY", "SELL"):
                        raise ValueError("invalid book side")
                    side = bids if update["side"] == "BUY" else asks
                    if q:
                        side[p] = q
                    else:
                        side.pop(p, None)
                bids, asks = dict(sorted(bids.items(), reverse=True)), dict(sorted(asks.items()))
            if not bids or not asks:
                self.books.pop(asset, None)
                continue
            bid, ask = max(bids), min(asks)
            if bid >= ask:
                raise ValueError("crossed or locked order book")
            if kind == "price_change":
                last = updates[-1]
                if (
                    last.get("best_bid") is not None
                    and abs(float(last["best_bid"]) - bid) > 1e-8
                    or last.get("best_ask") is not None
                    and abs(float(last["best_ask"]) - ask) > 1e-8
                ):
                    raise ValueError("delta continuity mismatch; resnapshot required")
            self.books[asset] = {"bids": bids, "asks": asks, "source": source}
            midpoint = (bid + ask) / 2
            recent_prices = self.prices[asset]
            recent_prices.append((received, midpoint))
            while recent_prices and (received - recent_prices[0][0]).total_seconds() > 60:
                recent_prices.popleft()
            prior = self.last_sample.get(asset)
            if prior and (received - prior).total_seconds() < self.sample_seconds:
                continue
            self.last_sample[asset] = received
            trades = [t for t in self.trades[asset] if 0 <= (received - t[0]).total_seconds() <= 60]
            last = max(trades, default=None, key=lambda t: t[0])
            bs, az = sum(bids.values()), sum(asks.values())
            increments = [
                b[1] - a[1] for a, b in zip(recent_prices, list(recent_prices)[1:], strict=False)
            ]
            features = dict(
                market_title=meta.get("title"),
                spread=ask - bid,
                bid_depth_1=bids[bid],
                ask_depth_1=asks[ask],
                bid_depth=bs,
                ask_depth=az,
                imbalance=(bs - az) / (bs + az),
                volume_60s=sum(t[1] * t[2] for t in trades),
                buy_volume_60s=sum(t[1] * t[2] for t in trades if t[3] == "BUY"),
                sell_volume_60s=sum(t[1] * t[2] for t in trades if t[3] == "SELL"),
                trade_count_60s=len(trades),
                last_trade_price=last[1] if last else None,
                last_trade_size=last[2] if last else None,
                last_trade_direction=last[3] if last else None,
                last_trade_at=last[0].isoformat() if last else None,
                momentum=midpoint - recent_prices[0][1],
                volatility=statistics.pstdev(increments) if len(increments) > 1 else None,
                rolling_window_seconds=(received - recent_prices[0][0]).total_seconds(),
                time_to_resolution=(meta["end"] - received).total_seconds()
                if meta.get("end")
                else None,
                liquidity=meta.get("liquidity"),
                market_volume=meta.get("volume"),
                market_age=(received - meta["start"]).total_seconds()
                if meta.get("start")
                else None,
                ingestion_latency_seconds=(received - source).total_seconds(),
                source="polymarket_market_websocket",
                version="microstructure-v1",
            )
            book = {
                "asset_id": asset,
                "market": meta["market"],
                "timestamp": str(int(source.timestamp() * 1000)),
                "recorded_depth_levels": 20,
                "min_order_size": meta.get("minimum_order_size"),
                "contract_observed_at": meta.get("contract_observed_at"),
                "depth_truncated": len(bids) > 20 or len(asks) > 20,
                "bids": [{"price": p, "size": q} for p, q in list(bids.items())[:20]],
                "asks": [{"price": p, "size": q} for p, q in list(asks.items())[:20]],
            }
            samples.append(
                dict(
                    id=digest([identity, self.connection, received]),
                    asset=asset,
                    market=meta["market"],
                    outcome=meta["outcome"],
                    category=meta["category"],
                    source_at=source,
                    received_at=received,
                    connection=self.connection,
                    bid=bid,
                    ask=ask,
                    midpoint=midpoint,
                    features=features,
                    book=book,
                )
            )
        return tape, samples


async def universe():
    from app.scoring.skill import utc

    async with SessionLocal() as session:
        owned = set(
            (
                await session.execute(
                    select(CopyPosition.condition_id).where(CopyPosition.shares > 0)
                )
            ).scalars()
        )
        recent = set(
            (
                await session.execute(
                    select(LeaderEvent.condition_id).where(
                        LeaderEvent.detected_at >= utcnow() - timedelta(hours=1)
                    )
                )
            ).scalars()
        )
        categories = {c.strip().lower() for c in settings.alpha_categories.split(",") if c.strip()}
        scope = (
            or_(func.lower(Market.category).in_(categories), Market.condition_id.in_(owned))
            if categories
            else True
        )
        markets = list(
            (
                await session.execute(
                    select(Market)
                    .where(Market.active.is_(True), Market.closed.is_(False), scope)
                    .order_by(Market.liquidity.desc())
                    .limit(1000)
                )
            ).scalars()
        )
        proofs = {d.market: d for d in (await session.execute(select(MarketDefinition))).scalars()}
    categories = {c.strip().lower() for c in settings.alpha_categories.split(",") if c.strip()}
    if categories:
        markets = [
            m
            for m in markets
            if (m.category or "").lower() in categories or m.condition_id in owned
        ]
    markets.sort(
        key=lambda m: (
            m.condition_id not in owned,
            m.condition_id not in recent,
            not (
                m.end_date
                and utcnow() - timedelta(hours=6) <= utc(m.end_date) <= utcnow() + timedelta(days=2)
            ),
            -m.liquidity,
        )
    )
    result = {}
    for m in markets[: settings.alpha_market_limit]:
        if len(m.clob_token_ids) != len(m.outcomes):
            continue
        definition = proofs.get(m.condition_id)
        contract = definition.proof.get("contract", {}) if definition else {}
        verified = (
            definition is not None
            and 0 <= (utcnow() - utc(definition.observed_at)).total_seconds() <= 300
            and contract.get("condition_id") == m.condition_id
        )
        for asset, outcome in zip(m.clob_token_ids, m.outcomes, strict=True):
            result[str(asset)] = dict(
                market=m.condition_id,
                outcome=outcome,
                title=m.question,
                category=m.category or "unknown",
                liquidity=m.liquidity,
                volume=m.volume,
                end=utc(m.end_date) if m.end_date else None,
                start=utc(m.start_date) if m.start_date else None,
                minimum_order_size=contract.get("minimum_order_size") if verified else None,
                contract_observed_at=utc(definition.observed_at).isoformat() if verified else None,
            )
    return result


async def definitions():
    """Official contract/token and fee proof; no semantic inference."""
    assets = await universe()
    semaphore = asyncio.Semaphore(4)

    async def fetch(cid):
        async with semaphore:
            try:
                client = get_client()
                contract, fee = await asyncio.gather(
                    client.get_resolution(cid), client.get_fee_info(cid)
                )
                if contract.get("condition_id") != cid:
                    raise ValueError("contract identity mismatch")
                async with SessionLocal() as session:
                    market = await session.get(Market, cid)
                    if market and (not market.category or market.category.lower() == "unknown"):
                        categories = {
                            "sports",
                            "politics",
                            "crypto",
                            "finance",
                            "economics",
                            "weather",
                            "culture",
                            "tech",
                        }
                        tags = [
                            str(t.get("label", "")) if isinstance(t, dict) else str(t)
                            for t in contract.get("tags", [])
                        ]
                        category = next((t for t in tags if t.lower() in categories), None)
                        if category:
                            market.category = category
                    await session.merge(
                        MarketDefinition(
                            market=cid,
                            observed_at=utcnow(),
                            proof={"contract": contract, "fee": fee, "source": "official_clob"},
                        )
                    )
                    await session.commit()
                return True
            except Exception as exc:
                await feed_update(
                    "alpha_definitions",
                    status="API ERROR",
                    source="official_clob",
                    error=str(exc)[:180],
                )
                return False

    result = await asyncio.gather(*(fetch(cid) for cid in {m["market"] for m in assets.values()}))
    if result and all(result):
        await feed_update(
            "alpha_definitions", status="CONNECTED", source="official_clob", markets=len(result)
        )
    return result


async def finish_writer(queue, task, timeout=10):
    """Drain acknowledged writes, propagating failures even during shutdown."""
    drain = asyncio.create_task(queue.join())
    try:
        done, _ = await asyncio.wait(
            {drain, task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
        )
        if task in done:
            task.result()
            raise RuntimeError("Tape writer stopped unexpectedly")
        if drain not in done:
            raise TimeoutError("Tape writer did not drain before shutdown")
        await drain
    finally:
        drain.cancel()
        task.cancel()
        await asyncio.gather(drain, task, return_exceptions=True)


async def run_recorder(stop):
    if settings.use_fixtures or not settings.alpha_enabled:
        return
    import websockets

    from app.alpha.continuity import ContinuousRecorder

    queue = asyncio.Queue(maxsize=4000)
    run_id = uuid.uuid4().hex
    transport_connections = 0
    disconnects = Counter()
    previous = Counter()
    rejected_reasons = Counter()
    recorder = None
    count = sample_count = 0
    last_message = last_sample_at = None

    def diagnostics():
        current = recorder.diagnostics() if recorder else {}
        for key in ("rejected_events", "outcome_recoveries", "outcome_resubscriptions"):
            current[key] = previous[key] + current.get(key, 0)
        current["rejection_reasons"] = dict(
            rejected_reasons + Counter(current.get("rejection_reasons", {}))
        )
        return dict(
            **current,
            run_id=run_id,
            transport_connections=transport_connections,
            disconnect_reasons=dict(disconnects),
            last_message_at=last_message,
            last_sample_at=last_sample_at,
        )

    async def writer():
        while True:
            batch = [await queue.get()]
            for _ in range(249):
                if queue.empty():
                    break
                batch.append(queue.get_nowait())
            async with SessionLocal() as session:
                insert = sqlite_insert if session.bind.dialect.name == "sqlite" else pg_insert
                for model in (TapeEvent, MarketSample):
                    rows = [row for cls, row in batch if cls is model]
                    if rows:
                        await session.execute(
                            insert(model).values(rows).on_conflict_do_nothing(index_elements=["id"])
                        )
                await session.commit()
            for _ in batch:
                queue.task_done()

    task = asyncio.create_task(writer())
    try:
        while not stop.is_set():
            if task.done():
                task.result()
                raise RuntimeError("Tape writer stopped unexpectedly")
            metadata = await universe()
            if not metadata:
                await asyncio.sleep(2)
                continue
            if recorder:
                d = recorder.diagnostics()
                for key in ("rejected_events", "outcome_recoveries", "outcome_resubscriptions"):
                    previous[key] += d[key]
                rejected_reasons.update(d["rejection_reasons"])
            recorder = ContinuousRecorder(metadata, uuid.uuid4().hex, settings.alpha_sample_seconds)
            last_ping = last_refresh = last_health = time.monotonic()
            latency = deque(maxlen=1000)
            try:
                async with websockets.connect(
                    settings.ws_url,
                    ssl=PriceStreamer()._ssl_context(),
                    max_size=32 * 1024 * 1024,
                    ping_interval=20,
                    ping_timeout=30,
                ) as ws:
                    transport_connections += 1
                    await ws.send(json.dumps({"assets_ids": list(metadata), "type": "market"}))
                    await feed_update(
                        "alpha_market",
                        status="CONNECTED",
                        source=settings.ws_url,
                        tokens=len(metadata),
                        connection=recorder.connection,
                        continuity=diagnostics(),
                    )
                    while not stop.is_set():
                        if task.done():
                            task.result()  # writer failures cannot silently lose data
                        now = time.monotonic()
                        if now - last_ping > 10:
                            await ws.send("PING")
                            last_ping = now
                        if now - last_refresh > 60:
                            next_meta = await universe()
                            added, removed = recorder.update_metadata(next_meta)
                            for operation, assets in (
                                ("unsubscribe", removed),
                                ("subscribe", added),
                            ):
                                if assets:
                                    await ws.send(
                                        json.dumps(
                                            {"assets_ids": sorted(assets), "operation": operation}
                                        )
                                    )
                            metadata = next_meta
                            last_refresh = now
                        await recorder.recover(ws, now)
                        if now - last_health > 10:
                            await feed_update(
                                "alpha_market",
                                status="CONNECTED",
                                source=settings.ws_url,
                                tokens=len(metadata),
                                connection=recorder.connection,
                                events=count,
                                samples=sample_count,
                                queue_depth=queue.qsize(),
                                continuity=diagnostics(),
                                sample_seconds=settings.alpha_sample_seconds,
                                source_latency_median=statistics.median(latency)
                                if latency
                                else None,
                                source_latency_p95=sorted(latency)[
                                    math.ceil(0.95 * len(latency)) - 1
                                ]
                                if latency
                                else None,
                            )
                            last_health = now
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 1)
                        except TimeoutError:
                            continue
                        received = utcnow()
                        last_message = received.isoformat()
                        if raw in ("PONG", "PING"):
                            continue
                        data = json.loads(raw)
                        for event in data if isinstance(data, list) else [data]:
                            tape, samples = recorder.consume(event, received)
                            for cls, rows in ((TapeEvent, tape), (MarketSample, samples)):
                                for row in rows:
                                    await asyncio.wait_for(queue.put((cls, row)), 10)
                            count += len(tape)
                            sample_count += len(samples)
                            if samples:
                                last_sample_at = received.isoformat()
                            latency.extend(
                                (r["received_at"] - r["source_at"]).total_seconds() for r in tape
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                disconnects[type(exc).__name__ + ": " + str(exc)[:120]] += 1
                await feed_update(
                    "alpha_market",
                    status="API ERROR",
                    source=settings.ws_url,
                    error=f"{type(exc).__name__}: {str(exc)[:180]}",
                    connection=recorder.connection,
                    continuity=diagnostics(),
                )
                if task.done():
                    task.result()  # persistence failures are fatal, not reconnectable
                    raise RuntimeError("Tape writer stopped unexpectedly") from exc
                await asyncio.sleep(2)
    finally:
        try:
            await finish_writer(queue, task)
        except Exception as exc:
            await feed_update(
                "alpha_market",
                status="API ERROR",
                source=settings.ws_url,
                error=f"{type(exc).__name__}: {str(exc)[:180]}",
                continuity=diagnostics(),
            )
            raise
        else:
            await feed_update(
                "alpha_market",
                status="STOPPED",
                source=settings.ws_url,
                continuity=diagnostics(),
                events=count,
                samples=sample_count,
            )
