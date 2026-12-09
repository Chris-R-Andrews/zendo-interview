"""Capacity roll-up / utilization endpoints. Routers stay thin: parse, delegate,
return."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from api.deps import DbSession
from api.schemas import DeviceLive, DeviceLoadNow, DeviceSeries, DeviceUtilization, PowerNode
from api.services.power_tree_service import PowerTreeService
from api.services.rollup_service import RollupService

router = APIRouter(prefix="/api", tags=["rollup"])


@router.get(
    "/datacenters/{datacenter_id}/utilization",
    response_model=list[DeviceUtilization],
)
def datacenter_utilization(
    datacenter_id: int, db: DbSession
) -> list[DeviceUtilization]:
    """Per-device peak/mean load and utilization for a datacenter over its whole
    reading history, most utilized first."""
    return RollupService(db).datacenter_utilization(datacenter_id)


@router.get("/datacenters/{datacenter_id}/live-loads", response_model=list[DeviceLoadNow])
def live_loads(datacenter_id: int, db: DbSession) -> list[DeviceLoadNow]:
    """Every device's load now, rack PDUs included, as a share of its capacity:
    for marking racks and cabinets near or over their limit on the floor plan."""
    return RollupService(db).live_utilization(datacenter_id)


@router.get("/datacenters/{datacenter_id}/power-tree", response_model=list[PowerNode])
def power_tree(datacenter_id: int, db: DbSession) -> list[PowerNode]:
    """The MSB, UPSs and PDUs, each with its parent and its load now (flagged when
    over 80% of capacity), for drawing the power path."""
    return PowerTreeService(db).for_datacenter(datacenter_id)


@router.get("/devices/{device_id}/series", response_model=DeviceSeries)
def device_series(
    device_id: int,
    db: DbSession,
    hours: float = Query(24.0, gt=0, le=24 * 7),
    bucket_minutes: int = Query(5, ge=1, le=24 * 60),
) -> DeviceSeries:
    """The device's load over the last ``hours``. PDUs, UPSs and the MSB are rolled
    up from every metered rack PDU beneath them."""
    series = RollupService(db).series(device_id, hours=hours, bucket_minutes=bucket_minutes)
    if series is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return series


@router.get("/devices/{device_id}/live", response_model=DeviceLive)
def device_live(device_id: int, db: DbSession) -> DeviceLive:
    """The device's load right now, from the last minute of raw 5-second samples,
    rolled up through the tree like the series."""
    live = RollupService(db).live(device_id)
    if live is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return live
