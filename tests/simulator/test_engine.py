from __future__ import annotations

import itertools
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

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
from simulator.api import create_app
from simulator.engine import Simulator
from simulator.model import EPOCH
from simulator.stream import SimulatorStream
from simulator.targets import metered_racks, resolve

NOW = datetime(2026, 1, 1, 12, 0)


@pytest.fixture
def seeded(session_factory):
    """UPS-A feeds PDU-AA, which feeds three spaces: racks of 10 kW (Helix AI) and
    20 kW (Nimbus), and one empty space."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        suite = Suite(name="Hall A", datacenter=dc)
        pdu = PowerDevice(
            id=100, datacenter=dc, suite=suite, device_type="pdu", name="PDU-AA",
            capacity_limit_kw=50.0,
        )
        ups = PowerDevice(
            id=200, datacenter=dc, suite=suite, device_type="ups", name="UPS-A",
            capacity_limit_kw=100.0,
        )
        session.add(PowerConnection(source=ups, target=pdu))
        for position, client in [(1, "Helix AI"), (2, "Nimbus"), (3, None)]:
            rack_pdu = PowerDevice(
                id=position, datacenter=dc, suite=suite, device_type="rack_pdu",
                name=f"PDU-{position}", capacity_limit_kw=10.0 * position,
            )
            session.add(PowerConnection(source=pdu, target=rack_pdu))
            space = Space(suite=suite, row="AA", position=position, power_device=rack_pdu)
            if client:
                Rack(name=f"RACK-{position:04d}", suite=suite, space=space, client=Client(name=client))
        session.add(suite)
        session.commit()
    return session_factory


@pytest.fixture
def simulator(seeded):
    with seeded() as session:
        racks = metered_racks(session)
    simulator = Simulator(seeded, racks, history=timedelta(hours=1))
    simulator.backfill(NOW)
    return simulator


@pytest.fixture
def control(simulator, seeded):
    return TestClient(create_app(simulator, seeded, clock=lambda: NOW))


def watts(session_factory, device_id, minutes_ago):
    with session_factory() as session:
        return session.scalar(
            select(PowerReading.watts).where(
                PowerReading.device_id == device_id,
                PowerReading.timestamp == NOW - timedelta(minutes=minutes_ago),
            )
        )


def test_only_occupied_spaces_are_metered(seeded):
    with seeded() as session:
        assert [rack.device_id for rack in metered_racks(session)] == [1, 2]


@pytest.mark.parametrize(
    ("target_type", "target", "expected"),
    [("rack", "RACK-0002", {2}), ("pdu", "PDU-AA", {1, 2}), ("ups", "UPS-A", {1, 2}),
     ("client", "Helix AI", {1}), ("pdu", "PDU-ZZ", set()), ("ups", "PDU-AA", set())],
)
def test_targets_resolve_to_occupied_rack_pdus(seeded, target_type, target, expected):
    with seeded() as session:
        assert resolve(session, target_type, target) == expected


def test_backfill_writes_every_minute_of_the_window(simulator, seeded):
    with seeded() as session:
        assert session.scalar(select(func.count()).select_from(PowerReading)) == 2 * 61


def test_a_spike_in_the_past_rewrites_history_and_removing_it_restores_it(control, seeded):
    before = watts(seeded, 1, minutes_ago=10), watts(seeded, 2, minutes_ago=10)

    created = control.post(
        "/spikes",
        json={"target_type": "pdu", "target": "PDU-AA", "kw": 15, "start_offset_minutes": -30},
    )
    assert created.status_code == 201
    assert (created.json()["rack_count"], created.json()["kw"]) == (2, 15.0)
    # Shared by capacity: the 20 kW rack takes twice what the 10 kW rack does.
    assert watts(seeded, 1, minutes_ago=10) == pytest.approx(before[0] + 5_000, rel=0.03)
    assert watts(seeded, 2, minutes_ago=10) == pytest.approx(before[1] + 10_000, rel=0.03)
    assert watts(seeded, 1, minutes_ago=40) != pytest.approx(before[0] + 5_000, rel=0.03)

    assert control.delete(f"/spikes/{created.json()['id']}").status_code == 200
    assert (watts(seeded, 1, minutes_ago=10), watts(seeded, 2, minutes_ago=10)) == before
    assert control.get("/spikes").json() == []


def test_a_future_spike_is_applied_by_the_ticker(simulator, control, seeded):
    control.post("/spikes", json={"target_type": "rack", "target": "RACK-0001", "kw": 4,
                                  "start_offset_minutes": 5})
    later = NOW + timedelta(minutes=10)
    simulator.tick(later)
    with seeded() as session:
        reading = session.scalar(
            select(PowerReading.watts).where(PowerReading.device_id == 1, PowerReading.timestamp == later)
        )
    assert reading > 7_000  # a 3.5–5.5 kW baseline plus 4 kW


def test_a_spike_lands_on_as_few_racks_as_can_take_it(control):
    # 3 kW fits within 30% of either rack alone (3 kW of the 10 kW one, 6 of the 20).
    small = control.post("/spikes", json={"target_type": "pdu", "target": "PDU-AA", "kw": 3}).json()
    assert small["rack_count"] == 1
    # 12 kW needs both; asking for racks picks that many regardless.
    assert control.post("/spikes", json={"target_type": "pdu", "target": "PDU-AA", "kw": 12}).json()["rack_count"] == 2
    one = control.post("/spikes", json={"target_type": "ups", "target": "UPS-A", "kw": 12, "racks": 1}).json()
    assert one["rack_count"] == 1


def test_a_spike_can_be_kept_to_one_clients_racks_without_the_docs_saying_so(control):
    spike = control.post(
        "/spikes", json={"target_type": "pdu", "target": "PDU-AA", "kw": 12, "client": "Nimbus"}
    ).json()
    assert spike["device_ids"] == [2]
    request_schema = control.get("/openapi.json").json()["components"]["schemas"]["SpikeRequest"]
    assert "client" not in request_schema["properties"]


def test_unknown_target_is_404(control):
    response = control.post("/spikes", json={"target_type": "client", "target": "Nobody", "kw": 1})
    assert response.status_code == 404


def test_the_live_stream_reports_every_rack_on_each_5_second_boundary(simulator):
    now = [(NOW - EPOCH).total_seconds() + 2.0]  # 12:00:02
    stream = SimulatorStream(
        simulator, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)
    )
    first_four = list(itertools.islice(stream.open(), 4))

    assert [(s.device_id, s.timestamp.time().isoformat()) for s in first_four] == [
        (1, "12:00:05"), (2, "12:00:05"), (1, "12:00:10"), (2, "12:00:10"),
    ]


def test_a_minutes_live_samples_average_to_its_reading(simulator, seeded):
    samples = [simulator.samples_at(NOW + timedelta(seconds=s))[0] for s in range(0, 60, 5)]

    assert sum(s.watts for s in samples) / 12 == pytest.approx(watts(seeded, 1, 0))
