"""The root cause analysis on synthetic data: no database."""
from __future__ import annotations

import random
import re
from datetime import datetime, timedelta

import numpy as np
import pytest

from api.repositories.power_repository import ReadingColumns
from api.repositories.rack_repository import RackContext
from api.services.root_cause import (
    Device,
    Readings,
    analyse,
    find_steps,
    to_readings,
    trim_to_reported,
)
from simulator.model import MeteredRack, Spike, load_kw, pick_racks, split_by_capacity, to_minute

START = datetime(2026, 1, 1, 0, 0)
DAY = 24 * 60
LOOKBACK = 6 * 60


def flat(minutes: int = DAY, level: float = 100.0, noise: float = 0.5, seed: int = 0) -> np.ndarray:
    return level + np.random.default_rng(seed).normal(0, noise, minutes)


def test_a_flat_load_has_no_steps():
    assert find_steps(flat(), min_step_kw=5) == []


def test_a_sharp_step_is_found_at_its_onset():
    x = flat()
    x[1300:] += 20
    assert find_steps(x, min_step_kw=5) == [1300]


def test_a_rise_below_the_minimum_is_not_a_step():
    x = flat()
    x[1300:] += 3
    assert find_steps(x, min_step_kw=5) == []


def test_a_fall_is_not_a_step():
    x = flat()
    x[1300:] -= 20
    assert find_steps(x, min_step_kw=5) == []


def test_a_ramp_is_one_step_found_near_where_it_began():
    x = flat()
    x[1200:1260] += np.linspace(0, 40, 60)
    x[1260:] += 40
    [onset] = find_steps(x, min_step_kw=5)
    assert 1200 <= onset <= 1206


def test_two_separate_steps_are_both_found():
    x = flat()
    x[1200:] += 20
    x[1320:] += 20
    assert find_steps(x, min_step_kw=5) == [1200, 1320]


def test_a_step_minutes_old_is_found_at_its_onset():
    """The moment a device goes red is when an operator looks: a rise only a few
    minutes old must already be found, not placed earlier or missed."""
    x = flat()
    x[DAY - 3:] += 20
    assert find_steps(x, min_step_kw=5) == [DAY - 3]


def test_a_slow_ramp_is_one_rise_not_several_steps():
    x = flat()
    x[1100:1280] += np.linspace(0, 60, 180)  # three hours of steady climb
    x[1280:] += 60
    [onset] = find_steps(x, min_step_kw=5)
    assert 1100 <= onset <= 1115


def test_a_rise_after_a_plateau_is_a_separate_step():
    x = flat()
    x[1150:1170] += np.linspace(0, 20, 20)
    x[1170:] += 20
    x[1330:] += 20
    assert find_steps(x, min_step_kw=5) == [pytest.approx(1150, abs=3), 1330]


def test_a_jump_during_a_slow_climb_is_its_own_step_at_its_onset():
    x = flat()
    x[1000:1400] += np.linspace(0, 10, 400)  # the daily cycle's morning climb
    x[1400:] += 10
    x[1380:] += 40
    *_, onset = find_steps(x, min_step_kw=5)
    assert onset == 1380


def test_steps_are_only_searched_for_within_the_lookback():
    x = flat()
    x[600:] += 20
    assert find_steps(x, min_step_kw=5, lookback=LOOKBACK) == []


def test_readings_are_laid_out_as_racks_by_minutes_in_kw():
    rows = ReadingColumns.from_rows([
        (1, START, 1000.0),
        (2, START + timedelta(minutes=2), 3000.0),
        (9, START, 5000.0),  # not one of the racks
        (1, START + timedelta(minutes=3), 7000.0),  # after the window
    ])
    readings = to_readings(rows, [2, 1], START, START + timedelta(minutes=2, seconds=30))
    assert readings.loads_kw.shape == (2, 3)
    assert readings.loads_kw[1, 0] == 1.0  # rows follow the order the racks are given in
    assert readings.loads_kw[0, 2] == 3.0
    assert np.isnan(readings.loads_kw[1, 1])
    assert np.count_nonzero(~np.isnan(readings.loads_kw)) == 2


def test_trailing_minutes_nothing_reported_in_are_dropped():
    grid = np.array([[1.0, 2.0, np.nan], [1.0, np.nan, np.nan]])
    assert trim_to_reported(Readings(START, [1, 2], grid)).minutes == 2


def context(rack_pdu_id: int, client: str, row: str, capacity: float = 17.7) -> RackContext:
    return RackContext(
        rack_pdu_id=rack_pdu_id, rack_id=rack_pdu_id, rack_name=f"RACK-{rack_pdu_id:04d}",
        client_id=None, client_name=client, suite_name="Hall B", row=row, position=rack_pdu_id,
        capacity_kw=capacity, pdu_id=10, pdu_name="B-PDU-01",
    )


