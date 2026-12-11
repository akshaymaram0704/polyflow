"""Backend provider contracts; unsupported feeds/models return unavailable, never guesses."""

from typing import Protocol


class MarketDataProvider(Protocol):
    async def get_book(self, token_id: str) -> dict: ...
    async def get_fee_info(self, condition_id: str) -> dict: ...


class ExternalSignalProvider(Protocol):
    async def observe(self, market: dict, at) -> dict:
        """Return source/known timestamps, provenance and optional fair probability."""
        ...


class ExecutionProvider(Protocol):
    async def execute(self, decision_id: str, follower_id: str) -> dict: ...
    async def reconcile(self, order_id: str) -> dict: ...


class UnavailableExternalProvider:
    def __init__(self, category):
        self.category = category

    async def observe(self, market, at):
        return {
            "status": "NOT CONNECTED",
            "category": self.category,
            "fair_probability": None,
            "known_at": None,
            "source": None,
        }


EXTERNAL_PROVIDERS = {
    c: UnavailableExternalProvider(c) for c in ("sports", "crypto", "politics", "economics")
}


class LiveExecutionProvider:
    async def execute(self, decision_id, follower_id):
        return {
            "state": "REJECTED",
            "reason": "Live alpha execution unavailable; never automatically enabled",
        }

    async def reconcile(self, order_id):
        return {
            "state": "UNKNOWN",
            "retry_allowed": False,
            "reason": "Live reconciliation unavailable",
        }
