"""Per-minute power ingester."""
from __future__ import annotations

from ingestion.fanout import Subscription
from ingestion.store import ReadingStore


class PowerIngester:
    def __init__(self, store: ReadingStore) -> None:
        self._store = store

    def consume(self, samples: Subscription) -> None:
        raise NotImplementedError
