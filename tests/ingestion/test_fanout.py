from __future__ import annotations

import threading
from datetime import datetime

import pytest

from ingestion.fanout import FanOut
from ingestion.samples import Sample

T0 = datetime(2026, 1, 1)
SAMPLES = [Sample(device_id, T0, 1_000.0 * device_id) for device_id in range(1, 6)]


class ListStream:
    """Yields ``SAMPLES``, dropping the connection first ``drops`` times."""

    def __init__(self, drops: int = 0) -> None:
        self.drops = drops

    def open(self):
        if self.drops:
            self.drops -= 1
            yield SAMPLES[0]
            raise ConnectionError("dropped")
        yield from SAMPLES


def test_every_subscription_gets_every_sample_then_the_end():
    fanout = FanOut(ListStream())
    first, second = fanout.subscribe(), fanout.subscribe()
    fanout.run()

    assert list(first) == SAMPLES
    assert second.batch(2) == SAMPLES[:2]
    assert second.batch() == SAMPLES[2:]
    assert second.batch() == []


def test_the_stream_reconnects_after_a_drop():
    fanout = FanOut(ListStream(drops=1), base_delay=0.0)
    subscription = fanout.subscribe()
    fanout.run()

    # The sample sent before the drop arrives, then the whole stream again.
    assert list(subscription) == SAMPLES[:1] + SAMPLES


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_consumer_that_fails_doesnt_hold_up_the_rest():
    fanout = FanOut(ListStream(), buffer=1)
    received: list[Sample] = []
    done = threading.Event()

    def broken(subscription):
        raise RuntimeError("consumer bug")

    def collect(subscription):
        received.extend(subscription)
        done.set()

    failed = fanout.start(broken, name="broken")
    fanout.start(collect, name="collect")
    fanout.run()
    failed.join()

    assert done.wait(timeout=5)
    assert received == SAMPLES
