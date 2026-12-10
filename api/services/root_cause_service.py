"""Root cause analysis read-model: loads a device's readings and rack context,
and hands them to the pure analysis in ``api.services.root_cause``. Also lists
the devices worth analysing (alerts)."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy.orm import Session

from api.repositories.power_repository import PowerRepository
from api.repositories.rack_repository import RackContext, RackRepository
from api.schemas import DeviceAlert, RootCauseAnalysis
from api.services.rollup_service import MinuteLoads, PowerTree, RollupService
from api.services.root_cause import Device, analyse, to_readings
from db.models import PowerDevice
from lib.clock import utcnow

HISTORY_FOR_NORMAL_RANGES = timedelta(hours=24)
ALERT_DEVICE_TYPES = ("msb", "ups", "pdu")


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
        start = end - max(HISTORY_FOR_NORMAL_RANGES, lookback)
        tree = self._rollup.tree(device.datacenter_id)
        rack_pdu_ids = sorted(tree.leaves_under(device.id))
        readings = to_readings(
            self._power.readings_by_device(set(rack_pdu_ids), start, end), rack_pdu_ids, start, end
        )
        downstream_kind, downstream_of = self._downstream_grouping(device.device_type, device.datacenter_id, tree)
        return analyse(
            Device(device.id, device.name, device.device_type, device.capacity_limit_kw),
            readings,
            self._racks.contexts(set(rack_pdu_ids)),
            lookback_minutes=int(lookback.total_seconds() // 60),
            downstream_kind=downstream_kind,
            downstream_of=downstream_of,
        )

    def _downstream_grouping(
        self, device_type: str, datacenter_id: int, tree: PowerTree
    ) -> tuple[str | None, Callable[[RackContext], str | None]]:
        """What a device's racks are grouped by one level down, and how to name a
        rack's group: the MSB's UPSs, a UPS's PDUs, or a PDU's rows."""
        if device_type == "msb":
            device_names = {d.id: d.name for d in self._power.devices_for_datacenter(datacenter_id)}
            parent_of = tree.parent_of()

            def ups_of(rack: RackContext) -> str | None:
                if rack.pdu_id is None:
                    return None
                return device_names.get(parent_of.get(rack.pdu_id))

            return "UPS", ups_of

        if device_type == "ups":

            def pdu_of(rack: RackContext) -> str | None:
                return rack.pdu_name

            return "PDU", pdu_of

        if device_type == "pdu":

            def row_of(rack: RackContext) -> str | None:
                return f"{rack.suite_name} row {rack.row}"

            return "row", row_of

        def nothing_beneath(rack: RackContext) -> str | None:
            return None

        return None, nothing_beneath

    def alerts(
        self, datacenter_id: int, *, hours: float = 24.0, threshold_pct: float = 80.0,
        now: datetime | None = None,
    ) -> list[DeviceAlert]:
        """Every MSB, UPS and PDU above ``threshold_pct`` of capacity now or at any
        minute in the last ``hours``: over now first, then by peak."""
        end = now or utcnow()
        minute_loads = self._rollup.minute_loads(datacenter_id, end - timedelta(hours=hours), end)
        if minute_loads is None:
            return []
        live_kw = self._rollup.live_loads(datacenter_id, now=now)
        alerts = []
        for device in self._power.devices_for_datacenter(datacenter_id):
            if device.device_type not in ALERT_DEVICE_TYPES or not device.capacity_limit_kw:
                continue
            alert = _alert_for(device, minute_loads, live_kw.get(device.id), threshold_pct)
            if alert is not None:
                alerts.append(alert)
        alerts.sort(key=_most_urgent_first)
        return alerts


def _alert_for(
    device: PowerDevice, minute_loads: MinuteLoads, live_kw: float | None, threshold_pct: float
) -> DeviceAlert | None:
    """An alert if the device is over the threshold now or was at any minute."""
    capacity_kw = device.capacity_limit_kw
    threshold_kw = capacity_kw * threshold_pct / 100.0
    kw_by_minute = minute_loads.kw[device.id]
    peak_minute = int(np.argmax(kw_by_minute))
    peak_kw = float(kw_by_minute[peak_minute])
    over_now = live_kw is not None and live_kw > threshold_kw
    if not over_now and peak_kw <= threshold_kw:
        return None
    return DeviceAlert(
        device_id=device.id,
        name=device.name,
        device_type=device.device_type,
        suite_id=device.suite_id,
        capacity_limit_kw=capacity_kw,
        current_kw=None if live_kw is None else round(live_kw, 3),
        current_pct=None if live_kw is None else round(live_kw / capacity_kw * 100.0, 1),
        peak_kw=round(peak_kw, 3),
        peak_pct=round(peak_kw / capacity_kw * 100.0, 1),
        peak_at=minute_loads.start + timedelta(minutes=peak_minute),
        minutes_over=int((kw_by_minute > threshold_kw).sum()),
        over_now=over_now,
    )


def _most_urgent_first(alert: DeviceAlert) -> tuple[bool, float, float]:
    """Over now before not; then the highest load now; then the highest peak."""
    return (not alert.over_now, -(alert.current_pct or 0.0), -alert.peak_pct)
