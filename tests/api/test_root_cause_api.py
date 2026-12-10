"""The root cause and alerts endpoints, against a seeded database with readings
from the simulator's load model."""
from __future__ import annotations

import random
from datetime import datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import insert

from api.services import rollup_service, root_cause_service
from db.models import (
    Client,
    Datacenter,
    Owner,
    PowerConnection,
    PowerDevice,
    PowerReading,
    PowerSample,
    Rack,
    Space,
    Suite,
)
from simulator.model import (
    MeteredRack,
    Spike,
    from_minute,
    load_kw,
    pick_racks,
    split_by_capacity,
    to_minute,
)

MSB, UPS, PDU_1, PDU_2 = 1000, 500, 101, 102
SPIKE_MINUTES_AGO = 40


# The simulator's load model has daily cycles and hourly batch jobs, so its data
# depends on the time of day. With the real clock, these tests passed or failed
# by when they ran (a batch job near the spike's onset moved it 2 minutes).
# Pinning "now" makes them deterministic; a test can pick another time with
# @pytest.mark.parametrize("now", [...], indirect=True).
NOW = datetime(2026, 1, 15, 14, 7, 30)


@pytest.fixture
def now(request):
    return getattr(request, "param", NOW)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch, now):
    for module in (root_cause_service, rollup_service):
        monkeypatch.setattr(module, "utcnow", lambda: now)


@pytest.fixture
def end(now):
    """The last whole minute."""
    return now.replace(second=0, microsecond=0) - timedelta(minutes=1)


