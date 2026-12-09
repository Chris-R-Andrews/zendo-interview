"""Floor-plan read-model: the building outline and, for each suite, its outline,
its spaces, the busways feeding them, and the power cabinets on the floor."""
from __future__ import annotations

from collections import defaultdict

from sqlalchemy.orm import Session, joinedload

from api.repositories.power_repository import PowerRepository
from api.repositories.suite_repository import SuiteRepository
from api.schemas import Busway, DatacenterFloor, FloorDevice, FloorSpace, SuiteFloor
from db.models import Datacenter, PowerDevice, Rack, Space, Suite


class FloorService:
    def __init__(self, session: Session) -> None:
        self.session = session
        self._suites = SuiteRepository(session)
        self._power = PowerRepository(session)

    def for_datacenter(self, datacenter_id: int) -> DatacenterFloor | None:
        datacenter = self.session.get(Datacenter, datacenter_id)
        if datacenter is None:
            return None
        return DatacenterFloor(
            datacenter_id=datacenter.id,
            perimeter=datacenter.perimeter,
            suites=[self._suite(suite) for suite in self._suites.for_datacenter(datacenter_id)],
        )

    def _suite(self, suite: Suite) -> SuiteFloor:
        spaces = (
            self.session.query(Space)
            .options(joinedload(Space.rack).joinedload(Rack.client))
            .filter(Space.suite_id == suite.id)
            .order_by(Space.row, Space.position)
            .all()
        )
        feeders = self._power.feeders([space.power_device_id for space in spaces])
        # One busway per row, per feeding PDU.
        busways: dict[tuple[int, str], list[int]] = defaultdict(list)
        for space in spaces:
            if (feeder := feeders.get(space.power_device_id)) is not None:
                busways[(feeder.id, space.row)].append(space.id)
        cabinets = (
            self.session.query(PowerDevice)
            .filter(
                PowerDevice.suite_id == suite.id,
                PowerDevice.x.is_not(None),
                PowerDevice.y.is_not(None),
            )
            .order_by(PowerDevice.name)
            .all()
        )
        cabinet_feeders = self._power.feeders([device.id for device in cabinets])

        return SuiteFloor(
            suite_id=suite.id,
            name=suite.name,
            origin_x=suite.origin_x,
            origin_y=suite.origin_y,
            perimeter=suite.perimeter,
            spaces=[_floor_space(space) for space in spaces],
            busways=[
                Busway(device_id=device_id, row=row, space_ids=space_ids)
                for (device_id, row), space_ids in busways.items()
            ],
            devices=[
                FloorDevice(
                    device_id=device.id,
                    parent_id=feeder.id if (feeder := cabinet_feeders.get(device.id)) else None,
                    name=device.name,
                    device_type=device.device_type,
                    capacity_limit_kw=device.capacity_limit_kw,
                    x=device.x,
                    y=device.y,
                    rotation=device.rotation,
                )
                for device in cabinets
            ],
        )


def _floor_space(space: Space) -> FloorSpace:
    rack = space.rack
    return FloorSpace(
        space_id=space.id,
        row=space.row,
        position=space.position,
        x=space.x,
        y=space.y,
        rotation=space.rotation,
        size=space.size,
        device_id=space.power_device_id,
        rack_id=rack.id if rack else None,
        rack_name=rack.name if rack else None,
        client_name=rack.client.name if rack and rack.client else None,
    )
