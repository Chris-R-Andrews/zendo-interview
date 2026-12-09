"""The load model: what every metered rack draws at a given minute, and the
5-second samples within it.

Loads are a pure function of (device, minute), so any stretch of history can be
regenerated, e.g. after a spike is added, without disturbing anything else.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

EPOCH = datetime(1970, 1, 1)

BASE_LOAD_RANGE = (0.35, 0.55)   # steady draw, as a fraction of the rack's capacity
NOISE_PCT = 0.02                 # minute-to-minute jitter, as a fraction of load
PEAK_HOUR_RANGE = (11.0, 17.0)   # when each rack's daily cycle peaks, UTC
WANDER_MINUTES = (20, 120)       # knot spacing of the fast and slow drift
STEP_MINUTES = 60                # a jumpy rack's batch jobs start and stop on this grid
STEP_ODDS = 0.3                  # chance a job is running in any one slot
SAMPLE_SECONDS = 5               # telemetry cadence within a minute
SAMPLE_NOISE_PCT = 0.03          # spread of a minute's samples around its load
MAX_RISE = 0.3                   # most a spike raises one rack, as a fraction of its capacity


@dataclass(frozen=True, slots=True)
class Profile:
    """How a rack's draw moves around its steady level. Mirrors the behavioural
    clusters of the rack simulator in capacity_optimization (flat / steady,
    daily-seasonal, variable / jumpy). Amplitudes are fractions of steady draw."""

    weight: float    # share of racks with this profile
    daily: float     # peak-to-trough of the daily cycle
    wander: float    # slow random drift, either way
    step: float      # extra draw while a batch job runs


PROFILES = (
    Profile(weight=0.35, daily=0.04, wander=0.03, step=0.0),    # steady
    Profile(weight=0.45, daily=0.25, wander=0.04, step=0.0),    # diurnal
    Profile(weight=0.20, daily=0.10, wander=0.08, step=0.25),   # jumpy
)

@dataclass(frozen=True, slots=True)
class MeteredRack:
    device_id: int
    capacity_kw: float


@dataclass(frozen=True, slots=True)
class Spike:
    """Extra load on a set of rack PDUs, ``kw_by_device`` at full strength. It
    ramps in linearly over ``ramp`` and holds until ``end`` (or forever)."""

    id: int
    target_type: str
    target: str
    kw_by_device: dict[int, float]
    start: datetime
    end: datetime | None
    ramp: timedelta

    @property
    def device_ids(self) -> set[int]:
        return set(self.kw_by_device)

    @property
    def kw(self) -> float:
        return sum(self.kw_by_device.values())

    def level(self, minutes: np.ndarray) -> np.ndarray:
        """How much of the spike is applied at each epoch minute, 0 to 1."""
        start = to_minute(self.start)
        ramp = self.ramp.total_seconds() / 60
        level = np.clip((minutes - start) / ramp, 0.0, 1.0) if ramp else (minutes >= start) * 1.0
        if self.end is not None:
            level = np.where(minutes < to_minute(self.end), level, 0.0)
        return level


def split_by_capacity(kw: float, racks: list[MeteredRack]) -> dict[int, float]:
    """Share ``kw`` across ``racks`` in proportion to their capacity, so every rack
    is pushed to the same fraction of its own limit."""
    total = sum(rack.capacity_kw for rack in racks)
    return {rack.device_id: kw * rack.capacity_kw / total for rack in racks}


def pick_racks(
    racks: list[MeteredRack], kw: float, rng: random.Random, count: int | None = None
) -> list[MeteredRack]:
    """The racks a spike lands on: ``count`` of them at random, or by default as few
    random racks as can take ``kw`` with none rising by more than MAX_RISE of its
    capacity. If even all of them can't, all of them."""
    shuffled = rng.sample(racks, len(racks))
    if count is not None:
        return shuffled[:count]
    picked: list[MeteredRack] = []
    for rack in shuffled:
        picked.append(rack)
        if sum(r.capacity_kw for r in picked) * MAX_RISE >= kw:
            break
    return picked


