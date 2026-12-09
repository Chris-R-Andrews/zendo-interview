from __future__ import annotations

from datetime import timedelta

from db.models import Datacenter, Owner, PowerDevice, PowerReading, PowerSample
from ingestion.raw_ingester import RawIngester
from ingestion.samples import Sample
from ingestion.store import ReadingStore
from ingestion.stream_client import parse_event
from lib.clock import utcnow


def seed_devices(session_factory, *device_ids):
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        session.add_all(
            PowerDevice(id=i, datacenter=dc, device_type="rack_pdu", name=f"PDU-{i}", capacity_limit_kw=10.0)
            for i in device_ids
        )
        session.commit()


def rows(session_factory, model):
    with session_factory() as session:
        return sorted((r.device_id, r.timestamp, r.watts) for r in session.query(model))


def test_the_store_replaces_a_samples_earlier_value_and_prunes(session_factory):
    seed_devices(session_factory, 1)
    store = ReadingStore(session_factory, batch_size=2)
    now = utcnow()
    old, new = now - timedelta(hours=2), now

    assert store.write([Sample(1, old, 1.0), Sample(1, new, 2.0), Sample(1, new, 3.0)]) == 3
    assert rows(session_factory, PowerReading) == [(1, old, 1.0), (1, new, 3.0)]
    assert store.prune(now - timedelta(hours=1)) == 1
    assert rows(session_factory, PowerReading) == [(1, new, 3.0)]


class FakeSubscription:
    def __init__(self, *batches):
        self._batches = list(batches)

    def batch(self, max_items=1_000):
        return self._batches.pop(0) if self._batches else []


def test_the_raw_ingester_stores_samples_as_sent_and_keeps_only_the_last_hour(session_factory):
    seed_devices(session_factory, 1, 2)
    now = utcnow()
    stale = Sample(1, now - timedelta(hours=2), 5_000.0)
    fresh = [Sample(1, now, 6_000.0), Sample(2, now, None)]  # a missing value is kept, as sent

    RawIngester(ReadingStore(session_factory, PowerSample)).consume(FakeSubscription([stale], fresh))

    assert rows(session_factory, PowerSample) == [(1, now, 6_000.0), (2, now, None)]


def test_an_event_parses_to_a_naive_utc_sample():
    event = {
        "device": {"id": 7},
        "observed_at": "2026-01-01T13:00:05+01:00",
        "metrics": {"active_power_kw": 4.2},
    }
    sample = parse_event(event)

    assert (sample.device_id, sample.watts) == (7, 4200.0)
    assert sample.timestamp.isoformat() == "2026-01-01T12:00:05"
    assert parse_event({"type": "heartbeat"}) is None
