"""Root cause analysis read-model: loads a device's readings and rack context,
and hands them to the pure analysis in ``api.services.root_cause``. Also lists
the devices worth analysing (alerts)."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy.orm import Session

from api.repositories.power_repository import PowerRepository
from api.repositories.rack_repository import RackContext, RackRepository
from api.schemas import DeviceAlert, RootCauseAnalysis
from api.services.rollup_service import RollupService
from api.services.root_cause import Device, analyse, to_readings
from lib.clock import utcnow

HISTORY = timedelta(hours=24)       # sets each rack's normal range
ALERT_TYPES = ("msb", "ups", "pdu")


class RootCauseService:
    def __init__(self, session: Session) -> None:
        self._power = PowerRepository(session)
        self._racks = RackRepository(session)
        self._rollup = RollupService(session)

    def analyse(
        self, device_id: int, *, at: datetime | None = None, lookback_hours: float = 6.0
    ) -> RootCauseAnalysis | None:
        """Explain the device's load at ``at`` (default now): when it rose within
        the preceding ``lookback_hours``, and which racks the rise comes from."""
        device = self._power.get(device_id)
        if device is None:
            return None
        end = at or utcnow()
        lookback = timedelta(hours=lookback_hours)
        start = end - max(HISTORY, lookback)
        tree = self._rollup.tree(device.datacenter_id)
        rack_pdu_ids = sorted(tree.leaves_under(device.id))
        readings = to_readings(
            self._power.readings_by_device(set(rack_pdu_ids), start, end), rack_pdu_ids, start, end
        )
        kind, downstream_of = self._downstream(device.device_type, device.datacenter_id, tree.parent_of())
        return analyse(
            Device(device.id, device.name, device.device_type, device.capacity_limit_kw),
            readings,
            self._racks.contexts(set(rack_pdu_ids)),
            lookback_minutes=int(lookback.total_seconds() // 60),
            downstream_kind=kind,
            downstream_of=downstream_of,
        )

    def _downstream(
        self, device_type: str, datacenter_id: int, parent_of: dict[int, int]
    ) -> tuple[str | None, Callable[[RackContext], str | None]]:
        """What a device's racks are grouped by one level down: the MSB's UPSs, a
        UPS's PDUs, or a PDU's rows. A rack PDU has nothing beneath it."""
        if device_type == "msb":
            names = {d.id: d.name for d in self._power.devices_for_datacenter(datacenter_id)}
            return "UPS", lambda c: names.get(parent_of.get(c.pdu_id)) if c.pdu_id else None
        if device_type == "ups":
            return "PDU", lambda c: c.pdu_name
        if device_type == "pdu":
            return "row", lambda c: f"{c.suite_name} row {c.row}"
        return None, lambda c: None

    def alerts(
        self, datacenter_id: int, *, hours: float = 24.0, threshold_pct: float = 80.0,
        now: datetime | None = None,
    ) -> list[DeviceAlert]:
        """Every MSB, UPS and PDU above ``threshold_pct`` of capacity now or at any
        minute in the last ``hours``: over now first, then by peak."""
        end = now or utcnow()
        devices = [
            d for d in self._power.devices_for_datacenter(datacenter_id) if d.device_type in ALERT_TYPES
        ]
        tree = self._rollup.tree(datacenter_id)
        rows = self._power.load_by_minute_per_feeder(datacenter_id, end - timedelta(hours=hours), end)
        if not rows:
            return []
        start = min(timestamp for _, timestamp, _ in rows)
        minutes = int((max(timestamp for _, timestamp, _ in rows) - start).total_seconds() // 60) + 1
        # Per-minute kW of every device feeding racks directly; everything above sums them.
        direct: dict[int, np.ndarray] = defaultdict(lambda: np.zeros(minutes))
        for feeder_id, timestamp, watts in rows:
            direct[feeder_id][int((timestamp - start).total_seconds() // 60)] = watts / 1000.0
        series: dict[int, np.ndarray] = {}

        def load(device_id: int) -> np.ndarray:
            if device_id not in series:
                total = direct[device_id].copy() if device_id in direct else np.zeros(minutes)
                for child in tree.children.get(device_id, []):
                    if child not in tree.rack_pdu_ids:
                        total += load(child)
                series[device_id] = total
            return series[device_id]

        live = self._rollup.live_loads(datacenter_id, now=now)
        alerts = []
        for device in devices:
            capacity = device.capacity_limit_kw
            if not capacity:
                continue
            kw = load(device.id)
            limit = capacity * threshold_pct / 100.0
            current = live.get(device.id)
            over_now = current is not None and current > limit
            peak = int(np.argmax(kw))
            if not over_now and kw[peak] <= limit:
                continue
            alerts.append(
                DeviceAlert(
                    device_id=device.id,
                    name=device.name,
                    device_type=device.device_type,
                    suite_id=device.suite_id,
                    capacity_limit_kw=capacity,
                    current_kw=round(current, 3) if current is not None else None,
                    current_pct=round(current / capacity * 100.0, 1) if current is not None else None,
                    peak_kw=round(float(kw[peak]), 3),
                    peak_pct=round(float(kw[peak]) / capacity * 100.0, 1),
                    peak_at=start + timedelta(minutes=peak),
                    minutes_over=int((kw > limit).sum()),
                    over_now=over_now,
                )
            )
        alerts.sort(key=lambda a: (not a.over_now, -(a.current_pct or 0.0), -a.peak_pct))
        return alerts
