"""Roll metered rack-PDU load up the power tree.

Only rack PDUs are metered. A PDU's, UPS's or the MSB's load at a given minute is
the sum of that minute's readings across every rack PDU beneath it, so history
is built on one query: the per-minute total across a set of rack PDUs. Live load
sums each rack PDU's latest raw sample the same way.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy.orm import Session

from api.repositories.power_repository import PowerRepository
from api.schemas import DeviceLive, DeviceLoadNow, DeviceSeries, DeviceUtilization, SeriesPoint
from db.models import PowerDevice
from lib.clock import utcnow

EPOCH = datetime(1970, 1, 1)
OVER_FRACTION = 0.8
LIVE_WINDOW = timedelta(seconds=60)  # a rack PDU's latest sample counts if it's this recent


class RollupService:
    def __init__(self, session: Session) -> None:
        self.repo = PowerRepository(session)

    def series(
        self,
        device_id: int,
        *,
        hours: float,
        bucket_minutes: int,
        now: datetime | None = None,
    ) -> DeviceSeries | None:
        """The device's load over the last ``hours``, averaged into buckets."""
        device = self.repo.get(device_id)
        if device is None:
            return None
        end = now or utcnow()
        tree = self._tree(device.datacenter_id, self.repo.devices_for_datacenter(device.datacenter_id))
        minutes = self.repo.load_by_minute(
            tree.leaves_under(device.id), end - timedelta(hours=hours), end
        )
        return DeviceSeries(
            device_id=device.id,
            name=device.name,
            device_type=device.device_type,
            capacity_limit_kw=device.capacity_limit_kw,
            bucket_minutes=bucket_minutes,
            points=_bucket(minutes, bucket_minutes),
        )

    def live(self, device_id: int, *, now: datetime | None = None) -> DeviceLive | None:
        """The device's load now: the latest sample from each rack PDU at or beneath it."""
        device = self.repo.get(device_id)
        if device is None:
            return None
        tree = self._tree(device.datacenter_id, self.repo.devices_for_datacenter(device.datacenter_id))
        latest = self.repo.latest_samples(
            tree.leaves_under(device.id), (now or utcnow()) - LIVE_WINDOW
        )
        cap = device.capacity_limit_kw
        load_kw = sum(watts for _, _, watts in latest) / 1000.0 if latest else None
        return DeviceLive(
            device_id=device.id,
            capacity_limit_kw=cap,
            load_kw=round(load_kw, 3) if load_kw is not None else None,
            utilization_pct=round(load_kw / cap * 100.0, 2) if load_kw is not None and cap else None,
            as_of=min((timestamp for _, timestamp, _ in latest), default=None),
            reporting_devices=len(latest),
        )

    def live_loads(self, datacenter_id: int, *, now: datetime | None = None) -> dict[int, float]:
        """Every device's load now, in kW: the latest sample from each rack PDU at
        or beneath it. Devices with nothing reporting beneath them are left out."""
        devices = self.repo.devices_for_datacenter(datacenter_id)
        tree = self._tree(datacenter_id, devices)
        latest = self.repo.latest_samples(tree.rack_pdu_ids, (now or utcnow()) - LIVE_WINDOW)
        kw = {device_id: watts / 1000.0 for device_id, _, watts in latest}

        def roll_up(device_id: int) -> float | None:
            if device_id in tree.rack_pdu_ids or device_id in kw:
                return kw.get(device_id)
            loads = [load for child in tree.children.get(device_id, []) if (load := roll_up(child)) is not None]
            if loads:
                kw[device_id] = sum(loads)
            return kw.get(device_id)

        for device in devices:
            roll_up(device.id)
        return kw

    def live_utilization(self, datacenter_id: int, *, now: datetime | None = None) -> list[DeviceLoadNow]:
        """The current load of every device, and its percentage of capacity."""
        capacity_kw = {d.id: d.capacity_limit_kw for d in self.repo.devices_for_datacenter(datacenter_id)}
        loads = []
        for device_id, load_kw in self.live_loads(datacenter_id, now=now).items():
            if not capacity_kw.get(device_id):
                continue
            utilization_pct = round(load_kw / capacity_kw[device_id] * 100.0, 2)
            loads.append(DeviceLoadNow(device_id=device_id, load_kw=round(load_kw, 3), utilization_pct=utilization_pct))
        return loads

    def datacenter_utilization(self, datacenter_id: int) -> list[DeviceUtilization]:
        """Peak/mean load and time over 80% of capacity for every device in the
        datacenter across its whole reading history, most utilized first."""
        devices = self.repo.devices_for_datacenter(datacenter_id)
        tree = self._tree(datacenter_id, devices)
        # Rack PDUs in one grouped query; everything above them from its roll-up.
        rack_stats = self.repo.rack_pdu_minute_stats(datacenter_id, OVER_FRACTION)

        series = self._rolled_up_by_minute(tree, [d.id for d in devices])

        summaries = []
        for device in devices:
            cap = device.capacity_limit_kw
            if device.device_type == "rack_pdu":
                peak_w, mean_w, minutes_over = rack_stats.get(device.id, (0.0, 0.0, 0))
            else:
                loads = list(series[device.id].values())
                peak_w = max(loads, default=0.0)
                mean_w = sum(loads) / len(loads) if loads else 0.0
                minutes_over = sum(1 for w in loads if cap and w > OVER_FRACTION * cap * 1000.0)
            summaries.append(_summary(device, peak_w / 1000.0, mean_w / 1000.0, minutes_over))
        summaries.sort(key=lambda u: u.utilization_pct, reverse=True)
        return summaries

    def _rolled_up_by_minute(
        self, tree: PowerTree, device_ids: list[int]
    ) -> dict[int, dict[datetime, float]]:
        """Per-minute watts for every device above the rack PDUs. Only devices that
        feed rack PDUs directly are queried; anything higher sums its children."""
        series: dict[int, dict[datetime, float]] = {}

        def roll_up(device_id: int) -> dict[datetime, float]:
            if device_id not in series:
                children = tree.children.get(device_id, [])
                direct = {c for c in children if c in tree.rack_pdu_ids}
                total: dict[datetime, float] = defaultdict(float)
                for minute, watts in self.repo.load_by_minute(direct):
                    total[minute] += watts
                for child in children:
                    if child not in tree.rack_pdu_ids:
                        for minute, watts in roll_up(child).items():
                            total[minute] += watts
                series[device_id] = total
            return series[device_id]

        for device_id in device_ids:
            if device_id not in tree.rack_pdu_ids:
                roll_up(device_id)
        return series

    def minute_loads(self, datacenter_id: int, start: datetime, end: datetime) -> MinuteLoads | None:
        """The load in kW of every PDU, UPS and MSB for each minute between
        ``start`` and ``end``. PDUs are read from the database; each UPS and the
        MSB is the sum of the devices it feeds. None if there are no readings."""
        rows = self.repo.load_by_minute_per_feeder(datacenter_id, start, end)
        if not rows:
            return None
        feeder_loads = _feeder_minute_loads(rows)
        tree = self.tree(datacenter_id)
        kw_by_device: dict[int, np.ndarray] = {}
        for device in self.repo.devices_for_datacenter(datacenter_id):
            if device.id not in tree.rack_pdu_ids:
                _roll_up_minutes(device.id, tree, feeder_loads, kw_by_device)
        return MinuteLoads(feeder_loads.start, kw_by_device)

    def tree(self, datacenter_id: int) -> PowerTree:
        """Which device feeds which, and which devices are rack PDUs."""
        return self._tree(datacenter_id, self.repo.devices_for_datacenter(datacenter_id))

    def _tree(self, datacenter_id: int, devices: list[PowerDevice]) -> PowerTree:
        children: dict[int, list[int]] = defaultdict(list)
        for conn in self.repo.connections_for_datacenter(datacenter_id):
            children[conn.source_id].append(conn.target_id)
        return PowerTree(children, {d.id for d in devices if d.device_type == "rack_pdu"})


