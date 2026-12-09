"""One subscription to a sample stream, shared by any number of consumers.

The publisher accepts a single connection per token, so everything that wants
the feed reads it through a :class:`FanOut`: it opens the stream once
(reconnecting with backoff via :mod:`lib.retry`) and copies every sample into
each consumer's :class:`Subscription`::

    fanout = FanOut(stream)
    fanout.start(RawIngester(store).consume, name="raw")
    fanout.run()   # blocks until the stream ends

A consumer is any ``Callable[[Subscription], None]``; it runs on its own thread.
"""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Iterator

from ingestion.samples import Sample, SampleStream
from lib.retry import stream_with_retry

Consumer = Callable[["Subscription"], None]

_END = object()  # marks the end of the stream in a subscription's buffer


class Subscription:
    """One consumer's copy of the stream. Read it by iterating, or a batch at a
    time with :meth:`batch`. Once its buffer is full the fan-out waits for it,
    holding up every other consumer rather than dropping samples, so a consumer
    that stops reading must :meth:`close` it."""

    def __init__(self, buffer: int) -> None:
        self._queue: queue.Queue[object] = queue.Queue(maxsize=buffer)
        self._closed = threading.Event()
        self._ended = False

    def __iter__(self) -> Iterator[Sample]:
        while batch := self.batch():
            yield from batch

    def batch(self, max_items: int = 1_000) -> list[Sample]:
        """Wait for the next sample, then take up to ``max_items`` that are ready.
        Empty once the stream has ended."""
        if self._ended:
            return []
        items: list[Sample] = []
        item = self._queue.get()
        while item is not _END:
            items.append(item)  # type: ignore[arg-type]
            if len(items) >= max_items:
                return items
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return items
        self._ended = True
        return items

    def close(self) -> None:
        """Stop receiving samples."""
        self._closed.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    def _offer(self, item: object) -> None:
        """Queue ``item``, waiting for room, unless the consumer has closed."""
        while not self.closed:
            try:
                self._queue.put(item, timeout=0.5)
                return
            except queue.Full:
                continue


class FanOut:
    def __init__(
        self,
        stream: SampleStream,
        *,
        buffer: int = 50_000,
        base_delay: float = 2.0,
        max_delay: float = 60.0,
    ) -> None:
        self._stream = stream
        self._buffer = buffer
        self._retry = {"base_delay": base_delay, "max_delay": max_delay}
        self._subscriptions: list[Subscription] = []

    def subscribe(self) -> Subscription:
        """A new subscription, receiving every sample from now on."""
        subscription = Subscription(self._buffer)
        self._subscriptions.append(subscription)
        return subscription

    def start(self, consume: Consumer, *, name: str) -> threading.Thread:
        """Run ``consume`` on its own subscription, in a daemon thread. Its
        subscription is closed when it returns or raises, so it can't stall the rest."""
        subscription = self.subscribe()

        def run() -> None:
            try:
                consume(subscription)
            finally:
                subscription.close()

        thread = threading.Thread(target=run, name=name, daemon=True)
        thread.start()
        return thread

    def run(self) -> None:
        """Pump the stream into every open subscription until it ends (or fails
        for good), then tell them it's over."""
        try:
            stream_with_retry(self._stream, self._publish, **self._retry)
        finally:
            self._publish(_END)

    def _publish(self, item: object) -> None:
        for subscription in self._subscriptions:
            subscription._offer(item)