def to_minute(ts: datetime) -> int:
    return int((ts - EPOCH).total_seconds() // 60)


def from_minute(minute: int) -> datetime:
    return EPOCH + timedelta(minutes=int(minute))


def load_kw(
    racks: list[MeteredRack], minutes: np.ndarray, spikes: list[Spike], seed: int = 0
) -> np.ndarray:
    """A (len(racks), len(minutes)) array of load in kW."""
    ids = np.array([rack.device_id for rack in racks], dtype=np.uint64)[:, None]
    capacity = np.array([rack.capacity_kw for rack in racks])[:, None]
    minutes = np.asarray(minutes)

    # Per-rack constants.
    low, high = BASE_LOAD_RANGE
    base = capacity * (low + (high - low) * _uniform(ids, np.uint64(0), seed))
    weights = np.cumsum([p.weight for p in PROFILES]) / sum(p.weight for p in PROFILES)
    profile = np.searchsorted(weights, _uniform(ids, np.uint64(1), seed))
    daily, wander, step = (
        np.array([getattr(p, field) for p in PROFILES])[profile]
        for field in ("daily", "wander", "step")
    )
    early, late = PEAK_HOUR_RANGE
    peak_minute = 60 * (early + (late - early) * _uniform(ids, np.uint64(2), seed))
    step_offset = (STEP_MINUTES * _uniform(ids, np.uint64(3), seed)).astype(np.int64)

    cycle = daily / 2 * np.cos(2 * np.pi * (minutes - peak_minute) / 1440)
    fast, slow = (_smooth(ids, minutes, knot, 2 + i, seed) for i, knot in enumerate(WANDER_MINUTES))
    drift = wander * (0.4 * fast + 0.6 * slow)
    slot = ((minutes + step_offset) // STEP_MINUTES).astype(np.uint64)
    jobs = step * (_uniform(ids, slot, _stream(seed, 4)) < STEP_ODDS)
    kw = base * (1 + cycle + drift + jobs)

    row_of = {rack.device_id: i for i, rack in enumerate(racks)}
    for spike in spikes:
        level = spike.level(minutes)
        for device_id, extra in spike.kw_by_device.items():
            if device_id in row_of:
                kw[row_of[device_id]] += extra * level

    noise = 1 + NOISE_PCT * (2 * _uniform(ids, minutes.astype(np.uint64), _stream(seed, 1)) - 1)
    return np.maximum(kw * noise, 0.0)


def minute_samples_kw(
    racks: list[MeteredRack], minute: int, spikes: list[Spike], seed: int = 0
) -> np.ndarray:
    """A (len(racks), 60 / SAMPLE_SECONDS) array: each rack's 5-second samples in
    epoch ``minute``. They wobble around, and average exactly to, its load_kw."""
    per_minute = 60 // SAMPLE_SECONDS
    mean = load_kw(racks, np.array([minute]), spikes, seed)
    ids = np.array([rack.device_id for rack in racks], dtype=np.uint64)[:, None]
    slots = (minute * per_minute + np.arange(per_minute)).astype(np.uint64)
    wobble = 2 * _uniform(ids, slots, _stream(seed, 5)) - 1
    return mean * (1 + SAMPLE_NOISE_PCT * (wobble - wobble.mean(axis=1, keepdims=True)))


def _smooth(ids: np.ndarray, minutes: np.ndarray, knot: int, stream: int, seed: int) -> np.ndarray:
    """Smooth random drift in [-1, 1]: a random value every ``knot`` minutes, eased
    between. Stands in for autocorrelated noise while staying a pure function of
    (device, minute)."""
    k, t = np.divmod(minutes, knot)
    left = _uniform(ids, k.astype(np.uint64), _stream(seed, stream))
    right = _uniform(ids, (k + 1).astype(np.uint64), _stream(seed, stream))
    eased = (t / knot) ** 2 * (3 - 2 * t / knot)
    return 2 * (left + (right - left) * eased) - 1


def _stream(seed: int, stream: int) -> int:
    """A separate hash stream per use, so draws keyed by the same (device, value)
    pair don't repeat across uses."""
    return (seed << 8) | stream


def _uniform(a: np.ndarray, b: np.ndarray | np.uint64, seed: int) -> np.ndarray:
    """A deterministic uniform [0, 1) value per (a, b) pair (a splitmix64-style hash)."""
    with np.errstate(over="ignore"):
        x = a * np.uint64(0x9E3779B97F4A7C15) ^ b * np.uint64(0xBF58476D1CE4E5B9) ^ np.uint64(seed)
        x ^= x >> np.uint64(31)
        x *= np.uint64(0x94D049BB133111EB)
        x ^= x >> np.uint64(29)
    return (x >> np.uint64(11)).astype(np.float64) / 2.0**53
