"""Keeps ``power_readings`` in step with the load model and the active spikes, and
produces the live 5-second samples (see ``simulator.stream``)."""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy.orm import Session, sessionmaker

from ingestion.samples import Sample
from ingestion.store import ReadingStore
from simulator.model import (
    EPOCH,
    SAMPLE_SECONDS,
    MeteredRack,
    Spike,
    from_minute,
    load_kw,
    minute_samples_kw,
    to_minute,
)


class Simulator:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        racks: list[MeteredRack],
        *,
        history: timedelta = timedelta(hours=24),
        seed: int = 0,
    ) -> None:
        self._readings = ReadingStore(session_factory)
        self._racks = racks
        self._history = history
        self._seed = seed
        # Replaced, never mutated, so the live stream can read it without the lock.
        self._spikes: dict[int, Spike] = {}
        self._next_id = 1
        # Serializes writes: the minute ticker and the control API share one database.
        self._lock = threading.Lock()

    @property
    def spikes(self) -> list[Spike]:
        return list(self._spikes.values())

    def racks_among(self, device_ids: set[int]) -> list[MeteredRack]:
        return [rack for rack in self._racks if rack.device_id in device_ids]

    def backfill(self, now: datetime) -> int:
        """Replace every reading with the history window ending at ``now``."""
        with self._lock:
            self._readings.clear()
            return self._write(self._racks, self._history_start(now), now)

    def tick(self, now: datetime) -> int:
        """Write the current minute."""
        with self._lock:
            return self._write(self._racks, now, now)

    def samples_at(self, at: datetime) -> list[Sample]:
        """Every metered rack's 5-second sample at ``at``. A minute's samples
        average to the reading written for that minute."""
        seconds = int((at - EPOCH).total_seconds())
        kw = minute_samples_kw(self._racks, seconds // 60, self.spikes, self._seed)
        slot = seconds % 60 // SAMPLE_SECONDS
        return [Sample(rack.device_id, at, float(kw[i, slot]) * 1000.0) for i, rack in enumerate(self._racks)]

    def add_spike(self, spike: Spike, now: datetime) -> Spike:
        """Register a spike (its ``id`` is assigned here) and rewrite any history it covers."""
        with self._lock:
            spike = replace(spike, id=self._next_id)
            self._next_id += 1
            self._spikes = {**self._spikes, spike.id: spike}
            self._rewrite(spike, now)
        return spike

    def remove_spike(self, spike_id: int, now: datetime) -> Spike | None:
        with self._lock:
            spike = self._spikes.get(spike_id)
            if spike is not None:
                self._spikes = {k: v for k, v in self._spikes.items() if k != spike_id}
                self._rewrite(spike, now)
        return spike

    def _rewrite(self, spike: Spike, now: datetime) -> None:
        start = max(spike.start, self._history_start(now))
        end = min(spike.end, now) if spike.end is not None else now
        if start > end:
            return  # entirely in the future: the ticker will pick it up
        racks = [rack for rack in self._racks if rack.device_id in spike.device_ids]
        self._write(racks, start, end)

    def _write(self, racks: list[MeteredRack], start: datetime, end: datetime) -> int:
        """Upsert every minute in [start, end] for ``racks``."""
        minutes = np.arange(to_minute(start), to_minute(end) + 1)
        if not racks or minutes.size == 0:
            return 0
        kw = load_kw(racks, minutes, self.spikes, self._seed)
        timestamps = [from_minute(m) for m in minutes]
        return self._readings.write(
            Sample(rack.device_id, ts, float(kw[i, t]) * 1000.0)
            for i, rack in enumerate(racks)
            for t, ts in enumerate(timestamps)
        )

    def _history_start(self, now: datetime) -> datetime:
        return now - self._history
