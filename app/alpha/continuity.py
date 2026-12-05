"""Recover one outcome's book without discarding healthy market streams."""

import time
from collections import Counter, deque

from app.copying.simulator import book_time


class ContinuousRecorder:
    def __init__(self, metadata, connection, sample_seconds=1):
        self.connection = connection
        self.sample_seconds = sample_seconds
        self.metadata = {}
        self.recorders = {}
        self.epochs = Counter()
        self.errors = Counter()
        self.recent_errors = deque(maxlen=10)
        self.pending = {}
        self.attempts = Counter()
        self.invalidated = set()
        self.recoveries = self.resubscriptions = self.rejected = 0
        self.update_metadata(metadata)

    def update_metadata(self, metadata):
        from app.alpha.feed import BookRecorder

        added = set(metadata) - set(self.metadata)
        removed = set(self.metadata) - set(metadata)
        for asset in removed:
            self.recorders.pop(asset, None)
            self.pending.pop(asset, None)
            self.invalidated.discard(asset)
            self.attempts.pop(asset, None)
        for asset in added:
            self.recorders[asset] = BookRecorder(
                {asset: metadata[asset]}, self.connection, self.sample_seconds
            )
            self.pending[asset] = time.monotonic() + 15
        for asset in set(metadata) - added:
            self.recorders[asset].metadata = {asset: metadata[asset]}
        self.metadata = metadata
        return added, removed

    def consume(self, event, received):
        from app.alpha.feed import BookRecorder, digest

        if not isinstance(event, dict):
            raise ValueError("invalid stream envelope")
        kind = event.get("event_type")
        if kind not in ("book", "price_change", "last_trade_price"):
            return [], []
        changes = event.get("price_changes", []) if kind == "price_change" else [event]
        grouped = {}
        for change in changes:
            asset = str(change.get("asset_id", ""))
            if asset in self.metadata:
                grouped.setdefault(asset, []).append(change)
        tape, samples = [], []
        for asset, updates in grouped.items():
            raw = {**event, "price_changes": updates} if kind == "price_change" else event
            recorder = self.recorders[asset]
            try:
                events, derived = recorder.consume(raw, received)
                if (
                    kind != "last_trade_price"
                    and asset not in recorder.books
                    and (kind == "book" or asset not in self.pending)
                ):
                    raise ValueError("unusable empty book")
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                reason = str(exc)[:180]
                self.rejected += 1
                self.errors[reason] += 1
                self.recent_errors.append(
                    {"asset": asset, "at": received.isoformat(), "reason": reason}
                )
                try:
                    source = book_time(raw)
                except (ValueError, KeyError, TypeError, OverflowError):
                    source = None  # never invent source time for malformed evidence
                if source is not None:
                    tape.append(
                        dict(
                            id=digest([asset, raw]),
                            asset=asset,
                            market=self.metadata[asset]["market"],
                            kind=kind,
                            source_at=source,
                            received_at=received,
                            connection=recorder.connection,
                            valid=False,
                            raw={**raw, "_recording_rejection": reason},
                        )
                    )
                # Every local reset starts a new label/feature continuity segment.
                self.epochs[asset] += 1
                self.recorders[asset] = BookRecorder(
                    {asset: self.metadata[asset]},
                    digest([self.connection, asset, self.epochs[asset]]),
                    self.sample_seconds,
                )
                self.invalidated.add(asset)
                self.pending.setdefault(asset, time.monotonic())
                continue
            tape.extend(events)
            samples.extend(derived)
            if asset in recorder.books:
                self.pending.pop(asset, None)
                self.attempts.pop(asset, None)
                if asset in self.invalidated:
                    self.recoveries += 1
                    self.invalidated.remove(asset)
            if len(recorder.seen) > 3000:
                recorder.seen.clear()  # durable tape IDs still deduplicate
        return tape, samples

    async def recover(self, ws, now):
        import json

        due = sorted(asset for asset, at in self.pending.items() if at <= now)
        if not due:
            return
        # Official subscribe always supplies a snapshot for newly added outcomes.
        await ws.send(json.dumps({"assets_ids": due, "operation": "unsubscribe"}))
        await ws.send(json.dumps({"assets_ids": due, "operation": "subscribe"}))
        self.resubscriptions += len(due)
        for asset in due:
            self.attempts[asset] += 1
            self.pending[asset] = now + min(60, 5 * 2 ** min(self.attempts[asset], 4))

    def diagnostics(self):
        return {
            "rejected_events": self.rejected,
            "rejection_reasons": dict(self.errors),
            "recent_rejections": list(self.recent_errors),
            "outcomes_waiting_for_snapshot": len(self.pending),
            "outcome_recoveries": self.recoveries,
            "outcome_resubscriptions": self.resubscriptions,
        }
