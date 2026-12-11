"""Root cause analysis endpoints: which devices need attention, and why a
device's load is where it is."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from api.deps import DbSession
from api.schemas import DeviceAlert, RootCauseAnalysis
from api.services.root_cause_service import RootCauseService

router = APIRouter(prefix="/api", tags=["root cause"])


@router.get("/datacenters/{datacenter_id}/alerts", response_model=list[DeviceAlert])
def alerts(datacenter_id: int, db: DbSession) -> list[DeviceAlert]:
    """MSBs, UPSs and PDUs above 80% of capacity now or at any time in the last
    24 hours. Devices over now come first."""
    return RootCauseService(db).alerts(datacenter_id)


@router.get("/devices/{device_id}/root-cause", response_model=RootCauseAnalysis)
def root_cause(
    device_id: int,
    db: DbSession,
    at: Annotated[
        datetime | None, Query(description="Analyse the load at this time (UTC); default now")
    ] = None,
    lookback_hours: float = Query(6.0, ge=1.5, le=24),
) -> RootCauseAnalysis:
    """When the device's load rose in the ``lookback_hours`` before ``at``, and
    which racks, tenants and devices below it the rise came from."""
    if at is not None and at.tzinfo is not None:
        at = at.astimezone(timezone.utc).replace(tzinfo=None)  # naive UTC, as stored
    analysis = RootCauseService(db).analyse(device_id, at=at, lookback_hours=lookback_hours)
    if analysis is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return analysis