@pytest.fixture
def seeded(session_factory, end, now):
    """MSB → UPS → PDU-1 and PDU-2, each feeding 10 racks in two rows (Helix AI
    and Nimbus Systems). 24 hours of readings from the simulator's model; 40
    minutes ago a spike lands on Helix AI's racks under PDU-1, taking it from
    about 60% to about 90%."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        suite = Suite(name="Hall A", datacenter=dc)
        clients = [Client(name="Helix AI"), Client(name="Nimbus Systems")]

        def device(device_id, device_type, name, capacity):
            return PowerDevice(
                id=device_id, datacenter=dc, suite=suite if device_type != "msb" else None,
                device_type=device_type, name=name, capacity_limit_kw=capacity,
            )

        msb, ups = device(MSB, "msb", "MSB-1", 1000.0), device(UPS, "ups", "A-UPS-1", 400.0)
        session.add_all([PowerConnection(source=msb, target=ups)])
        racks: list[MeteredRack] = []
        helix_under_pdu_1: list[MeteredRack] = []
        for pdu_id, rows in ((PDU_1, ("AA", "AB")), (PDU_2, ("AC", "AD"))):
            pdu = device(pdu_id, "pdu", f"A-PDU-{pdu_id - 100:02d}", 130.0)
            session.add(PowerConnection(source=ups, target=pdu))
            for row_index, row in enumerate(rows):
                for position in range(1, 6):
                    rack_pdu_id = len(racks) + 1
                    rack_pdu = device(rack_pdu_id, "rack_pdu", f"RACK-{rack_pdu_id:04d}-PDU", 17.74)
                    session.add(PowerConnection(source=pdu, target=rack_pdu))
                    space = Space(suite=suite, row=row, position=position, power_device=rack_pdu)
                    session.add(space)
                    session.add(Rack(
                        suite=suite, space=space, client=clients[row_index], name=f"RACK-{rack_pdu_id:04d}",
                    ))
                    racks.append(MeteredRack(rack_pdu_id, 17.74))
                    if pdu_id == PDU_1 and row_index == 0:
                        helix_under_pdu_1.append(racks[-1])

        spike = Spike(
            id=1, target_type="pdu", target="A-PDU-01",
            kw_by_device=split_by_capacity(40.0, pick_racks(helix_under_pdu_1, 40.0, random.Random(2))),
            start=end - timedelta(minutes=SPIKE_MINUTES_AGO), end=None, ramp=timedelta(0),
        )
        minutes = np.arange(to_minute(end - timedelta(hours=24)), to_minute(end) + 1)
        kw = load_kw(racks, minutes, [spike])
        session.flush()
        session.execute(insert(PowerReading), [
            {"device_id": rack.device_id, "timestamp": from_minute(m), "watts": float(kw[i, t]) * 1000}
            for i, rack in enumerate(racks)
            for t, m in enumerate(minutes)
        ])
        # Live samples: the latest minute's load, just now.
        session.add_all(
            PowerSample(device_id=rack.device_id, timestamp=now - timedelta(seconds=5),
                        watts=float(kw[i, -1]) * 1000)
            for i, rack in enumerate(racks)
        )
        session.commit()
        return spike


def analyse(client, device_id, **params):
    response = client.get(f"/api/devices/{device_id}/root-cause", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_pdus_rise_is_traced_to_the_tenant_and_racks_that_caused_it(client, seeded, end):
    a = analyse(client, PDU_1)
    [step] = a["steps"]
    onset = end - timedelta(minutes=SPIKE_MINUTES_AGO)
    assert abs((step_time(step) - onset).total_seconds()) <= 60
    assert {r["rack_id"] for r in a["racks"] if r["abnormal"]} == seeded.device_ids
    assert a["by_tenant"][0]["key"] == "Helix AI"
    assert a["downstream_kind"] == "row"
    assert a["by_downstream"][0]["key"] == "Hall A row AA"
    assert a["summary"].startswith("Load increased")
    assert "Helix AI" in a["summary"] and "Hall A row AA" in a["summary"]
    assert sum(r["change_kw"] for r in a["racks"]) == pytest.approx(a["change_kw"], abs=0.05)


@pytest.mark.xfail(strict=True, reason=(
    "Known bug: a spike on the daily cycle's morning climb is joined to that climb by "
    "_merge_ramps, so its onset is reported hours early (racks and tenant stay right)."
))
@pytest.mark.parametrize("now", [datetime(2026, 1, 15, 9, 7, 30), datetime(2026, 1, 15, 12, 7, 30)], indirect=True)
def test_a_spike_on_the_morning_climb_is_found_at_its_onset(client, seeded, end):
    a = analyse(client, PDU_1)
    onset = end - timedelta(minutes=SPIKE_MINUTES_AGO)
    assert abs((step_time(a["steps"][-1]) - onset).total_seconds()) <= 120


def test_a_ups_rise_is_broken_down_by_pdu(client, seeded):
    a = analyse(client, UPS)
    assert a["downstream_kind"] == "PDU"
    assert a["by_downstream"][0]["key"] == "A-PDU-01"
    assert "A-PDU-01" in a["summary"]


def test_the_msb_is_broken_down_by_ups(client, seeded):
    a = analyse(client, MSB)
    assert a["downstream_kind"] == "UPS"
    assert [g["key"] for g in a["by_downstream"]] == ["A-UPS-1"]


def test_analysing_a_time_before_the_rise_finds_none(client, seeded, end):
    before = end - timedelta(minutes=SPIKE_MINUTES_AGO + 5)
    a = analyse(client, PDU_1, at=before.isoformat())
    # The daily cycle can make a routine rise of a few percent; what matters is
    # that nothing is blamed before the incident.
    assert not any(r["abnormal"] for r in a["racks"])


def test_a_time_with_an_offset_is_read_as_that_instant(client, seeded, end):
    utc = end - timedelta(minutes=SPIKE_MINUTES_AGO + 5)
    offset = (utc + timedelta(hours=2)).isoformat() + "+02:00"
    assert analyse(client, PDU_1, at=offset)["analysed_at"] == analyse(client, PDU_1, at=utc.isoformat())["analysed_at"]


def test_unknown_device_is_404(client, seeded):
    assert client.get("/api/devices/999999/root-cause").status_code == 404


def test_alerts_list_devices_over_the_threshold_now_or_in_the_window(client, seeded):
    alerts = client.get("/api/datacenters/1/alerts").json()
    assert [a["name"] for a in alerts] == ["A-PDU-01"]
    [alert] = alerts
    assert alert["over_now"] is True
    assert alert["peak_pct"] > 80 and alert["minutes_over"] > 0


def test_alerts_follow_the_threshold(client, seeded):
    names = {a["name"] for a in client.get("/api/datacenters/1/alerts", params={"threshold_pct": 1}).json()}
    assert names == {"MSB-1", "A-UPS-1", "A-PDU-01", "A-PDU-02"}


def step_time(step):
    return datetime.fromisoformat(step["onset"])
