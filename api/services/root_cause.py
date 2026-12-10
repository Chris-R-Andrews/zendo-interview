"""Works out why a device's load went up. Takes readings in, returns the
analysis; no database access.

A device's load is the sum of the racks it feeds, because only racks are
metered. The steps are:
1. Find when the device's total load went up.
2. Compare each rack before and after, and flag racks that are higher than
   they normally get.
3. Add the racks up by tenant and by the next device down.
4. Write a short summary.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from operator import attrgetter
from typing import NamedTuple

import numpy as np

from api.repositories.power_repository import ReadingColumns
from api.repositories.rack_repository import RackContext
from api.schemas import GroupChange, LoadStep, RackChange, RootCauseAnalysis

CURRENT_PERIOD_MINUTES = 10
BASELINE_PERIOD_MINUTES = 60
MINUTES_NEEDED_AFTER_A_RISE = 2
SMOOTHING_MINUTES = 10
MAX_STEPS = 3
MIN_STEP_FRACTION_OF_CAPACITY = 0.03
RAMP_START_FRACTION_OF_STEP = 0.05
JUMP_MINUTES = 3
JUMP_FRACTION_OF_STEP = 0.5
JUMP_START_FRACTION_OF_STEP = 0.1
NORMAL_RANGE_PERCENTILE = 99
ABNORMAL_MARGIN_FRACTION_OF_RATING = 0.05
SMALLEST_RISE_GIVEN_SHARES_KW = 0.05


@dataclass(frozen=True)
class Readings:
    """The load of each rack, minute by minute.

    ``loads_kw[row, minute]`` is the load of rack ``rack_pdu_ids[row]`` at
    ``start + minute`` minutes. Missing readings are NaN."""
    start: datetime
    rack_pdu_ids: list[int]
    loads_kw: np.ndarray

    @property
    def minutes(self) -> int:
        return self.loads_kw.shape[1]

    def time_at(self, minute: int) -> datetime:
        return self.start + timedelta(minutes=minute)


def to_readings(
    columns: ReadingColumns, rack_pdu_ids: Sequence[int], start: datetime, end: datetime
) -> Readings:
    """Put the readings into a grid with one row per rack and one column per
    minute from ``start`` to ``end``, converted to kW. Readings from other
    devices, or outside the time window, are left out."""
    start = _whole_minute(start)
    minutes = _minutes_between(start, _whole_minute(end)) + 1
    rack_pdu_ids = list(rack_pdu_ids)
    grid = np.full((len(rack_pdu_ids), minutes), np.nan)
    if not rack_pdu_ids or len(columns) == 0:
        return Readings(start, rack_pdu_ids, grid)

    rows = _row_of_each_reading(columns.device_ids, rack_pdu_ids)
    minute_of_each = (columns.timestamps - np.datetime64(start, "us")) // np.timedelta64(1, "m")
    in_grid = (rows >= 0) & (minute_of_each >= 0) & (minute_of_each < minutes)
    grid[rows[in_grid], minute_of_each[in_grid]] = columns.watts[in_grid] / 1000.0
    return Readings(start, rack_pdu_ids, grid)


def _row_of_each_reading(reading_device_ids: np.ndarray, rack_pdu_ids: list[int]) -> np.ndarray:
    """For each reading, the grid row of its rack, or -1 if the rack is not in the grid."""
    row_by_device = {device_id: row for row, device_id in enumerate(rack_pdu_ids)}
    distinct_ids, index_into_distinct = np.unique(reading_device_ids, return_inverse=True)
    row_of_distinct = np.array([row_by_device.get(int(device_id), -1) for device_id in distinct_ids])
    return row_of_distinct[index_into_distinct]


def _whole_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _minutes_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // 60)


def trim_to_reported(readings: Readings) -> Readings:
    """Remove the last minutes that have no readings yet, such as the current minute."""
    reported_minutes = np.flatnonzero(~np.all(np.isnan(readings.loads_kw), axis=0))
    if reported_minutes.size == 0:
        return readings
    last_reported = reported_minutes[-1]
    return Readings(readings.start, readings.rack_pdu_ids, readings.loads_kw[:, : last_reported + 1])


def find_steps(total_kw: np.ndarray, min_step_kw: float, *, lookback: int | None = None) -> list[int]:
    """The minutes where the load went up and stayed up, oldest first.

    Finds the biggest rise first, then looks for more rises before and after
    it, up to MAX_STEPS. Only the last ``lookback`` minutes are searched."""
    search_from = 0 if lookback is None else max(0, len(total_kw) - lookback)
    rises: list[_Rise] = []
    stretches_to_search = [(search_from, len(total_kw))]
    while stretches_to_search and len(rises) < MAX_STEPS:
        start, end = stretches_to_search.pop()
        rise = _latest_rise(total_kw[start:end], min_step_kw)
        if rise is None:
            continue
        onset = rise.onset + start
        rises.append(_Rise(onset, rise.is_jump))
        stretches_to_search.append((onset, end))
        stretches_to_search.append((start, onset))
    rises.sort(key=attrgetter("onset"))
    return _merge_continuing_ramps(total_kw, rises, min_step_kw)


class _Rise(NamedTuple):
    onset: int
    is_jump: bool


def _latest_rise(load_kw: np.ndarray, min_step_kw: float) -> _Rise | None:
    """The start of the biggest rise in ``load_kw`` that has not gone back
    down by the end. None if there is no rise of at least ``min_step_kw``."""
    if len(load_kw) < BASELINE_PERIOD_MINUTES + MINUTES_NEEDED_AFTER_A_RISE:
        return None
    split = _best_split(load_kw)
    if split is None:
        return None
    level_now = float(load_kw[max(split, len(load_kw) - CURRENT_PERIOD_MINUTES):].mean())
    if _is_jump(load_kw, split, level_now):
        onset = _start_of_jump(load_kw, split, level_now)
        if level_now - _level_before(load_kw, onset) >= min_step_kw:
            return _Rise(onset, is_jump=True)
    # A small jump can sit on top of a slower climb, so measure it as a ramp too.
    onset = _start_of_ramp(load_kw, split, level_now)
    if level_now - _level_before(load_kw, onset) >= min_step_kw:
        return _Rise(onset, is_jump=False)
    return None


def _best_split(load_kw: np.ndarray) -> int | None:
    """The minute where the load is most clearly higher after than before.
    None if the load never goes up.

    Each candidate minute is scored by how much higher the average after it is
    than the average before it. Minutes near the ends are weighted down,
    because an average over a few minutes is easily skewed by noise. Only two
    minutes are needed after a candidate, so a rise is found almost at once."""
    minutes = len(load_kw)
    running_total = np.concatenate(([0.0], np.cumsum(load_kw)))
    candidates = np.arange(BASELINE_PERIOD_MINUTES, minutes - MINUTES_NEEDED_AFTER_A_RISE + 1)
    mean_before = running_total[candidates] / candidates
    mean_after = (running_total[minutes] - running_total[candidates]) / (minutes - candidates)
    weight_against_the_ends = np.sqrt(candidates * (minutes - candidates) / minutes)
    score = (mean_after - mean_before) * weight_against_the_ends
    if score.max() <= 0:
        return None
    return int(candidates[np.argmax(score)])


def _is_jump(load_kw: np.ndarray, split: int, level_now: float) -> bool:
    """True if at least half of the rise happened within a few minutes of
    ``split``, rather than gradually."""
    level_before_split = float(load_kw[max(0, split - BASELINE_PERIOD_MINUTES):split].mean())
    just_before = float(load_kw[max(0, split - JUMP_MINUTES):split].mean())
    just_after = float(load_kw[split:split + JUMP_MINUTES].mean())
    return just_after - just_before >= JUMP_FRACTION_OF_STEP * (level_now - level_before_split)


def _start_of_jump(load_kw: np.ndarray, split: int, level_now: float) -> int:
    """The minute a sudden jump started: the first minute clearly above the
    load just before it. Searches only a few minutes either side of ``split``."""
    settled_before = _level_before(load_kw, max(0, split - JUMP_MINUTES))
    threshold = settled_before + JUMP_START_FRACTION_OF_STEP * (level_now - settled_before)
    onset = split
    earliest = split - JUMP_MINUTES
    latest = min(split + JUMP_MINUTES, len(load_kw) - 1)
    while onset > earliest and load_kw[onset - 1] > threshold:
        onset -= 1
    while onset < latest and load_kw[onset] <= threshold:
        onset += 1
    return onset


def _start_of_ramp(load_kw: np.ndarray, split: int, level_now: float) -> int:
    """The minute a gradual rise started. ``split`` usually lands partway up
    the ramp, so step back until the load is back at its earlier level."""
    smoothed = _rolling_mean(load_kw, SMOOTHING_MINUTES)
    onset = split
    # Walk back twice: the first time, the hour before still includes part of
    # the ramp. More than twice overshoots.
    for _ in range(2):
        threshold = _ramp_start_threshold(load_kw, onset, level_now)
        while onset > BASELINE_PERIOD_MINUTES and smoothed[onset - 1] > threshold:
            onset -= 1
    # The smoothed load starts rising a few minutes before the real load does,
    # so step forward to the first minute the real load is above the threshold.
    while onset < split and load_kw[onset] <= threshold:
        onset += 1
    return onset


def _ramp_start_threshold(load_kw: np.ndarray, onset: int, level_now: float) -> float:
    baseline = float(load_kw[max(0, onset - BASELINE_PERIOD_MINUTES):onset].mean())
    return baseline + RAMP_START_FRACTION_OF_STEP * (level_now - baseline)


def _merge_continuing_ramps(total_kw: np.ndarray, rises: list[_Rise], min_step_kw: float) -> list[int]:
    """Turn steps that are really one long, slow rise into a single step.

    A slow rise lasting more than an hour can be found as several steps. A
    later step is joined to the one before it if the load kept rising between
    them. A sudden jump is always kept as its own step."""
    merged = [rise.onset for rise in rises[:1]]
    for rise in rises[1:]:
        continues_ramp = not rise.is_jump and _still_rising_between(total_kw, merged[-1], rise.onset, min_step_kw)
        if not continues_ramp:
            merged.append(rise.onset)
    return merged


def _still_rising_between(total_kw: np.ndarray, earlier: int, later: int, min_step_kw: float) -> bool:
    """True if the load kept rising, by at least half a minimum step, between
    halfway from ``earlier`` to ``later`` and ``later``."""
    midpoint = (earlier + later) // 2
    half_window = SMOOTHING_MINUTES // 2
    level_at_midpoint = float(total_kw[max(0, midpoint - half_window):midpoint + half_window].mean())
    return _level_before(total_kw, later) - level_at_midpoint >= min_step_kw / 2


def _level_before(total_kw: np.ndarray, onset: int) -> float:
    """The average load over the few minutes before ``onset``."""
    return float(total_kw[max(0, onset - CURRENT_PERIOD_MINUTES):onset].mean())


def _level_reached(total_kw: np.ndarray, onset: int, next_onset: int | None) -> float:
    """The average load over the last few minutes before the next step, or
    before now if this is the latest step."""
    end = next_onset if next_onset is not None else len(total_kw)
    return float(total_kw[max(onset, end - CURRENT_PERIOD_MINUTES):end].mean())


def _rolling_mean(values: np.ndarray, width: int) -> np.ndarray:
    """Each value replaced by the average of the ``width`` values around it."""
    window = np.ones(width)
    sums = np.convolve(values, window, mode="same")
    counts = np.convolve(np.ones_like(values), window, mode="same")
    return sums / counts


@dataclass(frozen=True)
class Device:
    device_id: int
    name: str
    device_type: str
    capacity_kw: float


@dataclass(frozen=True)
class _Periods:
    """The minutes compared. The baseline runs from ``baseline_start`` up to
    ``baseline_end``; the current period from ``current_start`` to the end."""
    baseline_start: int
    baseline_end: int
    current_start: int


def analyse(
    device: Device,
    readings: Readings,
    contexts: dict[int, RackContext],
    *,
    lookback_minutes: int,
    downstream_kind: str | None,
    downstream_of: Callable[[RackContext], str | None],
) -> RootCauseAnalysis:
    """Explain the device's load at the end of ``readings``.

    ``readings`` should cover more time than ``lookback_minutes``, ideally 24
    hours, because that history is used to learn each rack's normal range.
    Rises are only looked for in the last ``lookback_minutes``.
    ``downstream_of`` gives the group a rack belongs to: its UPS, PDU or row."""
    readings = trim_to_reported(readings)
    loads_kw = np.nan_to_num(readings.loads_kw)
    total_kw = loads_kw.sum(axis=0)
    min_step_kw = MIN_STEP_FRACTION_OF_CAPACITY * device.capacity_kw
    onsets = find_steps(total_kw, min_step_kw, lookback=lookback_minutes)
    periods = _choose_periods(readings.minutes, onsets, lookback_minutes)

    baseline_kw = loads_kw[:, periods.baseline_start:periods.baseline_end].mean(axis=1)
    current_kw = loads_kw[:, periods.current_start:].mean(axis=1)
    normal_max_kw = _normal_max_per_rack(loads_kw[:, :periods.baseline_end])
    total_change_kw = float((current_kw - baseline_kw).sum())

    racks = _rack_changes(readings, contexts, baseline_kw, current_kw, normal_max_kw, total_change_kw)
    # Without a rise, the device can still be full, so show the biggest loads first.
    sort_by = "change_kw" if onsets else "current_kw"
    racks.sort(key=attrgetter(sort_by), reverse=True)

    context_by_rack = {context.rack_id: context for context in contexts.values()}

    def tenant_of(rack: RackChange) -> str:
        return rack.client_name or "Unassigned"

    def downstream_group_of(rack: RackChange) -> str:
        return downstream_of(context_by_rack[rack.rack_id]) or "Unknown"

    by_tenant = _group(racks, tenant_of, total_change_kw, sort_by)
    by_downstream = _group(racks, downstream_group_of, total_change_kw, sort_by) if downstream_kind else []

    device_baseline_kw = float(baseline_kw.sum())
    device_current_kw = float(current_kw.sum())
    abnormal_change_kw = sum(rack.change_kw for rack in racks if rack.abnormal)
    analysis = RootCauseAnalysis(
        device_id=device.device_id,
        name=device.name,
        device_type=device.device_type,
        capacity_limit_kw=device.capacity_kw,
        analysed_at=readings.time_at(readings.minutes - 1),
        lookback_hours=round(lookback_minutes / 60, 2),
        steps=_load_steps(total_kw, onsets, readings),
        baseline_start=readings.time_at(periods.baseline_start),
        baseline_end=readings.time_at(periods.baseline_end),
        current_start=readings.time_at(periods.current_start),
        baseline_kw=round(device_baseline_kw, 3),
        current_kw=round(device_current_kw, 3),
        change_kw=round(total_change_kw, 3),
        baseline_pct=_percent_of(device_baseline_kw, device.capacity_kw),
        current_pct=_percent_of(device_current_kw, device.capacity_kw),
        abnormal_rack_count=sum(rack.abnormal for rack in racks),
        abnormal_change_kw=round(abnormal_change_kw, 3),
        other_change_kw=round(total_change_kw - abnormal_change_kw, 3),
        summary="",
        downstream_kind=downstream_kind,
        by_tenant=by_tenant,
        by_downstream=by_downstream,
        racks=racks,
    )
    return analysis.model_copy(update={"summary": summarise(analysis)})


def _choose_periods(minutes: int, onsets: list[int], lookback_minutes: int) -> _Periods:
    """Choose the minutes to compare.

    With a rise: the baseline is the hour before the first step, and the
    current period is the last few minutes (or since the latest step, if that
    is shorter). Without a rise: the baseline is the rest of the lookback."""
    current_start = max(0, minutes - CURRENT_PERIOD_MINUTES)
    if onsets:
        current_start = max(current_start, onsets[-1])
        baseline_end = onsets[0]
        baseline_start = max(0, baseline_end - BASELINE_PERIOD_MINUTES)
    else:
        baseline_start = max(0, minutes - lookback_minutes)
        baseline_end = current_start
    baseline_end = max(baseline_end, baseline_start + 1)
    return _Periods(baseline_start, baseline_end, current_start)


def _normal_max_per_rack(history_kw: np.ndarray) -> np.ndarray:
    """The highest load each rack normally reaches (its 99th percentile, after
    smoothing). NaN when there is too little history."""
    if history_kw.shape[1] < SMOOTHING_MINUTES:
        return np.full(len(history_kw), np.nan)
    rolling_means = np.apply_along_axis(_rolling_mean, 1, history_kw, SMOOTHING_MINUTES)
    return np.percentile(rolling_means, NORMAL_RANGE_PERCENTILE, axis=1)


def _rack_changes(
    readings: Readings,
    contexts: dict[int, RackContext],
    baseline_kw: np.ndarray,
    current_kw: np.ndarray,
    normal_max_kw: np.ndarray,
    total_change_kw: float,
) -> list[RackChange]:
    racks = []
    for row, rack_pdu_id in enumerate(readings.rack_pdu_ids):
        context = contexts.get(rack_pdu_id)
        if context is None:
            continue
        racks.append(
            _rack_change(
                context,
                baseline_kw=float(baseline_kw[row]),
                current_kw=float(current_kw[row]),
                normal_max_kw=None if np.isnan(normal_max_kw[row]) else float(normal_max_kw[row]),
                total_change_kw=total_change_kw,
            )
        )
    return racks


def _rack_change(
    context: RackContext,
    *,
    baseline_kw: float,
    current_kw: float,
    normal_max_kw: float | None,
    total_change_kw: float,
) -> RackChange:
    change_kw = current_kw - baseline_kw
    capacity_kw = context.capacity_kw
    return RackChange(
        rack_id=context.rack_id,
        rack_name=context.rack_name,
        client_name=context.client_name,
        suite_name=context.suite_name,
        row=context.row,
        position=context.position,
        pdu_name=context.pdu_name,
        capacity_kw=capacity_kw,
        baseline_kw=round(baseline_kw, 3),
        current_kw=round(current_kw, 3),
        change_kw=round(change_kw, 3),
        share_pct=_share_of_rise(change_kw, total_change_kw),
        current_pct_of_capacity=_percent_of(current_kw, capacity_kw),
        normal_max_kw=None if normal_max_kw is None else round(normal_max_kw, 3),
        abnormal=_is_abnormal(current_kw, change_kw, normal_max_kw, capacity_kw),
    )


def _is_abnormal(current_kw: float, change_kw: float, normal_max_kw: float | None, capacity_kw: float) -> bool:
    """True if the rack is now above its normal range and has gone up, both by
    more than 5% of its rating."""
    if normal_max_kw is None:
        return False
    margin_kw = ABNORMAL_MARGIN_FRACTION_OF_RATING * capacity_kw
    return current_kw > normal_max_kw + margin_kw and change_kw > margin_kw


def _group(
    racks: list[RackChange],
    group_of: Callable[[RackChange], str],
    total_change_kw: float,
    sort_by: str,
) -> list[GroupChange]:
    members_by_group: dict[str, list[RackChange]] = defaultdict(list)
    for rack in racks:
        members_by_group[group_of(rack)].append(rack)
    device_load_kw = sum(rack.current_kw for rack in racks)
    groups = [
        _group_change(name, members, total_change_kw, device_load_kw)
        for name, members in members_by_group.items()
    ]
    return sorted(groups, key=attrgetter(sort_by), reverse=True)


def _group_change(
    name: str, members: list[RackChange], total_change_kw: float, device_load_kw: float
) -> GroupChange:
    baseline_kw = sum(rack.baseline_kw for rack in members)
    current_kw = sum(rack.current_kw for rack in members)
    change_kw = sum(rack.change_kw for rack in members)
    return GroupChange(
        key=name,
        baseline_kw=round(baseline_kw, 3),
        current_kw=round(current_kw, 3),
        change_kw=round(change_kw, 3),
        share_pct=_share_of_rise(change_kw, total_change_kw),
        load_share_pct=round(current_kw / device_load_kw * 100.0, 1) if device_load_kw > 0 else 0.0,
        rack_count=len(members),
        abnormal_rack_count=sum(rack.abnormal for rack in members),
    )


def _load_steps(total_kw: np.ndarray, onsets: list[int], readings: Readings) -> list[LoadStep]:
    steps = []
    for index, onset in enumerate(onsets):
        next_onset = onsets[index + 1] if index + 1 < len(onsets) else None
        rise_kw = _level_reached(total_kw, onset, next_onset) - _level_before(total_kw, onset)
        steps.append(LoadStep(onset=readings.time_at(onset), change_kw=round(rise_kw, 3)))
    return steps


def _share_of_rise(part_kw: float, rise_kw: float) -> float | None:
    """``part_kw`` as a percentage of ``rise_kw``. None when there was no rise."""
    if rise_kw < SMALLEST_RISE_GIVEN_SHARES_KW:
        return None
    return round(part_kw / rise_kw * 100.0, 1)


def _percent_of(load_kw: float, capacity_kw: float) -> float:
    return round(load_kw / capacity_kw * 100.0, 1) if capacity_kw else 0.0


DOMINANT_TENANT_SHARE = 0.8
MAX_NAMED = 2
NOTABLE_OTHER_CHANGE_KW = 1.0
HOT_RACK_PCT = 80.0


def summarise(a: RootCauseAnalysis) -> str:
    """A short plain-text summary of the analysis."""
    if a.steps:
        return " ".join(_rise_sentences(a))
    return " ".join(_no_rise_sentences(a))


def _rise_sentences(a: RootCauseAnalysis) -> list[str]:
    sentences = [_when_and_how_much(a)]
    abnormal = [rack for rack in a.racks if rack.abnormal]
    if not abnormal:
        sentences.append(
            "No rack is outside its normal range: the increase is consistent with routine "
            "variation across the racks beneath this device."
        )
        return sentences
    sentences.append(_abnormal_racks_sentence(a, abnormal))
    other_racks = len(a.racks) - len(abnormal)
    if other_racks and abs(a.other_change_kw) >= NOTABLE_OTHER_CHANGE_KW:
        subject = "The other rack" if other_racks == 1 else f"The other {other_racks} racks"
        sentences.append(f"{subject} changed by {_signed_kw(a.other_change_kw)}.")
    return sentences


def _when_and_how_much(a: RootCauseAnalysis) -> str:
    times = [f"{step.onset:%H:%M}" for step in a.steps]
    if len(times) == 1:
        when = f"from {times[0]} UTC"
    else:
        when = f"in {len(times)} steps, from {_join_with_and(times)} UTC"
    return f"Load increased {_kw(a.change_kw)} ({a.baseline_pct:.0f}% → {a.current_pct:.0f}% of capacity) {when}."


def _abnormal_racks_sentence(a: RootCauseAnalysis, abnormal: list[RackChange]) -> str:
    tenants = sorted({rack.client_name or "Unassigned" for rack in abnormal})
    where = [_dominant_tenant(abnormal) or _names_or_count(tenants, "tenants")]
    if a.device_type in ("msb", "ups"):
        pdus = sorted({rack.pdu_name or "unknown PDU" for rack in abnormal})
        where.append(_names_or_count(pdus, "PDUs"))
    rows = _rows_if_few(abnormal)
    if rows:
        where.append(rows)
    if len(abnormal) == 1:
        subject = "1 rack above its normal range accounts for"
    else:
        subject = f"{len(abnormal)} racks above their normal range account for"
    return f"{subject} {_signed_kw(a.abnormal_change_kw)}: {', '.join(where)}."


def _no_rise_sentences(a: RootCauseAnalysis) -> list[str]:
    """When nothing went up, say what the current load is made of."""
    sentences = [
        f"No significant load increase in the last {a.lookback_hours:g} h.",
        f"Load at {a.analysed_at:%H:%M} UTC: {_kw(a.current_kw)} ({a.current_pct:.0f}% of capacity).",
    ]
    if a.by_tenant:
        shares = ", ".join(f"{group.key} {group.load_share_pct:.0f}%" for group in a.by_tenant)
        sentences.append(f"Current load by tenant: {shares}.")
    if a.downstream_kind and a.by_downstream:
        largest = a.by_downstream[0]
        sentences.append(f"Largest {a.downstream_kind}: {largest.key}, {largest.load_share_pct:.0f}% of the load.")
    hot_racks = [rack for rack in a.racks if rack.current_pct_of_capacity > HOT_RACK_PCT]
    if hot_racks:
        sentences.append(_hot_racks_sentence(hot_racks))
    return sentences


def _hot_racks_sentence(hot_racks: list[RackChange]) -> str:
    if len(hot_racks) == 1:
        subject = f"1 rack is above {HOT_RACK_PCT:.0f}% of its own rating"
    else:
        subject = f"{len(hot_racks)} racks are above {HOT_RACK_PCT:.0f}% of their own rating"
    if len(hot_racks) > MAX_NAMED:
        return f"{subject}."
    names = [rack.rack_name or f"rack {rack.rack_id}" for rack in hot_racks]
    return f"{subject}: {_join_with_and(names)}."


def _dominant_tenant(racks: list[RackChange]) -> str | None:
    """The tenant responsible for at least 80% of the racks' change, if any."""
    change_by_tenant: dict[str, float] = defaultdict(float)
    for rack in racks:
        change_by_tenant[rack.client_name or "Unassigned"] += rack.change_kw
    total_kw = sum(change_by_tenant.values())
    if total_kw <= 0:
        return None
    tenant, tenant_kw = max(change_by_tenant.items(), key=lambda item: item[1])
    return tenant if tenant_kw / total_kw >= DOMINANT_TENANT_SHARE else None


def _rows_if_few(racks: list[RackChange]) -> str | None:
    """The rows the racks are in, such as "Hall B rows AU and AV". None if the
    racks are in more than one hall or more than two rows."""
    rows_by_suite: dict[str, set[str]] = defaultdict(set)
    for rack in racks:
        rows_by_suite[rack.suite_name].add(rack.row)
    if len(rows_by_suite) != 1:
        return None
    (suite, rows), = rows_by_suite.items()
    if len(rows) > MAX_NAMED:
        return None
    return f"{suite} {'row' if len(rows) == 1 else 'rows'} {_join_with_and(sorted(rows))}"


def _names_or_count(names: list[str], plural: str) -> str:
    return _join_with_and(names) if len(names) <= MAX_NAMED else f"{len(names)} {plural}"


def _join_with_and(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _kw(kw: float) -> str:
    return f"{kw:,.1f} kW"


def _signed_kw(kw: float) -> str:
    sign = "+" if kw >= 0 else "−"
    return f"{sign}{abs(kw):,.1f} kW"