def run(loads: np.ndarray, contexts: dict[int, RackContext], capacity: float = 300.0):
    return analyse(
        Device(10, "B-PDU-01", "pdu", capacity),
        Readings(START, list(contexts), loads),
        contexts,
        lookback_minutes=LOOKBACK,
        downstream_kind="row",
        downstream_of=lambda c: f"{c.suite_name} row {c.row}",
    )


@pytest.fixture
def four_racks():
    contexts = {1: context(1, "Helix AI", "AA"), 2: context(2, "Helix AI", "AA"),
                3: context(3, "Nimbus Systems", "AB"), 4: context(4, "Nimbus Systems", "AB")}
    loads = np.vstack([flat(level=8.0, noise=0.1, seed=i) for i in range(4)])
    return contexts, loads


def test_a_rise_is_attributed_to_the_racks_that_rose(four_racks):
    contexts, loads = four_racks
    loads[[2, 3], 1350:] += 6.0  # Nimbus's racks, 90 minutes before the end
    a = run(loads, contexts)

    assert [s.onset for s in a.steps] == [START + timedelta(minutes=1350)]
    assert {r.rack_name for r in a.racks if r.abnormal} == {"RACK-0003", "RACK-0004"}
    assert a.by_tenant[0].key == "Nimbus Systems"
    assert a.by_tenant[0].share_pct == pytest.approx(100, abs=3)
    assert a.by_downstream[0].key == "Hall B row AB"
    assert "Nimbus Systems" in a.summary and "Hall B row AB" in a.summary


def test_a_rise_minutes_old_is_measured_from_its_onset(four_racks):
    """While a step is younger than the current period, the current period starts
    at the step, so its size isn't diluted by the minutes before it."""
    contexts, loads = four_racks
    loads[[2, 3], DAY - 3:] += 6.0
    a = run(loads, contexts)
    assert [s.onset for s in a.steps] == [START + timedelta(minutes=DAY - 3)]
    assert a.change_kw == pytest.approx(12.0, abs=0.5)
    assert {r.rack_name for r in a.racks if r.abnormal} == {"RACK-0003", "RACK-0004"}


def test_one_abnormal_rack_reads_in_the_singular(four_racks):
    contexts, loads = four_racks
    loads[2, 1350:] += 10.0
    loads[3, 1350:] += 0.5  # rises a little, within 5% of its rating
    summary = run(loads, contexts).summary
    assert "1 rack above its normal range accounts for" in summary


def test_two_tenants_are_named(four_racks):
    contexts, loads = four_racks
    loads[[0, 2], 1350:] += 6.0  # one Helix rack, one Nimbus rack
    summary = run(loads, contexts).summary
    assert "Helix AI" in summary and "Nimbus Systems" in summary


def test_only_the_tenants_and_rows_behind_most_of_the_rise_are_named(four_racks):
    contexts, loads = four_racks
    loads[0, 1350:] += 9.0  # a Helix rack: most of the rise
    loads[2, 1350:] += 1.5  # a Nimbus rack: above its normal range, but a small part
    a = run(loads, contexts)
    assert a.abnormal_rack_count == 2
    whose = a.findings[-1]
    assert (whose.label, whose.value) == ("Tenant and row", "Helix AI")
    assert whose.detail == "Hall B row AA"
    assert "Helix AI, Hall B row AA." in a.summary
    assert "Nimbus" not in a.summary and "row AB" not in a.summary


def test_findings_after_a_rise_say_when_how_much_which_racks_and_whose(four_racks):
    contexts, loads = four_racks
    loads[[2, 3], 1350:] += 6.0
    a = run(loads, contexts)
    assert [f.label for f in a.findings] == ["When", "Rise", "Contributing racks", "Tenant and row"]
    assert a.findings[0].value == "22:30 UTC"
    assert a.findings[2].value == "2 racks above normal range" and a.findings[2].alert


def test_each_step_is_traced_to_the_tenant_and_row_that_caused_it(four_racks):
    contexts, loads = four_racks
    loads[[0, 1], 1200:] += 6.0  # Helix AI's racks, in row AA
    loads[[2, 3], 1320:] += 6.0  # then Nimbus Systems' racks, in row AB, two hours later
    a = run(loads, contexts)
    first, second = a.steps
    assert (first.by_tenant[0].key, first.by_downstream[0].key) == ("Helix AI", "Hall B row AA")
    assert (second.by_tenant[0].key, second.by_downstream[0].key) == ("Nimbus Systems", "Hall B row AB")
    assert sum(t.change_kw for t in second.by_tenant) == pytest.approx(second.change_kw, abs=0.01)
    assert re.search(r"in 2 steps: \+1\d\.\d kW from 20:00 UTC \(Helix AI, Hall B row AA\) and "
                     r"\+1\d\.\d kW from 22:00 UTC \(Nimbus Systems, Hall B row AB\)\.", a.summary)
    assert re.fullmatch(r"\+1\d\.\d kW at 20:00 \(Helix AI, Hall B row AA\), "
                        r"\+1\d\.\d kW at 22:00 \(Nimbus Systems, Hall B row AB\)", a.findings[0].detail)


