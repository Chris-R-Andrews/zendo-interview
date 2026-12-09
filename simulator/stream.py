"""The simulator's live telemetry, as a :class:`~ingestion.samples.SampleStream`.

It stands in for the publisher, with a clean feed: every metered rack reports
on every 5-second boundary. Each minute's samples average to the reading the
simulator writes for that minute, so live values and history agree.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import timedelta

from ingestion.samples import Sample
from simulator.engine import Simulator
from simulator.model import EPOCH, SAMPLE_SECONDS


class SimulatorStream:
    def __init__(
        self,
        simulator: Simulator,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._simulator = simulator
        self._clock = clock
        self._sleep = sleep

    def open(self) -> Iterator[Sample]:
        """Every rack's sample at each 5-second boundary, as it passes. Never ends."""
        while True:
            now = self._clock()
            boundary = (now // SAMPLE_SECONDS + 1) * SAMPLE_SECONDS
            self._sleep(boundary - now)
            yield from self._simulator.samples_at(EPOCH + timedelta(seconds=boundary))