@dataclass(frozen=True)
class MinuteLoads:
    """Load per minute for each device: ``kw[device_id][i]`` is the load in kW
    at ``start`` plus ``i`` minutes."""
    start: datetime
    kw: dict[int, np.ndarray]


@dataclass(frozen=True)
class PowerTree:
    """Which device feeds which in a datacenter, and which devices are rack PDUs."""
    children: dict[int, list[int]]
    rack_pdu_ids: set[int]

    def parent_of(self) -> dict[int, int]:
        parent_by_child = {}
        for parent_id, child_ids in self.children.items():
            for child_id in child_ids:
                parent_by_child[child_id] = parent_id
        return parent_by_child

    def leaves_under(self, device_id: int) -> set[int]:
        """The rack PDUs at or beneath ``device_id``."""
        leaves: set[int] = set()
        stack = [device_id]
        while stack:
            node = stack.pop()
            if node in self.rack_pdu_ids:
                leaves.add(node)
            stack.extend(self.children.get(node, []))
        return leaves


def _feeder_minute_loads(rows: list[tuple[int, datetime, float]]) -> MinuteLoads:
    """Turn (pdu_id, timestamp, watts) rows into one kW array per PDU, with an
    entry for every minute. Minutes with no reading are zero."""
    first = min(timestamp for _, timestamp, _ in rows)
    last = max(timestamp for _, timestamp, _ in rows)
    minutes = _minutes_between(first, last) + 1
    kw_by_feeder: dict[int, np.ndarray] = {}
    for feeder_id, timestamp, watts in rows:
        if feeder_id not in kw_by_feeder:
            kw_by_feeder[feeder_id] = np.zeros(minutes)
        kw_by_feeder[feeder_id][_minutes_between(first, timestamp)] = watts / 1000.0
    return MinuteLoads(first, kw_by_feeder)


