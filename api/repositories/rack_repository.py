"""Query helpers for racks."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Query, Session, aliased, joinedload

from db.models import Client, PowerConnection, PowerDevice, Rack, Space, Suite


@dataclass(frozen=True)
class RackContext:
    """Where a metered rack sits, who rents it and what feeds it: everything needed
    to group a rack's load by tenant, row or upstream device."""
    rack_pdu_id: int
    rack_id: int
    rack_name: str | None
    client_id: int | None
    client_name: str | None
    suite_name: str
    row: str
    position: int
    capacity_kw: float               # the rack PDU's rating
    pdu_id: int | None               # the PDU feeding the rack's busway
    pdu_name: str | None


class RackRepository:
    """Racks come with their space, rack PDU and client loaded, since every
    summary needs them."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, rack_id: int) -> Rack | None:
        return self._query().filter(Rack.id == rack_id).one_or_none()

    def for_suite(self, suite_id: int) -> list[Rack]:
        return self._query().filter(Rack.suite_id == suite_id).order_by(Rack.id).all()

    def for_client(self, client_id: int) -> list[Rack]:
        return self._query().filter(Rack.client_id == client_id).order_by(Rack.id).all()

    def contexts(self, rack_pdu_ids: set[int]) -> dict[int, RackContext]:
        """The rack occupying each of ``rack_pdu_ids``' spaces, keyed by rack PDU id,
        in one query. Rack PDUs of empty spaces are left out."""
        if not rack_pdu_ids:
            return {}
        rack_pdu, feeder = aliased(PowerDevice), aliased(PowerDevice)
        rows = self.session.execute(
            select(
                rack_pdu.id, Rack.id, Rack.name, Client.id, Client.name, Suite.name,
                Space.row, Space.position, rack_pdu.capacity_limit_kw, feeder.id, feeder.name,
            )
            .select_from(Rack)
            .join(Space, Rack.space_id == Space.id)
            .join(Suite, Space.suite_id == Suite.id)
            .join(rack_pdu, Space.power_device_id == rack_pdu.id)
            .outerjoin(Client, Rack.client_id == Client.id)
            .outerjoin(PowerConnection, PowerConnection.target_id == rack_pdu.id)
            .outerjoin(feeder, PowerConnection.source_id == feeder.id)
            .where(rack_pdu.id.in_(rack_pdu_ids))
        )
        return {row[0]: RackContext(*row) for row in rows}

    def _query(self) -> Query[Rack]:
        return self.session.query(Rack).options(
            joinedload(Rack.space).joinedload(Space.power_device), joinedload(Rack.client)
        )
