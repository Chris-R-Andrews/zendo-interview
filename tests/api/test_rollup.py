from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from api.services.rollup_service import RollupService
from db.models import (
    Datacenter,
    Owner,
    PowerConnection,
    PowerDevice,
    PowerReading,
    PowerSample,
    Suite,
)
from lib.clock import utcnow

MSB, PDU_A, PDU_B = 100, 10, 11


def ten_minutes_ago() -> datetime:
    """The start of a 10-minute bucket that has fully elapsed."""
    earlier = utcnow() - timedelta(minutes=20)
    return earlier.replace(minute=earlier.minute // 10 * 10, second=0, microsecond=0)


@pytest.fixture
def base():
    return ten_minutes_ago()


@pytest.fixture
def tree(session_factory, base):
    """MSB → PDU-A → racks 1 and 2; MSB → PDU-B → rack 3 (10 kW each). Three minutes
    of readings from ``base``, plus one reading on rack 1 from two days earlier."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        suite = Suite(name="Hall A", datacenter=dc)

        def device(device_id, device_type, capacity):
            return PowerDevice(
                id=device_id, datacenter=dc, suite=suite, device_type=device_type,
                name=f"{device_type}-{device_id}", capacity_limit_kw=capacity,
            )

        msb, pdu_a, pdu_b = device(MSB, "msb", 100.0), device(PDU_A, "pdu", 20.0), device(PDU_B, "pdu", 20.0)
        racks = {n: device(n, "rack_pdu", 10.0) for n in (1, 2, 3)}
        session.add_all(
            [
                PowerConnection(source=msb, target=pdu_a),
                PowerConnection(source=msb, target=pdu_b),
                PowerConnection(source=pdu_a, target=racks[1]),
                PowerConnection(source=pdu_a, target=racks[2]),
                PowerConnection(source=pdu_b, target=racks[3]),
            ]
        )
        kw = {1: [4.0, 6.0, 9.0], 2: [5.0, 5.0, 8.0], 3: [1.0, 1.0, 1.0]}
        for n, loads in kw.items():
            for minute, load in enumerate(loads):
                session.add(
                    PowerReading(device=racks[n], timestamp=base + timedelta(minutes=minute), watts=load * 1000)
                )
        session.add(PowerReading(device=racks[1], timestamp=base - timedelta(days=2), watts=10_000))
        session.commit()


def series(client, device_id, **params):
    return client.get(f"/api/devices/{device_id}/series", params=params).json()


def test_a_rack_pdu_series_is_its_own_readings_bucketed(client, tree, base):
    (point,) = series(client, 1, bucket_minutes=10, hours=1)["points"]

    assert point == {"timestamp": base.isoformat(), "load_kw": pytest.approx(19 / 3, abs=1e-3), "peak_kw": 9.0}


def test_upstream_series_sum_every_rack_beneath_each_minute(client, tree, base):
    pdu = series(client, PDU_A, bucket_minutes=1, hours=1)
    msb = series(client, MSB, bucket_minutes=1, hours=1)

    assert [p["load_kw"] for p in pdu["points"]] == [9.0, 11.0, 17.0]
    assert [p["load_kw"] for p in msb["points"]] == [10.0, 12.0, 18.0]
    assert (msb["name"], msb["capacity_limit_kw"]) == ("msb-100", 100.0)


def test_series_only_covers_the_requested_window(client, tree):
    assert len(series(client, 1, bucket_minutes=1, hours=72)["points"]) == 4
    assert len(series(client, 1, bucket_minutes=1, hours=1)["points"]) == 3


def test_unknown_device_is_404(client, tree):
    assert client.get("/api/devices/999/series").status_code == 404


def test_utilization_summarizes_every_device_most_utilized_first(client, tree):
    by_name = {u["name"]: u for u in client.get("/api/datacenters/1/utilization").json()}
    ranked = [u["name"] for u in client.get("/api/datacenters/1/utilization").json()]

    rack = by_name["rack_pdu-1"]
    assert (rack["peak_kw"], rack["mean_kw"], rack["utilization_pct"]) == (10.0, 7.25, 100.0)
    assert rack["hours_over_80pct"] == round(2 / 60, 2)  # the 9 kW and 10 kW minutes

    pdu = by_name["pdu-10"]
    assert (pdu["peak_kw"], pdu["utilization_pct"], pdu["hours_over_80pct"]) == (17.0, 85.0, round(1 / 60, 2))
    # PDU-A's two-days-ago minute has only rack 1 reporting: 10 kW.
    assert pdu["mean_kw"] == pytest.approx((9 + 11 + 17 + 10) / 4)
    assert by_name["msb-100"]["peak_kw"] == 18.0
    assert ranked[0] == "rack_pdu-1"


def test_live_load_rolls_up_each_rack_pdus_latest_recent_sample(client, tree, session_factory):
    now = utcnow()
    with session_factory() as session:
        session.add_all(
            [
                PowerSample(device_id=1, timestamp=now - timedelta(seconds=10), watts=4_000),
                PowerSample(device_id=1, timestamp=now - timedelta(seconds=5), watts=5_000),
                PowerSample(device_id=2, timestamp=now - timedelta(seconds=5), watts=None),
                PowerSample(device_id=2, timestamp=now - timedelta(seconds=10), watts=3_000),
                # Too old to count as live.
                PowerSample(device_id=3, timestamp=now - timedelta(minutes=5), watts=9_000),
            ]
        )
        session.commit()

    pdu = client.get(f"/api/devices/{PDU_A}/live").json()
    assert (pdu["load_kw"], pdu["utilization_pct"], pdu["reporting_devices"]) == (8.0, 40.0, 2)
    assert client.get(f"/api/devices/{PDU_B}/live").json()["load_kw"] is None
    assert client.get("/api/devices/999/live").status_code == 404


def test_live_loads_give_every_reporting_device_its_share_of_capacity(client, tree, session_factory):
    now = utcnow()
    with session_factory() as session:
        session.add_all(
            [
                PowerSample(device_id=1, timestamp=now - timedelta(seconds=5), watts=9_000),
                PowerSample(device_id=2, timestamp=now - timedelta(seconds=5), watts=8_000),
                # Too old to count as live: rack 3 and PDU-B are left out.
                PowerSample(device_id=3, timestamp=now - timedelta(minutes=5), watts=1_000),
            ]
        )
        session.commit()

    loads = {d["device_id"]: d for d in client.get("/api/datacenters/1/live-loads").json()}
    assert set(loads) == {1, 2, PDU_A, MSB}
    assert loads[1]["utilization_pct"] == 90.0
    assert (loads[PDU_A]["load_kw"], loads[PDU_A]["utilization_pct"]) == (17.0, 85.0)
    assert loads[MSB]["utilization_pct"] == 17.0


def test_minute_loads_roll_every_upstream_device_up_over_the_window(tree, base, session_factory):
    with session_factory() as session:
        loads = RollupService(session).minute_loads(1, base - timedelta(minutes=1), base + timedelta(minutes=5))

    assert loads is not None and loads.start == base  # the reading two days earlier is outside it
    assert list(loads.kw[PDU_A]) == [9.0, 11.0, 17.0]
    assert list(loads.kw[MSB]) == [10.0, 12.0, 18.0]
    assert set(loads.kw) == {MSB, PDU_A, PDU_B}  # rack PDUs are not rolled up


def test_minute_loads_are_none_without_readings(tree, base, session_factory):
    with session_factory() as session:
        assert RollupService(session).minute_loads(1, base + timedelta(hours=1), base + timedelta(hours=2)) is None