def test_a_rise_already_under_way_before_a_step_is_still_flagged(four_racks):
    """A smaller rise just before a step is too small to be a step itself, so it
    falls inside the step's baseline hour. It must not count as normal."""
    contexts, loads = four_racks
    loads[0, 1270:1310] += np.linspace(0, 6, 40)  # a Helix rack climbs, below the step size
    loads[0, 1310:] += 6.0
    loads[[2, 3], 1320:] += 6.0  # then Nimbus's racks jump
    a = run(loads, contexts)
    assert [s.onset for s in a.steps] == [START + timedelta(minutes=1320)]
    assert {r.rack_name for r in a.racks if r.abnormal} == {"RACK-0001", "RACK-0003", "RACK-0004"}


def test_rack_changes_add_up_to_the_device_change(four_racks):
    contexts, loads = four_racks
    loads[0, 1350:] += 6.0
    loads[3, 1350:] -= 2.0
    a = run(loads, contexts)
    assert sum(r.change_kw for r in a.racks) == pytest.approx(a.change_kw, abs=0.01)
    assert a.abnormal_change_kw + a.other_change_kw == pytest.approx(a.change_kw, abs=0.01)


def test_no_rise_says_so(four_racks):
    contexts, loads = four_racks
    a = run(loads, contexts)
    assert a.steps == []
    assert not any(r.abnormal for r in a.racks)
    assert all(g.share_pct is None for g in a.by_tenant)
    assert a.summary.startswith("No significant load increase in the last 6 h.")


def test_no_rise_explains_what_makes_up_the_load(four_racks):
    """A device can be full without having risen: then the useful answer is who
    holds the load now, and whether any rack is near its own limit."""
    contexts, loads = four_racks
    loads[[2, 3], :] += 7.0  # Nimbus's racks have always run hotter: 15 of 17.7 kW
    a = run(loads, contexts)
    assert a.steps == []
    assert [g.key for g in a.by_tenant] == ["Nimbus Systems", "Helix AI"]  # by current load
    assert a.by_tenant[0].load_share_pct == pytest.approx(30 / 46 * 100, abs=1)
    assert a.racks[0].current_kw >= a.racks[-1].current_kw
    assert "Current load by tenant: Nimbus Systems 65%, Helix AI 35%." in a.summary
    assert "Largest row: Hall B row AB, 65% of the load." in a.summary
    assert "2 racks are above 80% of their own rating: RACK-0003 and RACK-0004." in a.summary
    assert {r.rack_name for r in a.racks if r.hot} == {"RACK-0003", "RACK-0004"}
    assert [f.label for f in a.findings] == ["Rise", "Load at 23:59 UTC", "Largest tenant", "Largest row"]
    assert a.findings[3].detail == "65% of the load · 2 racks above 80% of rating" and a.findings[3].alert


def test_every_group_carries_its_share_of_current_load(four_racks):
    contexts, loads = four_racks
    loads[[2, 3], 1350:] += 6.0
    a = run(loads, contexts)
    assert sum(g.load_share_pct for g in a.by_tenant) == pytest.approx(100, abs=0.2)
    assert a.by_tenant[0].key == "Nimbus Systems"  # with a rise, ordered by change


