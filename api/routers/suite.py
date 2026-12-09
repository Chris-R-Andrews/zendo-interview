"""Suite endpoints: list, read and update suite info, and the datacenter floor plan."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.deps import DbSession
from api.schemas import DatacenterFloor, SuiteInfo, SuiteUpdate
from api.services.floor_service import FloorService
from api.services.suite_service import SuiteService

router = APIRouter(prefix="/api", tags=["suites"])


@router.get("/datacenters/{datacenter_id}/suites", response_model=list[SuiteInfo])
def suites_for_datacenter(datacenter_id: int, db: DbSession) -> list[SuiteInfo]:
    return SuiteService(db).for_datacenter(datacenter_id)


@router.get("/suites/{suite_id}", response_model=SuiteInfo)
def get_suite(suite_id: int, db: DbSession) -> SuiteInfo:
    suite = SuiteService(db).get(suite_id)
    if suite is None:
        raise HTTPException(status_code=404, detail="Suite not found")
    return suite


@router.patch("/suites/{suite_id}", response_model=SuiteInfo)
def update_suite(
    suite_id: int, payload: SuiteUpdate, db: DbSession
) -> SuiteInfo:
    suite = SuiteService(db).update(suite_id, **payload.model_dump())
    if suite is None:
        raise HTTPException(status_code=404, detail="Suite not found")
    return suite


@router.get("/datacenters/{datacenter_id}/floor", response_model=DatacenterFloor)
def datacenter_floor(datacenter_id: int, db: DbSession) -> DatacenterFloor:
    """The building outline and every suite in it: its outline and position in the
    building, every space and its occupant, and the busways feeding them."""
    floor = FloorService(db).for_datacenter(datacenter_id)
    if floor is None:
        raise HTTPException(status_code=404, detail="Datacenter not found")
    return floor
