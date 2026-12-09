"""Roll metered rack-PDU load up the power tree.

Only rack PDUs are metered. A PDU's, UPS's or the MSB's load at a given minute is
the sum of that minute's readings across every rack PDU beneath it. History
above rack level reads the feeder roll-up (``FeederMinuteLoad``: each PDU's
per-minute total, kept by the readings store), so a device's history is the
per-minute total across the PDUs at or beneath it. Live load sums each rack
PDU's latest raw sample.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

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
        start = end - timedelta(hours=hours)
        if device.id in tree.rack_pdu_ids:
            minutes = self.repo.load_by_minute({device.id}, start, end)
        else:
            minutes = self.repo.feeder_load_by_minute(tree.feeders_under(device.id), start, end)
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
        """Every reporting device's load now and its share of its capacity."""
        capacity = {d.id: d.capacity_limit_kw for d in self.repo.devices_for_datacenter(datacenter_id)}
        return [
            DeviceLoadNow(
                device_id=device_id,
                load_kw=round(kw, 3),
                utilization_pct=round(kw / capacity[device_id] * 100.0, 2),
            )
            for device_id, kw in self.live_loads(datacenter_id, now=now).items()
            if capacity.get(device_id)
        ]

    def datacenter_utilization(self, datacenter_id: int) -> list[DeviceUtilization]:
        """Peak/mean load and time over 80% of capacity for every device in the
        datacenter across its whole reading history, most utilized first."""
        devices = self.repo.devices_for_datacenter(datacenter_id)
        tree = self._tree(datacenter_id, devices)
        # Rack PDUs in one grouped query; everything above them from its roll-up.
        rack_stats = self.repo.rack_pdu_minute_stats(datacenter_id, OVER_FRACTION)

        series = self._rolled_up_by_minute(datacenter_id, tree, [d.id for d in devices])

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
        self, datacenter_id: int, tree: _Tree, device_ids: list[int]
    ) -> dict[int, dict[datetime, float]]:
        """Per-minute watts for every device above the rack PDUs: the feeder
        roll-up for devices that feed rack PDUs directly, in one query; anything
        higher sums its children."""
        direct: dict[int, dict[datetime, float]] = defaultdict(dict)
        for feeder_id, minute, watts in self.repo.feeder_loads(datacenter_id):
            direct[feeder_id][minute] = watts
        series: dict[int, dict[datetime, float]] = {}

        def roll_up(device_id: int) -> dict[datetime, float]:
            if device_id not in series:
                children = tree.children.get(device_id, [])
                total: dict[datetime, float] = defaultdict(float, direct.get(device_id, {}))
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

    def tree(self, datacenter_id: int) -> _Tree:
        """The datacenter's power tree: who feeds whom, and which devices are rack PDUs."""
        return self._tree(datacenter_id, self.repo.devices_for_datacenter(datacenter_id))

    def _tree(self, datacenter_id: int, devices: list[PowerDevice]) -> _Tree:
        children: dict[int, list[int]] = defaultdict(list)
        for conn in self.repo.connections_for_datacenter(datacenter_id):
            children[conn.source_id].append(conn.target_id)
        return _Tree(children, {d.id for d in devices if d.device_type == "rack_pdu"})


@dataclass(frozen=True)
class _Tree:
    children: dict[int, list[int]]
    rack_pdu_ids: set[int]

    def parent_of(self) -> dict[int, int]:
        return {child: parent for parent, children in self.children.items() for child in children}

    def feeders_under(self, device_id: int) -> set[int]:
        """The devices at or beneath ``device_id`` that feed rack PDUs directly:
        the feeder roll-up's rows for it."""
        feeders: set[int] = set()
        stack = [device_id]
        while stack:
            children = self.children.get(current := stack.pop(), [])
            if any(child in self.rack_pdu_ids for child in children):
                feeders.add(current)
            stack.extend(child for child in children if child not in self.rack_pdu_ids)
        return feeders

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
