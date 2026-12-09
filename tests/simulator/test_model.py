from __future__ import annotations

import random
from datetime import datetime, timedelta

import numpy as np

from simulator.model import (
    MeteredRack,
    Spike,
    load_kw,
    minute_samples_kw,
    pick_racks,
    split_by_capacity,
    to_minute,
)

T0 = datetime(2026, 1, 1)
RACKS = [MeteredRack(1, 20.0), MeteredRack(2, 10.0), MeteredRack(3, 10.0)]
MINUTES = np.arange(to_minute(T0), to_minute(T0) + 180)


def spike(**overrides) -> Spike:
    fields = {
        "id": 1, "target_type": "pdu", "target": "PDU", "kw_by_device": {1: 5.0, 2: 5.0},
        "start": T0 + timedelta(minutes=60), "end": T0 + timedelta(minutes=120),
        "ramp": timedelta(0),
    }
    return Spike(**{**fields, **overrides})


def test_baseline_varies_but_stays_well_inside_capacity():
    racks = [MeteredRack(device_id, 10.0) for device_id in range(1, 201)]
    day = np.arange(to_minute(T0), to_minute(T0) + 1440)
    utilization = load_kw(racks, day, []) / 10.0
    assert utilization.min() > 0.25 and utilization.max() < 0.8
    # Every rack moves by at least 5% of its own draw over a day.
    assert np.all(utilization.max(axis=1) / utilization.min(axis=1) > 1.05)


def test_load_is_a_pure_function_of_device_and_minute():
    whole = load_kw(RACKS, MINUTES, [])
    np.testing.assert_array_equal(load_kw(RACKS[1:2], MINUTES[50:60], []), whole[1:2, 50:60])


def test_a_spike_is_shared_in_proportion_to_capacity():
    # 15 kW over a 20 kW and a 10 kW rack: each gets half of its capacity.
    assert split_by_capacity(15.0, RACKS[:2]) == {1: 10.0, 2: 5.0}


def test_a_spike_loads_its_racks_and_only_lasts_its_window():
    extra = load_kw(RACKS, MINUTES, [spike()]) - load_kw(RACKS, MINUTES, [])
    # 5 kW on each of two racks, give or take the ±2% noise on the loaded rack.
    assert np.allclose(extra[:2, 60:120], 5.0, rtol=0.03)
    assert np.all(extra[:, :60] == 0) and np.all(extra[:, 120:] == 0)
    assert np.all(extra[2] == 0)


def test_a_spike_ramps_in_linearly():
    extra = load_kw(RACKS, MINUTES, [spike(ramp=timedelta(minutes=40))]) - load_kw(RACKS, MINUTES, [])
    assert np.allclose(extra[0, [60, 80, 100]], [0.0, 2.5, 5.0], rtol=0.03)


def test_a_minutes_samples_wobble_but_average_exactly_to_its_load():
    minute = to_minute(T0) + 30
    samples = minute_samples_kw(RACKS, minute, [spike()])
    load = load_kw(RACKS, np.array([minute]), [spike()])

    assert samples.shape == (3, 12)
    np.testing.assert_allclose(samples.mean(axis=1, keepdims=True), load)
    assert np.all(samples.std(axis=1) > 0)


def test_a_spike_is_picked_onto_as_few_random_racks_as_keep_each_within_30_percent():
    racks = [MeteredRack(device_id, 10.0) for device_id in range(1, 21)]
    picked = pick_racks(racks, 10.0, random.Random(0))
    # 10 kW at no more than 3 kW (30%) a rack: four racks.
    assert len(picked) == 4 and len(set(picked)) == 4
    assert len(pick_racks(racks, 1_000.0, random.Random(0))) == 20  # more than all can take
    assert len(pick_racks(racks, 10.0, random.Random(0), count=7)) == 7
