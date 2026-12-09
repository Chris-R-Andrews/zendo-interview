"""The feeder roll-up stays equal to the readings it is derived from, through the
writes ``ReadingStore`` makes for the simulator and ingester: new minutes,
upserts that rewrite history, prunes and clears."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from db.models import (
    Datacenter,
    FeederMinuteLoad,
    Owner,
    PowerConnection,
    PowerDevice,
    PowerReading,
)
from db.rollups import ensure_feeder_rollup, rebuild_feeder_rollup
from ingestion.samples import Sample
from ingestion.store import ReadingStore

BASE = datetime(2026, 1, 1, 12, 0)
PDU_A, PDU_B = 10, 11
RACKS = {1: PDU_A, 2: PDU_A, 3: PDU_B}


@pytest.fixture
def store(session_factory):
    """PDU-A feeds rack PDUs 1 and 2; PDU-B feeds rack PDU 3. No readings yet."""
    with session_factory() as session:
        dc = Datacenter(id=1, owner=Owner(name="Owner"))
        pdus = {
            pdu_id: PowerDevice(id=pdu_id, datacenter=dc, device_type="pdu", name=f"PDU-{pdu_id}", capacity_limit_kw=300.0)
            for pdu_id in (PDU_A, PDU_B)
        }
        for rack_id, pdu_id in RACKS.items():
            rack = PowerDevice(id=rack_id, datacenter=dc, device_type="rack_pdu", name=f"R-{rack_id}", capacity_limit_kw=17.0)
            session.add(PowerConnection(source=pdus[pdu_id], target=rack))
        session.commit()
    return ReadingStore(session_factory)


def write(store, minutes, watts=lambda rack, minute: 1000.0 * rack + minute):
    store.write(
        Sample(rack, BASE + timedelta(minutes=m), watts(rack, m)) for rack in RACKS for m in minutes
    )


def rollup(session_factory):
    with session_factory() as session:
        return {
            (device_id, timestamp): (watts, readings)
            for device_id, timestamp, watts, readings in session.execute(
                select(FeederMinuteLoad.device_id, FeederMinuteLoad.timestamp,
                       FeederMinuteLoad.watts, FeederMinuteLoad.readings)
            )
        }


def from_readings(session_factory):
    """The roll-up as it should be: summed from the readings directly."""
    with session_factory() as session:
        return {
            (feeder, timestamp): (watts, readings)
            for feeder, timestamp, watts, readings in session.execute(
                select(PowerConnection.source_id, PowerReading.timestamp,
                       func.sum(PowerReading.watts), func.count())
                .join(PowerConnection, PowerConnection.target_id == PowerReading.device_id)
                .group_by(PowerConnection.source_id, PowerReading.timestamp)
            )
        }


def assert_in_step(session_factory):
    actual, expected = rollup(session_factory), from_readings(session_factory)
    assert actual.keys() == expected.keys()
    for key, (watts, readings) in expected.items():
        assert actual[key] == (pytest.approx(watts), readings)


def test_new_readings_are_summed_per_feeder_and_minute(session_factory, store):
    write(store, range(3))
    assert rollup(session_factory)[(PDU_A, BASE)] == (1000.0 + 2000.0, 2)
    assert rollup(session_factory)[(PDU_B, BASE + timedelta(minutes=2))] == (3002.0, 1)
    assert_in_step(session_factory)


def test_rewriting_history_updates_the_roll_up(session_factory, store):
    write(store, range(5))
    write(store, range(1, 3), watts=lambda rack, minute: 5000.0)  # a spike rewrites minutes 1-2
    assert rollup(session_factory)[(PDU_A, BASE + timedelta(minutes=1))] == (10_000.0, 2)
    assert_in_step(session_factory)


def test_pruned_and_cleared_readings_leave_the_roll_up(session_factory, store):
    write(store, range(5))
    store.prune(BASE + timedelta(minutes=2))
    assert min(timestamp for _, timestamp in rollup(session_factory)) == BASE + timedelta(minutes=2)
    assert_in_step(session_factory)
    store.clear()
    assert rollup(session_factory) == {}


def test_an_existing_database_gets_the_roll_up_built_from_its_readings(session_factory, store):
    engine = session_factory.kw["bind"]
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE feeder_minute_loads"))
    with session_factory() as session:  # written around the store, as before the roll-up existed
        session.add(PowerReading(device_id=1, timestamp=BASE, watts=500.0))
        session.commit()

    assert ensure_feeder_rollup(engine) is True
    assert_in_step(session_factory)
    write(store, range(1, 6))  # and the store keeps it from here
    assert_in_step(session_factory)
    assert ensure_feeder_rollup(engine) is False


def test_a_batch_refreshes_its_first_and_last_minute(session_factory, store):
    """The refresh window is the batch's own span: its ends must be included."""
    store.write([Sample(1, BASE, 1.0), Sample(3, BASE + timedelta(minutes=9), 2.0)])
    assert rollup(session_factory) == {(PDU_A, BASE): (1.0, 1), (PDU_B, BASE + timedelta(minutes=9)): (2.0, 1)}


def test_rebuild_recomputes_after_rewiring(session_factory, store):
    write(store, range(3))
    with session_factory() as session:
        session.execute(text("UPDATE power_connections SET source_id = :b WHERE target_id = 2"), {"b": PDU_B})
        session.commit()
    rebuild_feeder_rollup(session_factory.kw["bind"])
    assert rollup(session_factory)[(PDU_B, BASE)] == (2000.0 + 3000.0, 2)
    assert_in_step(session_factory)
