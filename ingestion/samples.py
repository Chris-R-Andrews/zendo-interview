"""The unit every telemetry source produces: one power sample from one device."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class Sample:
    device_id: int
    timestamp: datetime          # naive UTC, like every DateTime column (see lib.clock)
    watts: float | None          # None when the source sent no value


@runtime_checkable
class SampleStream(Protocol):
    """A live source of samples: the telemetry publisher (``ingestion.stream_client``)
    or the local simulator (``simulator.stream``). ``open`` connects and yields
    samples until the connection ends, raising ``ConnectionError`` if it drops.
    It's a :class:`lib.retry.StreamSource`, so it reconnects with backoff."""

    def open(self) -> Iterator[Sample]:
        ...
