"""Raw ingester: store every sample as it arrives, for live values.

A fan-out consumer (see ``ingestion.fanout``). It writes samples into
``power_samples`` exactly as the feed sent them and keeps only the last
``retention`` of them.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ingestion.fanout import Subscription
from ingestion.store import ReadingStore
from lib.clock import utcnow

RETENTION = timedelta(hours=1)
PRUNE_EVERY = timedelta(minutes=1)


class RawIngester:
    def __init__(self, store: ReadingStore, *, retention: timedelta = RETENTION) -> None:
        self._store = store
        self._retention = retention
        self._pruned_at = datetime.min

    def consume(self, samples: Subscription) -> None:
        while batch := samples.batch(5_000):
            self._store.write(batch)
            if (now := utcnow()) - self._pruned_at >= PRUNE_EVERY:
                self._store.prune(now - self._retention)
                self._pruned_at = now
