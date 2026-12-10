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


class DeviceLoadNow(BaseModel):
    """One device's load right now, for colouring the floor plan: rack PDUs from
    their latest sample, everything above them rolled up."""
    device_id: int
    load_kw: float
    utilization_pct: float           # load_kw / capacity_limit_kw * 100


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


class RackChange(BaseModel):
    """One rack's share of a device's load change: mean load over the baseline
    period against the current period."""
    rack_id: int
    rack_name: str | None
    client_name: str | None
    suite_name: str
    row: str
    position: int
    pdu_name: str | None             # the PDU feeding the rack
    capacity_kw: float               # the rack PDU's rating
    baseline_kw: float
    current_kw: float
    change_kw: float
    share_pct: float | None          # of the device's change; None when it barely moved
    current_pct_of_capacity: float
    normal_max_kw: float | None      # top of the rack's normal range before the change
    abnormal: bool                   # rose beyond its normal range


class GroupChange(BaseModel):
    """The load change of a group of racks: a tenant, a downstream device or a row."""
    key: str
    baseline_kw: float
    current_kw: float
    change_kw: float
    share_pct: float | None          # of the device's increase; None without one
    load_share_pct: float            # of the device's current load
    rack_count: int
    abnormal_rack_count: int


class LoadStep(BaseModel):
    """A sustained rise in the device's load, from where it began to rise."""
    onset: datetime                  # UTC
    change_kw: float


class RootCauseAnalysis(BaseModel):
    """Why a device's load is where it is: when it rose, and which racks, tenants
    and downstream devices the rise comes from. Rack changes sum exactly to the
    device's change, since only rack PDUs are metered."""
    device_id: int
    name: str
    device_type: str
    capacity_limit_kw: float
    analysed_at: datetime            # end of the current period, UTC
    lookback_hours: float
    steps: list[LoadStep]            # oldest first; empty when no significant rise
    baseline_start: datetime
    baseline_end: datetime
    current_start: datetime
    baseline_kw: float
    current_kw: float
    change_kw: float
    baseline_pct: float
    current_pct: float
    abnormal_rack_count: int
    abnormal_change_kw: float        # the change across racks beyond their normal range
    other_change_kw: float           # ...and across every other rack (routine variation)
    summary: str
    downstream_kind: str | None      # what by_downstream groups by: "UPS", "PDU" or "row"
    by_tenant: list[GroupChange]
    by_downstream: list[GroupChange]
    racks: list[RackChange]          # largest change first


class DeviceAlert(BaseModel):
    """An upstream device (MSB, UPS or PDU) above the alert threshold now, or at
    some point in the window: a candidate for root cause analysis."""
    device_id: int
    name: str
    device_type: str
    suite_id: int | None
    capacity_limit_kw: float
    current_kw: float | None         # live, from the raw samples
    current_pct: float | None
    peak_kw: float                   # highest per-minute load in the window
    peak_pct: float
    peak_at: datetime                # UTC
    minutes_over: int                # minutes above the threshold in the window
    over_now: bool
