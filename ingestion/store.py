"""Batched writes of samples into a readings table."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from itertools import islice

from sqlalchemy import delete
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from db.models import PowerReading, PowerSample
from db.rollups import drop_feeder_rollup_before, refresh_feeder_rollup
from ingestion.samples import Sample


class ReadingStore:
    """Writes samples into ``power_readings`` (per-minute averages, the default) or
    ``power_samples`` (raw telemetry). A sample for a (device, timestamp) that is
    already stored replaces it, so rewriting a stretch of history is just writing
    it again.

    Writing ``power_readings`` also keeps the feeder roll-up in step (see
    ``db/rollups.py``), in the same transaction as each batch."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        model: type[PowerReading | PowerSample] = PowerReading,
        *,
        batch_size: int = 20_000,
    ) -> None:
        self._session_factory = session_factory
        self._model = model
        self._batch_size = batch_size
        insert_ = insert(model)
        self._upsert = insert_.on_conflict_do_update(
            index_elements=["device_id", "timestamp"], set_={"watts": insert_.excluded.watts}
        )

    def write(self, samples: Iterable[Sample]) -> int:
        """Upsert ``samples``, committing every ``batch_size``. Returns how many."""
        written = 0
        rest = iter(samples)
        with self._session_factory() as session:
            while batch := list(islice(rest, self._batch_size)):
                session.execute(
                    self._upsert,
                    [{"device_id": s.device_id, "timestamp": s.timestamp, "watts": s.watts} for s in batch],
                )
                if self._model is PowerReading:
                    refresh_feeder_rollup(
                        session,
                        {s.device_id for s in batch},
                        min(s.timestamp for s in batch),
                        max(s.timestamp for s in batch),
                    )
                session.commit()
                written += len(batch)
        return written

    def prune(self, before: datetime) -> int:
        """Delete everything stamped before ``before``. Returns how many rows."""
        with self._session_factory() as session:
            deleted = session.execute(delete(self._model).where(self._model.timestamp < before)).rowcount
            if self._model is PowerReading:
                drop_feeder_rollup_before(session, before)
            session.commit()
        return deleted

    def clear(self) -> None:
        with self._session_factory() as session:
            session.execute(delete(self._model))
            if self._model is PowerReading:
                drop_feeder_rollup_before(session)
            session.commit()
