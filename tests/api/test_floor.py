from __future__ import annotations

from datetime import timedelta

import pytest

from db.models import (
    Client,
    ClientContract,
    Datacenter,
    Owner,
    PowerConnection,
    PowerDevice,
    PowerReading,
    Rack,
    Space,
    Suite,
)
from lib.clock import utcnow

PERIMETER = [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0]]
BUILDING = [[0.0, 0.0], [20.0, 0.0], [20.0, 10.0], [0.0, 10.0]]


@pytest.fixture
def suite_id(session_factory):
    """One suite, placed at (5, 2) in the building, whose PDU-1 cabinet feeds row AA:
    AA01 holds a metered rack, AA02 is empty. The UPS feeding PDU-1 stands on the
    floor too; the MSB has no floor position."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"), perimeter=BUILDING)
        suite = Suite(
            name="Hall A", datacenter=dc, perimeter=PERIMETER, origin_x=5.0, origin_y=2.0
        )
        pdu = PowerDevice(
            id=100, datacenter=dc, suite=suite, device_type="pdu", name="PDU-1",
            capacity_limit_kw=50.0, x=8.0, y=4.5, rotation=0.0,
        )
        ups = PowerDevice(
            id=300, datacenter=dc, suite=suite, device_type="ups", name="UPS-1",
            capacity_limit_kw=250.0, x=9.0, y=4.5, rotation=0.0,
        )
        PowerDevice(
            id=200, datacenter=dc, suite=suite, device_type="msb", name="MSB", capacity_limit_kw=500.0,
        )
        occupied_pdu, empty_pdu = (
            PowerDevice(
                id=device_id, datacenter=dc, suite=suite, device_type="rack_pdu",
                name=f"PDU-{device_id}", capacity_limit_kw=10.0,
                rated_amps=16.0, voltage=400.0, phases=3,
            )
            for device_id in (1, 2)
        )
        occupied = Space(suite=suite, row="AA", position=1, x=2.0, y=2.0, power_device=occupied_pdu)
        Space(suite=suite, row="AA", position=2, x=3.2, y=2.0, power_device=empty_pdu)
        Rack(id=1, name="RACK-0001", suite=suite, client=Client(name="Helix AI"), space=occupied)
        now = utcnow()
        session.add_all(
            [
                suite,
                PowerConnection(source=ups, target=pdu),
                PowerConnection(source=pdu, target=occupied_pdu),
                PowerConnection(source=pdu, target=empty_pdu),
                # Outside the 24h window, so excluded from the average.
                PowerReading(device=occupied_pdu, timestamp=now - timedelta(hours=30), watts=9_000),
                PowerReading(device=occupied_pdu, timestamp=now - timedelta(hours=2), watts=2_000),
                PowerReading(device=occupied_pdu, timestamp=now - timedelta(hours=1), watts=4_000),
            ]
        )
        session.commit()
        return suite.id


def test_floor_has_the_building_and_each_suites_outline_spaces_busways_and_cabinets(
    client, suite_id
):
    building = client.get("/api/datacenters/1/floor").json()
    assert building["perimeter"] == BUILDING
    (floor,) = building["suites"]
    occupied, empty = floor["spaces"]

    assert (floor["suite_id"], floor["name"]) == (suite_id, "Hall A")
    assert (floor["origin_x"], floor["origin_y"]) == (5.0, 2.0)
    assert floor["perimeter"] == PERIMETER
    assert (occupied["row"], occupied["position"], occupied["x"]) == ("AA", 1, 2.0)
    assert (occupied["rack_name"], occupied["client_name"]) == ("RACK-0001", "Helix AI")
    assert occupied["device_id"] == 1
    assert empty["rack_id"] is None
    assert floor["busways"] == [
        {"device_id": 100, "row": "AA", "space_ids": [occupied["space_id"], empty["space_id"]]}
    ]
    assert [(d["name"], d["parent_id"], d["x"], d["y"]) for d in floor["devices"]] == [
        ("PDU-1", 300, 8.0, 4.5),
        ("UPS-1", None, 9.0, 4.5),
    ]


def test_rack_reports_its_space_tap_off_and_24h_average(client, suite_id):
    rack = client.get("/api/racks/1").json()

    assert (rack["row"], rack["position"]) == ("AA", 1)
    assert (rack["rated_amps"], rack["voltage"], rack["phases"]) == (16.0, 400.0, 3)
    assert rack["latest_load_kw"] == 4.0
    assert rack["avg_load_kw_24h"] == 3.0
    assert rack["avg_utilization_pct_24h"] == 30.0


def test_floor_of_unknown_datacenter_is_404(client, suite_id):
    assert client.get("/api/datacenters/999/floor").status_code == 404


def test_suites_are_listed_per_datacenter(client, suite_id):
    assert [s["name"] for s in client.get("/api/datacenters/1/suites").json()] == ["Hall A"]


def test_racks_are_summarized_per_suite_and_per_client(client, suite_id):
    (rack,) = client.get(f"/api/suites/{suite_id}/racks").json()
    assert (rack["name"], rack["latest_load_kw"], rack["avg_load_kw_24h"]) == ("RACK-0001", 4.0, 3.0)
    client_id = rack["client_id"]
    assert [r["name"] for r in client.get(f"/api/clients/{client_id}/racks").json()] == ["RACK-0001"]


def test_a_clients_utilization_sums_its_racks_latest_readings(client, suite_id, session_factory):
    with session_factory() as session:
        client_id = session.query(Client.id).filter(Client.name == "Helix AI").scalar()
        session.add(ClientContract(suite_id=suite_id, client_id=client_id, contracted_power_kw=8.0))
        session.commit()

    utilization = client.get(f"/api/clients/{client_id}/utilization").json()
    assert (utilization["current_load_kw"], utilization["utilization_pct"], utilization["rack_count"]) == (
        4.0, 50.0, 1,
    )
