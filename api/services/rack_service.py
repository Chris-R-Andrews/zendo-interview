"""Rack read-model: assemble a rack's summary (client, capacity, current load)."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session

from api.repositories.power_repository import PowerRepository
from api.repositories.rack_repository import RackRepository
from api.schemas import RackSummary
from db.models import Rack
from lib.clock import utcnow

AVERAGE_WINDOW = timedelta(hours=24)


class RackService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self._racks = RackRepository(session)
        self._power = PowerRepository(session)

    def summary(self, rack_id: int) -> RackSummary | None:
        rack = self._racks.get(rack_id)
        return self._summaries([rack])[0] if rack is not None else None

    def summaries_for_suite(self, suite_id: int) -> list[RackSummary]:
        return self._summaries(self._racks.for_suite(suite_id))

    def summaries_for_client(self, client_id: int) -> list[RackSummary]:
        return self._summaries(self._racks.for_client(client_id))

    def _summaries(self, racks: list[Rack]) -> list[RackSummary]:
        """One batch of readings queries for all of ``racks``, not one per rack."""
        pdu_ids = {rack.rack_pdu.id for rack in racks if rack.rack_pdu is not None}
        latest = self._power.latest_watts(pdu_ids)
        average = self._power.average_watts(pdu_ids, utcnow() - AVERAGE_WINDOW)
        return [_summary(rack, latest, average) for rack in racks]


def _summary(rack: Rack, latest: dict[int, float], average: dict[int, float]) -> RackSummary:
    pdu = rack.rack_pdu
    capacity = pdu.capacity_limit_kw if pdu else None
    load_kw = latest[pdu.id] / 1000.0 if pdu and pdu.id in latest else None
    avg_kw = average[pdu.id] / 1000.0 if pdu and pdu.id in average else None

    def pct(kw: float | None) -> float | None:
        return round(kw / capacity * 100.0, 2) if kw is not None and capacity else None

    return RackSummary(
        rack_id=rack.id,
        name=rack.name,
        row=rack.space.row if rack.space else None,
        position=rack.space.position if rack.space else None,
        client_id=rack.client_id,
        client_name=rack.client.name if rack.client else None,
        device_id=pdu.id if pdu else None,
        capacity_limit_kw=capacity,
        latest_load_kw=round(load_kw, 3) if load_kw is not None else None,
        utilization_pct=pct(load_kw),
        rated_amps=pdu.rated_amps if pdu else None,
        voltage=pdu.voltage if pdu else None,
        phases=pdu.phases if pdu else None,
        avg_load_kw_24h=round(avg_kw, 3) if avg_kw is not None else None,
        avg_utilization_pct_24h=pct(avg_kw),
    )