def test_a_rack_repeating_its_usual_swing_is_not_abnormal(four_racks):
    contexts, loads = four_racks
    # Rack 1 runs a batch job for 20 minutes of every hour, all day.
    for hour in range(DAY // 60):
        loads[0, hour * 60 + 40: hour * 60 + 60] += 4.0
    loads[[2, 3], 1350:] += 6.0
    a = run(loads, contexts)
    assert {r.rack_name for r in a.racks if r.abnormal} == {"RACK-0003", "RACK-0004"}


def test_a_rise_with_no_abnormal_rack_names_no_source(four_racks):
    contexts, loads = four_racks
    # Every rack runs the same batch job for the last 20 minutes of every hour:
    # the device steps up as they start, but each rack is doing what it always does.
    for hour in range(DAY // 60):
        loads[:, hour * 60 + 40: hour * 60 + 60] += 4.0
    a = run(loads, contexts)
    assert [s.onset for s in a.steps] == [START + timedelta(minutes=DAY - 20)]
    assert not any(r.abnormal for r in a.racks)
    assert "these readings do not single out a source for the increase" in a.summary
    assert "routine" not in a.summary
    assert (a.findings[2].label, a.findings[2].value) == ("Contributing racks", "None above normal range")


def test_simulated_tenant_spike_on_a_shared_pdu_is_traced_to_that_tenant():
    """The simulator's own load model, with its daily cycles, drift and batch jobs:
    a spike restricted to one tenant's racks, as `make spike --client` makes."""
    tenants = ["Cirrus Cloud", "Helix AI", "Meridian Bank", "Nimbus Systems"]
    capacities = [8.87, 17.74, 17.74, 34.92]
    contexts = {
        i: context(i, tenants[(i - 1) // 5], f"A{chr(ord('A') + (i - 1) // 5)}", capacities[i % 4])
        for i in range(1, 21)
    }
    racks = [MeteredRack(i, c.capacity_kw) for i, c in contexts.items()]
    helix = [rack for rack in racks if contexts[rack.device_id].client_name == "Helix AI"]
    end = START + timedelta(days=1)
    onset = end - timedelta(minutes=40)
    spike = Spike(
        id=1, target_type="pdu", target="B-PDU-01",
        kw_by_device=split_by_capacity(60.0, pick_racks(helix, 60.0, random.Random(1))),
        start=onset, end=None, ramp=timedelta(0),
    )
    minutes = np.arange(to_minute(START), to_minute(end))
    a = run(load_kw(racks, minutes, [spike]), contexts)

    assert a.steps and abs((a.steps[0].onset - onset).total_seconds()) <= 120
    assert {r.rack_id for r in a.racks if r.abnormal} == spike.device_ids
    assert a.by_tenant[0].key == "Helix AI"
    assert "Helix AI" in a.summary


def test_a_gap_in_one_racks_readings_is_not_a_rise(four_racks):
    """A rack that stops reporting for a while and comes back at the same load
    did not rise: a missing reading is not a reading of zero."""
    contexts, loads = four_racks
    loads[0, 1300:1380] = np.nan
    a = run(loads, contexts, capacity=100.0)  # the rack's 8 kW is a step on this device
    assert a.steps == []
    assert not any(r.abnormal for r in a.racks)
    assert a.change_kw == pytest.approx(0, abs=0.5)


def test_a_gap_during_the_baseline_does_not_make_a_rack_look_risen(four_racks):
    contexts, loads = four_racks
    loads[0, 1260:1330] = np.nan  # Helix's rack is silent through the baseline hour
    loads[[2, 3], 1350:] += 6.0
    a = run(loads, contexts)
    assert [s.onset for s in a.steps] == [START + timedelta(minutes=1350)]
    assert {r.rack_name for r in a.racks if r.abnormal} == {"RACK-0003", "RACK-0004"}
    helix = next(g for g in a.by_tenant if g.key == "Helix AI")
    assert helix.change_kw == pytest.approx(0, abs=0.5)


def test_a_rack_that_has_stopped_reporting_is_reported(four_racks):
    contexts, loads = four_racks
    loads[1, DAY - 30:] = np.nan
    a = run(loads, contexts)
    assert a.steps == []
    assert a.racks_not_reporting == 1
    assert "1 rack has not reported in the last 10 minutes; its last reading is used." in a.summary


def test_a_measured_zero_is_kept_as_zero(four_racks):
    """A rack that really draws nothing is different from one that is silent."""
    contexts, loads = four_racks
    loads[0, : DAY - 60] = 0.0  # powered on an hour ago
    a = run(loads, contexts)
    assert a.racks_not_reporting == 0
    assert a.change_kw > 5


def test_many_missing_readings_are_reported(four_racks):
    contexts, loads = four_racks
    loads[2, DAY - 120: DAY - 60] = np.nan  # an hour of one rack's last 6 h: 4% of readings
    a = run(loads, contexts)
    assert a.missing_reading_pct == pytest.approx(4.2, abs=0.1)
    assert "4% of readings in the last 6 h are missing" in a.summary


def test_a_rise_too_small_for_a_large_device_is_not_a_step(four_racks):
    """The smallest step is 3% of the device's capacity, so a rise that is
    clear on a PDU can be too small to register on the UPS or MSB above it."""
    contexts, loads = four_racks
    loads[[2, 3], 1350:] += 6.0  # 12 kW: a step on a 300 kW PDU
    assert run(loads, contexts, capacity=300.0).steps
    assert run(loads, contexts, capacity=1000.0).steps == []  # 3% is 30 kW
