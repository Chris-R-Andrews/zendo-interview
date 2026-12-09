"""Query helpers for racks."""
from __future__ import annotations

from sqlalchemy.orm import Query, Session, joinedload

from db.models import Rack, Space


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

    def _query(self) -> Query[Rack]:
        return self.session.query(Rack).options(
            joinedload(Rack.space).joinedload(Space.power_device), joinedload(Rack.client)
        )
