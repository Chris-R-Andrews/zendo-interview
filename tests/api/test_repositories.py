from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from api.repositories.power_repository import PowerRepository
from api.repositories.rack_repository import RackContext, RackRepository
from db.models import (
    Client,
    Datacenter,
    Owner,
    PowerConnection,
    PowerDevice,
    PowerReading,
    Rack,
    Space,
    Suite,
)

BASE = datetime(2026, 1, 1, 12, 0)
PDU, RACK_1, RACK_2, EMPTY = 10, 1, 2, 3


@pytest.fixture
def session(session_factory):
    """PDU-A feeds three spaces in row AA: a Helix rack, an unrented rack, and an
    empty space. Each rack PDU has readings at minutes 0-4 from BASE."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        suite = Suite(name="Hall A", datacenter=dc)

        def device(device_id, device_type, name, capacity):
            return PowerDevice(
                id=device_id, datacenter=dc, suite=suite, device_type=device_type,
                name=name, capacity_limit_kw=capacity,
            )

        pdu = device(PDU, "pdu", "A-PDU-01", 300.0)
        helix = Client(name="Helix AI")
        for device_id, position, client in ((RACK_1, 1, helix), (RACK_2, 2, None), (EMPTY, 3, None)):
            rack_pdu = device(device_id, "rack_pdu", f"PDU-{device_id}", 17.7)
            session.add(PowerConnection(source=pdu, target=rack_pdu))
            space = Space(suite=suite, row="AA", position=position, power_device=rack_pdu)
            session.add(space)
            if device_id != EMPTY:
                session.add(Rack(suite=suite, space=space, client=client, name=f"RACK-{device_id:04d}"))
            for minute in range(5):
                session.add(PowerReading(
                    device=rack_pdu, timestamp=BASE + timedelta(minutes=minute),
                    watts=1000.0 * device_id + minute,
                ))
        session.commit()
        yield session


def rows(columns):
    """ReadingColumns back as sorted (device_id, timestamp, watts) tuples."""
    return sorted(
        (int(d), t.astype("datetime64[us]").item(), float(w))
        for d, t, w in zip(columns.device_ids, columns.timestamps, columns.watts, strict=True)
    )


def test_readings_by_device_keeps_devices_apart_within_the_window(session):
    columns = PowerRepository(session).readings_by_device(
        {RACK_1, RACK_2}, BASE + timedelta(minutes=1), BASE + timedelta(minutes=3)
    )
    assert rows(columns) == [
        (RACK_1, BASE + timedelta(minutes=1), 1001.0),
        (RACK_1, BASE + timedelta(minutes=2), 1002.0),
        (RACK_1, BASE + timedelta(minutes=3), 1003.0),
        (RACK_2, BASE + timedelta(minutes=1), 2001.0),
        (RACK_2, BASE + timedelta(minutes=2), 2002.0),
        (RACK_2, BASE + timedelta(minutes=3), 2003.0),
    ]


def test_readings_by_device_switches_index_for_many_devices(session, monkeypatch):
    monkeypatch.setattr(PowerRepository, "PER_DEVICE_LOOKUP_MAX", 1)
    columns = PowerRepository(session).readings_by_device({RACK_1, RACK_2}, BASE, BASE)
    assert rows(columns) == [(RACK_1, BASE, 1000.0), (RACK_2, BASE, 2000.0)]


def test_readings_by_device_with_no_devices_is_empty(session):
    assert len(PowerRepository(session).readings_by_device(set(), BASE, BASE)) == 0


def test_contexts_give_each_racks_tenant_location_and_feeding_pdu(session):
    contexts = RackRepository(session).contexts({RACK_1, RACK_2, EMPTY})
    assert set(contexts) == {RACK_1, RACK_2}  # the empty space has no rack
    rack_1 = contexts[RACK_1]
    assert rack_1 == RackContext(
        rack_pdu_id=RACK_1, rack_id=rack_1.rack_id, rack_name="RACK-0001",
        client_id=rack_1.client_id, client_name="Helix AI", suite_name="Hall A",
        row="AA", position=1, capacity_kw=17.7, pdu_id=PDU, pdu_name="A-PDU-01",
    )
    assert contexts[RACK_2].client_name is None


def test_contexts_with_no_ids_is_empty(session):
    assert RackRepository(session).contexts(set()) == {}
