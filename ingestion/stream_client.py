from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from ingestion.samples import Sample

Event = dict


class StreamAuthError(Exception):
    """Non-retryable: the server rejected the token / data center (close 1008)."""


@runtime_checkable
class DatacenterStream(Protocol):
    """Opens a stream for one datacenter and yields telemetry events until the
    connection ends or drops (raising a retryable error)."""

    def subscribe(self, token: str, data_center_id: int) -> Iterator[Event]:
        ...


class RealDatacenterStream:
    def __init__(self, base_url: str, *, open_timeout: float = 10.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._open_timeout = open_timeout

    def subscribe(self, token: str, data_center_id: int) -> Iterator[Event]:

        url = f"{self._base_url}/ws/data-centers/{data_center_id}"
        try:
            with connect(url, open_timeout=self._open_timeout) as ws:
                ws.send(json.dumps({"type": "authenticate", "token": token}))
                ack = json.loads(ws.recv())
                if ack.get("type") != "authenticated":
                    raise StreamAuthError(f"authentication failed: {ack!r}")
                for raw in ws:
                    event = json.loads(raw)
                    if "metrics" in event:
                        yield event
        except ConnectionClosed as exc:
            # 1008 = policy violation (bad token / already connected): don't retry.
            if getattr(exc, "code", None) == 1008:
                raise StreamAuthError(str(exc)) from exc
            raise ConnectionError(f"stream closed: {exc}") from exc
        except (OSError, TimeoutError) as exc:
            raise ConnectionError(f"connection failed: {exc}") from exc


def parse_event(event: Event) -> Sample | None:
    """The power sample in a telemetry event, or None if it isn't one."""
    if "metrics" not in event or "device" not in event:
        return None
    device_id = event["device"]["id"]
    observed_at = datetime.fromisoformat(event["observed_at"].replace("Z", "+00:00"))
    if observed_at.tzinfo is not None:
        observed_at = observed_at.astimezone(timezone.utc).replace(tzinfo=None)
    kw = event["metrics"].get("active_power_kw")
    watts = None if kw is None else kw * 1000.0
    return Sample(device_id, observed_at, watts)


class BmsSampleStream:
    """One datacenter's telemetry from the publisher, as a :class:`SampleStream`."""

    def __init__(self, stream: DatacenterStream, token: str, data_center_id: int) -> None:
        self._stream = stream
        self._token = token
        self._data_center_id = data_center_id

    def open(self) -> Iterator[Sample]:
        for event in self._stream.subscribe(self._token, self._data_center_id):
            if (sample := parse_event(event)) is not None:
                yield sample