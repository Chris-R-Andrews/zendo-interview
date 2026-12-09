from __future__ import annotations

from datetime import timedelta

import pytest

from db.models import Datacenter, Owner, PowerConnection, PowerDevice, PowerSample, Suite
from lib.clock import utcnow


@pytest.fixture
def tree(session_factory):
    """MSB → UPS → PDU → one rack PDU."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        suite = Suite(name="Hall A", datacenter=dc)

        def device(device_id, device_type, **kwargs):
            return PowerDevice(
                id=device_id, datacenter=dc, device_type=device_type,
                name=f"{device_type}-{device_id}", capacity_limit_kw=100.0, **kwargs,
            )

        msb, ups = device(100, "msb"), device(20, "ups", suite=suite)
        pdu, rack_pdu = device(10, "pdu", suite=suite), device(1, "rack_pdu", suite=suite)
        session.add_all(
            [
                PowerConnection(source=msb, target=ups),
                PowerConnection(source=ups, target=pdu),
                PowerConnection(source=pdu, target=rack_pdu),
            ]
        )
        session.commit()


def test_tree_stops_at_pdus_and_links_each_to_its_parent(client, tree):
    nodes = client.get("/api/datacenters/1/power-tree").json()

    assert sorted((n["device_id"], n["parent_id"], n["device_type"]) for n in nodes) == [
        (10, 20, "pdu"),
        (20, 100, "ups"),
        (100, None, "msb"),
    ]
    assert next(n for n in nodes if n["device_id"] == 10)["suite_id"] is not None


def test_each_node_carries_its_live_load_and_whether_its_over_80_percent(client, tree, session_factory):
    with session_factory() as session:
        session.add(PowerSample(device_id=1, timestamp=utcnow() - timedelta(seconds=5), watts=85_000))
        session.commit()

    nodes = {n["device_id"]: n for n in client.get("/api/datacenters/1/power-tree").json()}
    # 85 kW everywhere: over 80% of each 100 kW device.
    for device_id in (10, 20, 100):
        node = nodes[device_id]
        assert (node["load_kw"], node["utilization_pct"], node["over_limit"]) == (85.0, 85.0, True)


def test_a_node_with_nothing_reporting_has_no_load(client, tree):
    pdu = next(n for n in client.get("/api/datacenters/1/power-tree").json() if n["device_id"] == 10)
    assert (pdu["load_kw"], pdu["over_limit"]) == (None, False)
