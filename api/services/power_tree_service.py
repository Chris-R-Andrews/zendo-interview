"""Power-path read-model: the MSB, the UPSs it feeds, and the PDUs beneath them,
each with its load now."""
from __future__ import annotations

from sqlalchemy.orm import Session

from api.repositories.power_repository import PowerRepository
from api.schemas import PowerNode
from api.services.rollup_service import OVER_FRACTION, RollupService

UPSTREAM_TYPES = ("msb", "ups", "pdu")


class PowerTreeService:
    def __init__(self, session: Session) -> None:
        self._power = PowerRepository(session)
        self._rollup = RollupService(session)

    def for_datacenter(self, datacenter_id: int) -> list[PowerNode]:
        parent_of = {
            conn.target_id: conn.source_id
            for conn in self._power.connections_for_datacenter(datacenter_id)
        }
        loads = self._rollup.live_loads(datacenter_id)
        nodes = []
        for device in self._power.devices_for_datacenter(datacenter_id):
            if device.device_type not in UPSTREAM_TYPES:
                continue
            cap = device.capacity_limit_kw
            load_kw = loads.get(device.id)
            nodes.append(
                PowerNode(
                    device_id=device.id,
                    parent_id=parent_of.get(device.id),
                    name=device.name,
                    device_type=device.device_type,
                    suite_id=device.suite_id,
                    capacity_limit_kw=cap,
                    load_kw=round(load_kw, 3) if load_kw is not None else None,
                    utilization_pct=(
                        round(load_kw / cap * 100.0, 2) if load_kw is not None and cap else None
                    ),
                    over_limit=load_kw is not None and load_kw > OVER_FRACTION * cap,
                )
            )
        return nodes