def _roll_up_minutes(
    device_id: int, tree: PowerTree, feeder_loads: MinuteLoads, kw_by_device: dict[int, np.ndarray]
) -> np.ndarray:
    """Work out a device's load per minute by adding up the devices it feeds,
    and store it in ``kw_by_device``. Works down the tree first, so each device
    below is added up once."""
    if device_id in kw_by_device:
        return kw_by_device[device_id]
    minutes = len(next(iter(feeder_loads.kw.values())))
    total_kw = feeder_loads.kw[device_id].copy() if device_id in feeder_loads.kw else np.zeros(minutes)
    for child_id in tree.children.get(device_id, []):
        if child_id not in tree.rack_pdu_ids:
            total_kw += _roll_up_minutes(child_id, tree, feeder_loads, kw_by_device)
    kw_by_device[device_id] = total_kw
    return total_kw


def _minutes_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // 60)


def _bucket(minutes: list[tuple[datetime, float]], bucket_minutes: int) -> list[SeriesPoint]:
    """Group per-minute watts into epoch-aligned buckets: mean and peak, in kW."""
    width = timedelta(minutes=bucket_minutes)
    buckets: dict[datetime, list[float]] = defaultdict(list)
    for timestamp, watts in minutes:
        buckets[EPOCH + (timestamp - EPOCH) // width * width].append(watts)
    return [
        SeriesPoint(
            timestamp=start,
            load_kw=round(sum(values) / len(values) / 1000.0, 3),
            peak_kw=round(max(values) / 1000.0, 3),
        )
        for start, values in sorted(buckets.items())
    ]


def _summary(device: PowerDevice, peak_kw: float, mean_kw: float, minutes_over: int) -> DeviceUtilization:
    cap = device.capacity_limit_kw
    return DeviceUtilization(
        device_id=device.id,
        name=device.name,
        device_type=device.device_type,
        capacity_limit_kw=round(cap, 3),
        peak_kw=round(peak_kw, 3),
        mean_kw=round(mean_kw, 3),
        utilization_pct=round(peak_kw / cap * 100.0, 2) if cap else 0.0,
        hours_over_80pct=round(minutes_over / 60.0, 2),
    )
