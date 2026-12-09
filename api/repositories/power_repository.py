"""Query helpers for the power hierarchy.

Repositories wrap SQLAlchemy queries per aggregate; services compose them. Keep
HTTP concerns out of here and query concerns out of services.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from db.models import FeederMinuteLoad, PowerConnection, PowerDevice, PowerReading, PowerSample


@dataclass(frozen=True)
class ReadingColumns:
    """Per-minute readings as parallel arrays, one entry per reading. A day of a
    whole site is 1.44 M readings: as arrays they lay out into a grid in
    milliseconds, where a Python tuple per reading took seconds."""
    device_ids: np.ndarray  # int64
    timestamps: np.ndarray  # datetime64[us], naive UTC
    watts: np.ndarray  # float64

    def __len__(self) -> int:
        return len(self.device_ids)

    @classmethod
    def from_rows(cls, rows: Iterable[tuple[int, datetime, float]]) -> ReadingColumns:
        """From (device_id, timestamp, watts) tuples."""
        rows = list(rows)
        return cls(
            np.array([r[0] for r in rows], dtype=np.int64),
            np.array([r[1] for r in rows], dtype="datetime64[us]"),
            np.array([r[2] for r in rows], dtype=np.float64),
        )


class PowerRepository:
    PER_DEVICE_LOOKUP_MAX = 200

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, device_id: int) -> PowerDevice | None:
        return self.session.get(PowerDevice, device_id)

    def latest_watts(self, device_ids: set[int]) -> dict[int, float]:
        """Each device's most recent per-minute reading, in watts."""
        if not device_ids:
            return {}
        latest = (
            select(PowerReading.device_id, func.max(PowerReading.timestamp).label("timestamp"))
            .where(PowerReading.device_id.in_(device_ids))
            .group_by(PowerReading.device_id)
            .subquery()
        )
        rows = self.session.execute(
            select(PowerReading.device_id, PowerReading.watts).join(
                latest,
                (PowerReading.device_id == latest.c.device_id)
                & (PowerReading.timestamp == latest.c.timestamp),
            )
        )
        return {device_id: watts for device_id, watts in rows}

    def average_watts(self, device_ids: set[int], since: datetime) -> dict[int, float]:
        """Each device's mean per-minute reading since ``since``, in watts."""
        if not device_ids:
            return {}
        rows = self.session.execute(
            select(PowerReading.device_id, func.avg(PowerReading.watts))
            .where(PowerReading.device_id.in_(device_ids), PowerReading.timestamp >= since)
            .group_by(PowerReading.device_id)
        )
        return {device_id: watts for device_id, watts in rows}

    def feeders(self, device_ids: list[int]) -> dict[int, PowerDevice]:
        """The upstream device feeding each of ``device_ids``."""
        rows = self.session.execute(
            select(PowerConnection.target_id, PowerDevice)
            .join(PowerDevice, PowerDevice.id == PowerConnection.source_id)
            .where(PowerConnection.target_id.in_(device_ids))
        )
        return {target_id: source for target_id, source in rows}

    def devices_for_datacenter(self, datacenter_id: int) -> list[PowerDevice]:
        return (
            self.session.query(PowerDevice)
            .filter(PowerDevice.datacenter_id == datacenter_id)
            .all()
        )

    def connections_for_datacenter(self, datacenter_id: int) -> list[PowerConnection]:
        return (
            self.session.query(PowerConnection)
            .join(PowerDevice, PowerConnection.source_id == PowerDevice.id)
            .filter(PowerDevice.datacenter_id == datacenter_id)
            .all()
        )

    def load_by_minute(
        self, device_ids: set[int], start: datetime | None = None, end: datetime | None = None
    ) -> list[tuple[datetime, float]]:
        """Total watts across ``device_ids`` for each minute in [start, end]."""
        if not device_ids:
            return []
        # A handful of devices is fastest through the per-device index. Across
        # many, disable it (``+ 0``) so the timestamp index is scanned in order.
        device = PowerReading.device_id if len(device_ids) <= self.PER_DEVICE_LOOKUP_MAX else (
            PowerReading.device_id + 0
        )
        query = select(PowerReading.timestamp, func.sum(PowerReading.watts)).where(
            device.in_(device_ids)
        )
        if start is not None:
            query = query.where(PowerReading.timestamp >= start)
        if end is not None:
            query = query.where(PowerReading.timestamp <= end)
        rows = self.session.execute(query.group_by(PowerReading.timestamp).order_by(PowerReading.timestamp))
        return [(timestamp, watts) for timestamp, watts in rows]

    def readings_by_device(self, device_ids: set[int], start: datetime, end: datetime) -> ReadingColumns:
        """Every per-minute reading of ``device_ids`` in [start, end], in no
        particular order. Unlike ``load_by_minute`` it keeps devices apart, so a
        change can be traced to individual racks.

        Read through the driver's cursor rather than SQLAlchemy: for the MSB that's
        1.44 M rows, and building a SQLAlchemy row and parsing a timestamp string
        into a ``datetime`` for each took 1.6 s of a 2.7 s analysis. numpy parses
        the timestamps (stored as ISO text in SQLite) in one pass instead."""
        if not device_ids:
            return ReadingColumns.from_rows([])
        # Same index choice as ``load_by_minute``: per device for a handful, the
        # timestamp index across many.
        device = "device_id" if len(device_ids) <= self.PER_DEVICE_LOOKUP_MAX else "device_id + 0"
        placeholders = ", ".join("?" * len(device_ids))
        # The column's own formatting, so the bounds compare like the stored text.
        dialect = self.session.get_bind().dialect
        stored = PowerReading.timestamp.type.dialect_impl(dialect).bind_processor(dialect)
        cursor = self.session.connection().connection.cursor()
        try:
            cursor.execute(
                "SELECT device_id, timestamp, watts FROM power_readings"
                f" WHERE {device} IN ({placeholders}) AND timestamp >= ? AND timestamp <= ?",
                [*device_ids, stored(start), stored(end)],
            )
            rows = cursor.fetchall()
        finally:
            cursor.close()
        if not rows:
            return ReadingColumns.from_rows([])
        ids, timestamps, watts = zip(*rows, strict=True)
        return ReadingColumns(
            np.fromiter(ids, dtype=np.int64, count=len(ids)),
            np.array(timestamps, dtype="datetime64[us]"),
            np.fromiter(watts, dtype=np.float64, count=len(watts)),
        )

    def feeder_load_by_minute(
        self, feeder_ids: set[int], start: datetime | None = None, end: datetime | None = None
    ) -> list[tuple[datetime, float]]:
        """Total watts across ``feeder_ids`` for each minute in [start, end], from
        the feeder roll-up: the same totals as ``load_by_minute`` over every rack
        PDU they feed, from one row per feeder per minute."""
        if not feeder_ids:
            return []
        query = select(FeederMinuteLoad.timestamp, func.sum(FeederMinuteLoad.watts)).where(
            FeederMinuteLoad.device_id.in_(feeder_ids)
        )
        if start is not None:
            query = query.where(FeederMinuteLoad.timestamp >= start)
        if end is not None:
            query = query.where(FeederMinuteLoad.timestamp <= end)
        rows = self.session.execute(query.group_by(FeederMinuteLoad.timestamp).order_by(FeederMinuteLoad.timestamp))
        return [(timestamp, watts) for timestamp, watts in rows]

    def feeder_loads(
        self, datacenter_id: int, start: datetime | None = None, end: datetime | None = None
    ) -> list[tuple[int, datetime, float]]:
        """Every feeder's (PDU's) watts per minute in [start, end], from the feeder
        roll-up: (feeder_id, timestamp, watts). Devices above them sum these."""
        query = (
            select(FeederMinuteLoad.device_id, FeederMinuteLoad.timestamp, FeederMinuteLoad.watts)
            .join(PowerDevice, PowerDevice.id == FeederMinuteLoad.device_id)
            .where(PowerDevice.datacenter_id == datacenter_id)
        )
        if start is not None:
            query = query.where(FeederMinuteLoad.timestamp >= start)
        if end is not None:
            query = query.where(FeederMinuteLoad.timestamp <= end)
        return [(feeder_id, timestamp, watts) for feeder_id, timestamp, watts in self.session.execute(query)]

    def latest_samples(
        self, device_ids: set[int], since: datetime
    ) -> list[tuple[int, datetime, float]]:
        """Each device's most recent raw sample with a value, if it's at or after
        ``since``: (device_id, timestamp, watts)."""
        if not device_ids:
            return []
        ranked = (
            select(
                PowerSample.device_id,
                PowerSample.timestamp,
                PowerSample.watts,
                func.row_number()
                .over(partition_by=PowerSample.device_id, order_by=PowerSample.timestamp.desc())
                .label("rank"),
            )
            .where(
                PowerSample.device_id.in_(device_ids),
                PowerSample.timestamp >= since,
                PowerSample.watts.is_not(None),
            )
            .subquery()
        )
        rows = self.session.execute(
            select(ranked.c.device_id, ranked.c.timestamp, ranked.c.watts).where(ranked.c.rank == 1)
        )
        return [(device_id, timestamp, watts) for device_id, timestamp, watts in rows]

    def rack_pdu_minute_stats(
        self, datacenter_id: int, over_fraction: float
    ) -> dict[int, tuple[float, float, int]]:
        """Per metered rack PDU: (peak watts, mean watts, minutes above
        ``over_fraction`` of its capacity)."""
        over = case(
            (PowerReading.watts > over_fraction * PowerDevice.capacity_limit_kw * 1000.0, 1),
            else_=0,
        )
        # ``+ 0`` keeps devices as the outer loop, so each device's readings come
        # off the index as one range and the GROUP BY needs no sort.
        rows = self.session.execute(
            select(
                PowerDevice.id,
                func.max(PowerReading.watts),
                func.avg(PowerReading.watts),
                func.sum(over),
            )
            .select_from(PowerReading)
            .join(PowerDevice, PowerReading.device_id == PowerDevice.id + 0)
            .where(
                PowerDevice.datacenter_id == datacenter_id,
                PowerDevice.device_type == "rack_pdu",
            )
            .group_by(PowerDevice.id)
        )
        return {device_id: (peak, mean, over) for device_id, peak, mean, over in rows}
