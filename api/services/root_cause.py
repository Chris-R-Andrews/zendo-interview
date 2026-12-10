"""Root cause analysis of a device's load: pure functions, no database.

Only rack PDUs are metered, so a device's load is the sum of the racks beneath
it, and so is any change in it. The analysis:

1. **Finds when the load rose** (``find_steps``): the split of the device's
   per-minute total that best separates a lower level before from a higher one
   after, walked back to where a ramp began. Repeated on the stretches before
   and after it, to catch further steps. A rise counts only if it is at least
   ``MIN_STEP_FRACTION`` of the device's capacity; whether it is anything
   beyond routine variation is decided rack by rack (step 3).
2. **Attributes the change to racks**: each rack's mean load over the
   baseline period (before the earliest step) against the current period (the
   last few minutes). The racks' changes add up to the device's change exactly.
3. **Flags abnormal racks**: a rack is abnormal when its current load is above
   the top of its own range before the change (``NORMAL_PERCENTILE`` of its
   rolling means) by a margin. Racks with routine swings (batch jobs, daily
   cycles) stay within their range and are not flagged.
4. **Groups and summarises** by tenant and by downstream device (or row).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from api.repositories.power_repository import ReadingColumns
from api.repositories.rack_repository import RackContext
from api.schemas import GroupChange, LoadStep, RackChange, RootCauseAnalysis

CURRENT_MINUTES = 10        # the current period: the latest minutes, averaged
MIN_AFTER_MINUTES = 2       # a rise is found once this many minutes of readings follow it
BASELINE_MINUTES = 60       # the baseline period: the hour before the earliest step
SMOOTH_MINUTES = 10         # rolling window for walking back ramps and for rack ranges
MIN_STEP_FRACTION = 0.03    # a device rise must be at least this share of its capacity
RAMP_START_FRACTION = 0.05  # a ramp starts where load first exceeds baseline by this share of the step
NORMAL_PERCENTILE = 99      # top of a rack's normal range, over its history before the change
ABNORMAL_MARGIN = 0.05      # ...exceeded by this share of the rack's capacity is abnormal
MAX_STEPS = 3
MIN_SHARE_KW = 0.05         # changes smaller than this get no share


@dataclass(frozen=True)
class Readings:
    """Per-minute load of a device's racks: ``loads_kw[i, t]`` for rack
    ``rack_pdu_ids[i]`` at ``start + t`` minutes; NaN where a reading is missing."""
    start: datetime
    rack_pdu_ids: list[int]
    loads_kw: np.ndarray

    @property
    def minutes(self) -> int:
        return self.loads_kw.shape[1]

    def time(self, index: int) -> datetime:
        return self.start + timedelta(minutes=index)


def to_readings(
    columns: ReadingColumns, rack_pdu_ids: Sequence[int], start: datetime, end: datetime
) -> Readings:
    """Lay out readings as a racks × minutes kW grid covering whole minutes from
    ``start`` to ``end``. Readings of other devices or outside the window are
    ignored."""
    start = start.replace(second=0, microsecond=0)
    minutes = int((end.replace(second=0, microsecond=0) - start).total_seconds() // 60) + 1
    ids = list(rack_pdu_ids)
    grid = np.full((len(ids), minutes), np.nan)
    if not ids or len(columns) == 0:
        return Readings(start, ids, grid)
    # Each reading's row (by device) and column (by minute), all at once.
    id_array = np.asarray(ids, dtype=np.int64)
    order = np.argsort(id_array)
    found = np.clip(np.searchsorted(id_array, columns.device_ids, sorter=order), 0, len(ids) - 1)
    row = order[found]
    column = (columns.timestamps - np.datetime64(start, "us")) // np.timedelta64(1, "m")
    keep = (id_array[row] == columns.device_ids) & (column >= 0) & (column < minutes)
    grid[row[keep], column[keep]] = columns.watts[keep] / 1000.0
    return Readings(start, ids, grid)


def trim_to_reported(readings: Readings) -> Readings:
    """Drop trailing minutes nothing has reported yet (the minute in progress)."""
    reported = np.flatnonzero(~np.all(np.isnan(readings.loads_kw), axis=0))
    if reported.size == 0:
        return readings
    return Readings(readings.start, readings.rack_pdu_ids, readings.loads_kw[:, : reported[-1] + 1])


# ── 1. When did the load rise? ────────────────────────────────────────────────

def find_steps(total_kw: np.ndarray, min_step_kw: float, *, lookback: int | None = None) -> list[int]:
    """Indices where sustained rises began, oldest first (binary segmentation).
    The most significant rise is found first, then each stretch either side of
    it is searched again: before it for an earlier rise, after it for a later one
    measured from the level the first reached."""
    steps: list[int] = []

    def search(lo: int, hi: int) -> None:
        if len(steps) >= MAX_STEPS:
            return
        onset = _latest_rise(total_kw[lo:hi], min_step_kw)
        if onset is None:
            return
        steps.append(lo + onset)
        search(lo, lo + onset)
        search(lo + onset, hi)

    search(0 if lookback is None else max(0, len(total_kw) - lookback), len(total_kw))
    return _merge_ramps(total_kw, sorted(steps), min_step_kw)


def _merge_ramps(total_kw: np.ndarray, onsets: list[int], min_step_kw: float) -> list[int]:
    """Join consecutive steps with no plateau between them. A ramp longer than
    the baseline hour is otherwise found as several steps, since each split must
    have a settled hour before it. If load is still climbing through the second
    half of the gap, by half a minimum step, it is one continuing rise, reported
    from where it began. A step that levels off is flat there."""
    merged = onsets[:1]
    for onset in onsets[1:]:
        mid = (merged[-1] + onset) // 2
        mid_level = float(total_kw[max(0, mid - SMOOTH_MINUTES // 2):mid + SMOOTH_MINUTES // 2].mean())
        if _level_before(total_kw, onset) - mid_level >= min_step_kw / 2:
            continue  # still rising into this onset: the same ramp
        merged.append(onset)
    return merged


def _latest_rise(x: np.ndarray, min_step_kw: float) -> int | None:
    """The onset of the most significant rise in ``x`` that is still in effect at
    its end, or None if no rise reaches ``min_step_kw``."""
    n = len(x)
    if n < BASELINE_MINUTES + MIN_AFTER_MINUTES:
        return None
    # The single split that best separates a lower "before" from a higher
    # "after" (a CUSUM-style change point: mean difference, weighted so splits
    # near the ends need stronger evidence).
    cumulative = np.concatenate(([0.0], np.cumsum(x)))
    # Splits leave a full baseline period before them, so a step is measured
    # from a settled level. They may fall as late as MIN_AFTER_MINUTES before
    # the end: a device that went red minutes ago is when an operator looks.
    k = np.arange(BASELINE_MINUTES, n - MIN_AFTER_MINUTES + 1)
    before = cumulative[k] / k
    after = (cumulative[n] - cumulative[k]) / (n - k)
    score = (after - before) * np.sqrt(k * (n - k) / n)
    if score.max() <= 0:
        return None
    split = int(k[np.argmax(score)])

    # The level now: the current period, or since the split if that's shorter.
    current = float(x[max(split, n - CURRENT_MINUTES):].mean())
    # A ramp splits midway: walk back to where it began, then re-measure the
    # level before it. Twice, since the first baseline includes some of the ramp.
    # (Tested 2026-12-10: one pass splits a 60-minute ramp into two steps;
    # repeating until the onset stops moving places a 3-hour ramp later.)
    smooth = _rolling_mean(x, SMOOTH_MINUTES)
    onset = split
    for _ in range(2):
        baseline = float(x[max(0, onset - BASELINE_MINUTES):onset].mean())
        threshold = baseline + RAMP_START_FRACTION * (current - baseline)
        while onset > BASELINE_MINUTES and smooth[onset - 1] > threshold:
            onset -= 1
    # The centred mean starts rising half a window early on a sharp step: move
    # forward to the first minute that is itself above the threshold. (Without
    # this, every sharp step is placed about 5 minutes early.)
    while onset < split and x[onset] <= threshold:
        onset += 1
    # The rise is measured from the level just before the onset, not the hour's
    # mean: at the end of a ramp the hour is still climbing, so its mean would
    # make the plateau look like a further step.
    if current - _level_before(x, onset) < min_step_kw:
        return None
    return onset


def _rolling_mean(x: np.ndarray, width: int) -> np.ndarray:
    """Centred rolling mean, the same length as ``x`` (shorter windows at the ends)."""
    kernel = np.ones(width)
    sums = np.convolve(x, kernel, mode="same")
    counts = np.convolve(np.ones_like(x), kernel, mode="same")
    return sums / counts


# ── 2–4. Attribute, flag, group, summarise ────────────────────────────────────

@dataclass(frozen=True)
class Device:
    device_id: int
    name: str
    device_type: str
    capacity_kw: float


def analyse(
    device: Device,
    readings: Readings,
    contexts: dict[int, RackContext],
    *,
    lookback_minutes: int,
    downstream_kind: str | None,
    downstream_of: Callable[[RackContext], str | None],
) -> RootCauseAnalysis:
    """Explain ``device``'s load at the end of ``readings``.

    ``readings`` should reach back well before ``lookback_minutes`` (24 hours is
    ideal): the extra history sets each rack's normal range. Rises are searched
    for in the last ``lookback_minutes`` only. ``downstream_of`` names the
    downstream group (a UPS, PDU or row) of a rack."""
    readings = trim_to_reported(readings)
    loads = np.nan_to_num(readings.loads_kw)  # a missing reading counts as no load
    total = loads.sum(axis=0)
    n = readings.minutes
    current_start = max(0, n - CURRENT_MINUTES)

    step_onsets = find_steps(total, MIN_STEP_FRACTION * device.capacity_kw, lookback=lookback_minutes)
    if step_onsets:
        # A rise younger than the current period is measured from its onset,
        # so the minutes before it don't dilute it.
        current_start = max(current_start, step_onsets[-1])
        baseline_end = step_onsets[0]
        baseline_start = max(0, baseline_end - BASELINE_MINUTES)
    else:
        # No rise: compare against the whole lookback window.
        baseline_start = max(0, n - lookback_minutes)
        baseline_end = current_start
    baseline_end = max(baseline_end, baseline_start + 1)

    baseline = loads[:, baseline_start:baseline_end].mean(axis=1)
    current = loads[:, current_start:].mean(axis=1)
    change = current - baseline
    total_change = float(change.sum())

    # Each rack's normal range: its rolling means before the change began.
    history = loads[:, :baseline_end]
    normal_max = (
        np.percentile(np.apply_along_axis(_rolling_mean, 1, history, SMOOTH_MINUTES), NORMAL_PERCENTILE, axis=1)
        if history.shape[1] >= SMOOTH_MINUTES else np.full(len(loads), np.nan)
    )

    racks: list[RackChange] = []
    for i, rack_pdu_id in enumerate(readings.rack_pdu_ids):
        context = contexts.get(rack_pdu_id)
        if context is None:
            continue  # an empty space: unmetered
        capacity = context.capacity_kw
        abnormal = bool(
            not np.isnan(normal_max[i])
            and current[i] > normal_max[i] + ABNORMAL_MARGIN * capacity
            and change[i] > ABNORMAL_MARGIN * capacity
        )
        racks.append(
            RackChange(
                rack_id=context.rack_id,
                rack_name=context.rack_name,
                client_name=context.client_name,
                suite_name=context.suite_name,
                row=context.row,
                position=context.position,
                pdu_name=context.pdu_name,
                capacity_kw=capacity,
                baseline_kw=round(float(baseline[i]), 3),
                current_kw=round(float(current[i]), 3),
                change_kw=round(float(change[i]), 3),
                share_pct=_share(float(change[i]), total_change),
                current_pct_of_capacity=round(float(current[i]) / capacity * 100.0, 1) if capacity else 0.0,
                normal_max_kw=None if np.isnan(normal_max[i]) else round(float(normal_max[i]), 3),
                abnormal=abnormal,
            )
        )
    # With a rise, what changed most comes first; without one, what holds the
    # most load: a device can be full without anything having changed.
    order = (lambda r: r.change_kw) if step_onsets else (lambda r: r.current_kw)
    racks.sort(key=order, reverse=True)

    contexts_by_rack = {c.rack_id: c for c in contexts.values()}
    by_tenant = _group(racks, lambda r: r.client_name or "Unassigned", total_change, order)
    by_downstream = (
        _group(racks, lambda r: downstream_of(contexts_by_rack[r.rack_id]) or "Unknown", total_change, order)
        if downstream_kind else []
    )
    abnormal_change = sum(r.change_kw for r in racks if r.abnormal)

    steps = [
        LoadStep(
            onset=readings.time(onset),
            change_kw=round(_level_after(total, onset, next_onset) - _level_before(total, onset), 3),
        )
        for onset, next_onset in zip(step_onsets, [*step_onsets[1:], None])
    ]
    capacity = device.capacity_kw
    baseline_kw, current_kw = float(baseline.sum()), float(current.sum())
    analysis = RootCauseAnalysis(
        device_id=device.device_id,
        name=device.name,
        device_type=device.device_type,
        capacity_limit_kw=capacity,
        analysed_at=readings.time(n - 1),
        lookback_hours=round(lookback_minutes / 60, 2),
        steps=steps,
        baseline_start=readings.time(baseline_start),
        baseline_end=readings.time(baseline_end),
        current_start=readings.time(current_start),
        baseline_kw=round(baseline_kw, 3),
        current_kw=round(current_kw, 3),
        change_kw=round(total_change, 3),
        baseline_pct=round(baseline_kw / capacity * 100.0, 1) if capacity else 0.0,
        current_pct=round(current_kw / capacity * 100.0, 1) if capacity else 0.0,
        abnormal_rack_count=sum(r.abnormal for r in racks),
        abnormal_change_kw=round(abnormal_change, 3),
        other_change_kw=round(total_change - abnormal_change, 3),
        summary="",
        downstream_kind=downstream_kind,
        by_tenant=by_tenant,
        by_downstream=by_downstream,
        racks=racks,
    )
    return analysis.model_copy(update={"summary": summarise(analysis)})


def _level_before(total: np.ndarray, onset: int) -> float:
    """The settled level a step rose from: the minutes just before its onset."""
    return float(total[max(0, onset - CURRENT_MINUTES):onset].mean())


def _level_after(total: np.ndarray, onset: int, next_onset: int | None) -> float:
    """The level a step reached: just before the next step, or now."""
    end = next_onset if next_onset is not None else len(total)
    return float(total[max(onset, end - CURRENT_MINUTES):end].mean())


def _share(part: float, whole: float) -> float | None:
    """``part`` as a percentage of a rise ``whole``; None when there was no rise."""
    if whole < MIN_SHARE_KW:
        return None
    return round(part / whole * 100.0, 1)


def _group(
    racks: list[RackChange],
    key: Callable[[RackChange], str],
    total_change: float,
    order: Callable[[GroupChange], float],
) -> list[GroupChange]:
    groups: dict[str, list[RackChange]] = defaultdict(list)
    for rack in racks:
        groups[key(rack)].append(rack)
    total_load = sum(r.current_kw for r in racks)
    summaries = [
        GroupChange(
            key=name,
            baseline_kw=round(sum(r.baseline_kw for r in members), 3),
            current_kw=round(sum(r.current_kw for r in members), 3),
            change_kw=round(sum(r.change_kw for r in members), 3),
            share_pct=_share(sum(r.change_kw for r in members), total_change),
            load_share_pct=round(sum(r.current_kw for r in members) / total_load * 100.0, 1) if total_load > 0 else 0.0,
            rack_count=len(members),
            abnormal_rack_count=sum(r.abnormal for r in members),
        )
        for name, members in groups.items()
    ]
    return sorted(summaries, key=order, reverse=True)


# ── The summary statement ─────────────────────────────────────────────────────

DOMINANT_SHARE = 0.8  # a tenant is named when it holds this much of the abnormal racks' change
MAX_NAMED = 2         # name up to this many PDUs or rows; count beyond it
NOTABLE_OTHER_KW = 1.0  # mention the other racks' change from this size
HOT_RACK_PCT = 80.0     # without a rise, name racks above this share of their own rating


def summarise(a: RootCauseAnalysis) -> str:
    """Two or three sentences in operational language: what changed and when,
    which racks it is attributable to, and what the remaining racks did."""
    if not a.steps:
        return " ".join([
            f"No significant load increase in the last {a.lookback_hours:g} h.",
            f"Load at {a.analysed_at:%H:%M} UTC: {_kw(a.current_kw)} ({a.current_pct:.0f}% of capacity).",
            *_composition(a),
        ])
    times = [f"{s.onset:%H:%M}" for s in a.steps]
    when = f"from {times[0]} UTC" if len(times) == 1 else f"in {len(times)} steps, from {_and(times)} UTC"
    sentences = [
        f"Load increased {_kw(a.change_kw)} ({a.baseline_pct:.0f}% → {a.current_pct:.0f}% of capacity) {when}."
    ]
    abnormal = [r for r in a.racks if r.abnormal]
    if not abnormal:
        sentences.append(
            "No rack is outside its normal range: the increase is consistent with routine "
            "variation across the racks beneath this device."
        )
        return " ".join(sentences)

    tenants = sorted({r.client_name or "Unassigned" for r in abnormal})
    where = [_dominant(abnormal) or _named_or_counted(tenants, "tenants")]
    if a.device_type in ("msb", "ups"):
        where.append(_named_or_counted(sorted({r.pdu_name or "unknown PDU" for r in abnormal}), "PDUs"))
    rows = _rows(abnormal)
    if rows:
        where.append(rows)
    subject = "1 rack above its normal range accounts for" if len(abnormal) == 1 else (
        f"{len(abnormal)} racks above their normal range account for"
    )
    sentences.append(f"{subject} {_signed_kw(a.abnormal_change_kw)}: {', '.join(where)}.")
    others = len(a.racks) - len(abnormal)
    if others and abs(a.other_change_kw) >= NOTABLE_OTHER_KW:
        other = "The other rack" if others == 1 else f"The other {others} racks"
        sentences.append(f"{other} changed by {_signed_kw(a.other_change_kw)}.")
    return " ".join(sentences)


def _composition(a: RootCauseAnalysis) -> list[str]:
    """Without a rise, what the load is made of: its share by tenant, the largest
    downstream group, and racks close to their own rating."""
    sentences = []
    if a.by_tenant:
        shares = ", ".join(f"{g.key} {g.load_share_pct:.0f}%" for g in a.by_tenant)
        sentences.append(f"Current load by tenant: {shares}.")
    if a.downstream_kind and a.by_downstream:
        largest = a.by_downstream[0]
        sentences.append(f"Largest {a.downstream_kind}: {largest.key}, {largest.load_share_pct:.0f}% of the load.")
    hot = [r for r in a.racks if r.current_pct_of_capacity > HOT_RACK_PCT]
    if hot:
        names = _named_or_counted([r.rack_name or f"rack {r.rack_id}" for r in hot], "racks")
        subject = "1 rack is above 80% of its own rating" if len(hot) == 1 else (
            f"{len(hot)} racks are above 80% of their own rating"
        )
        sentences.append(f"{subject}: {names}." if len(hot) <= MAX_NAMED else f"{subject}.")
    return sentences


def _dominant(racks: list[RackChange]) -> str | None:
    """The tenant holding at least DOMINANT_SHARE of the racks' change, if any."""
    totals: dict[str, float] = defaultdict(float)
    for rack in racks:
        totals[rack.client_name or "Unassigned"] += rack.change_kw
    whole = sum(totals.values())
    if whole <= 0:
        return None
    name, kw = max(totals.items(), key=lambda item: item[1])
    return name if kw / whole >= DOMINANT_SHARE else None


def _rows(racks: list[RackChange]) -> str | None:
    """'Hall B row AU', 'Hall B rows AU and AV', or None beyond MAX_NAMED rows."""
    by_suite: dict[str, set[str]] = defaultdict(set)
    for rack in racks:
        by_suite[rack.suite_name].add(rack.row)
    if len(by_suite) != 1:
        return None
    (suite, rows), = by_suite.items()
    if len(rows) > MAX_NAMED:
        return None
    return f"{suite} {'row' if len(rows) == 1 else 'rows'} {_and(sorted(rows))}"


def _named_or_counted(names: list[str], plural: str) -> str:
    return _and(names) if len(names) <= MAX_NAMED else f"{len(names)} {plural}"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _count(racks: list[RackChange], key: Callable[[RackChange], object]) -> int:
    return len({key(r) for r in racks})


def _kw(kw: float) -> str:
    return f"{kw:,.1f} kW"


def _signed_kw(kw: float) -> str:
    return f"{'+' if kw >= 0 else '−'}{abs(kw):,.1f} kW"
