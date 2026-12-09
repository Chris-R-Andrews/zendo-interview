"""Pydantic request/response models for the API."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DeviceUtilization(BaseModel):
    """Capacity/utilization summary for a single power device over the full
    reading history. For PDUs and the MSB the load is the roll-up of every
    metered rack PDU beneath the device; for a rack PDU it is its own readings.
    """
    device_id: int
    name: str
    device_type: str
    capacity_limit_kw: float
    peak_kw: float
    mean_kw: float
    utilization_pct: float   # peak_kw / capacity_limit_kw * 100
    hours_over_80pct: float  # time spent above 80% of capacity


class SeriesPoint(BaseModel):
    timestamp: datetime              # start of the bucket, UTC
    load_kw: float                   # mean load over the bucket
    peak_kw: float                   # highest per-minute load in the bucket


class DeviceSeries(BaseModel):
    """A device's load over time. For PDUs and the MSB, each minute is the sum of
    every metered rack PDU beneath the device."""
    device_id: int
    name: str
    device_type: str
    capacity_limit_kw: float
    bucket_minutes: int
    points: list[SeriesPoint]


class DeviceLive(BaseModel):
    """A device's load right now, from the raw 5-second samples. For PDUs, UPSs and
    the MSB, the sum of the latest sample from every rack PDU beneath it."""
    device_id: int
    capacity_limit_kw: float
    load_kw: float | None            # None when nothing beneath it has reported recently
    utilization_pct: float | None    # load_kw / capacity_limit_kw * 100
    as_of: datetime | None           # the oldest of the samples summed, UTC
    reporting_devices: int           # rack PDUs with a recent sample


class RackSummary(BaseModel):
    """A rack plus its current power draw and utilization against its rack PDU."""
    rack_id: int
    name: str | None
    row: str | None                  # the space the rack occupies
    position: int | None
    client_id: int | None
    client_name: str | None
    device_id: int | None            # the rack's metering rack PDU
    capacity_limit_kw: float | None
    latest_load_kw: float | None     # most recent per-minute average, kW
    utilization_pct: float | None    # latest_load_kw / capacity_limit_kw * 100
    # The busway tap-off the rack PDU plugs into.
    rated_amps: float | None
    voltage: float | None
    phases: int | None
    avg_load_kw_24h: float | None    # mean load over the last 24 hours
    avg_utilization_pct_24h: float | None


class ClientUtilization(BaseModel):
    """A client's current draw across all its racks vs its contracted capacity."""
    client_id: int
    client_name: str
    contracted_kw: float
    current_load_kw: float
    utilization_pct: float           # current_load_kw / contracted_kw * 100
    rack_count: int


class FloorSpace(BaseModel):
    """A floor position in a suite, and the rack occupying it (if any)."""
    space_id: int
    row: str
    position: int
    x: float | None
    y: float | None
    rotation: float | None
    size: str
    device_id: int                   # the rack PDU installed at this space
    rack_id: int | None
    rack_name: str | None
    client_name: str | None


class Busway(BaseModel):
    """The busway along one row, fed by a PDU; its spaces' rack PDUs tap into it."""
    device_id: int                   # the feeding PDU
    row: str
    space_ids: list[int]


class FloorDevice(BaseModel):
    """A power device cabinet standing on the suite floor: a UPS or a PDU."""
    device_id: int
    parent_id: int | None            # the device feeding it
    name: str
    device_type: str
    capacity_limit_kw: float
    x: float
    y: float
    rotation: float | None


class SuiteFloor(BaseModel):
    """A suite's floor. Its perimeter and every x/y in it are in the suite's own
    frame, whose origin sits at (origin_x, origin_y) in the datacenter frame."""
    suite_id: int
    name: str
    origin_x: float
    origin_y: float
    perimeter: list[tuple[float, float]] | None
    spaces: list[FloorSpace]
    busways: list[Busway]
    devices: list[FloorDevice]


class DatacenterFloor(BaseModel):
    """The whole building: its outline (datacenter frame) and every suite in it."""
    datacenter_id: int
    perimeter: list[tuple[float, float]] | None
    suites: list[SuiteFloor]


class PowerNode(BaseModel):
    """One upstream device (MSB, UPS or PDU) in the power tree, with its load now."""
    device_id: int
    parent_id: int | None
    name: str
    device_type: str
    suite_id: int | None
    capacity_limit_kw: float
    load_kw: float | None            # live; None when nothing beneath it is reporting
    utilization_pct: float | None    # load_kw / capacity_limit_kw * 100
    over_limit: bool                 # above 80% of capacity


class SuiteInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    datacenter_id: int
    name: str
    sla_capacity_kw: float | None


class SuiteUpdate(BaseModel):
    """Partial update for a suite; unset fields are left unchanged."""
    name: str | None = None
    sla_capacity_kw: float | None = None
