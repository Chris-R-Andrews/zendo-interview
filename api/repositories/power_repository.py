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

from db.models import PowerConnection, PowerDevice, PowerReading, PowerSample


@dataclass(frozen=True)
class ReadingColumns:
    """Per-minute readings stored as three arrays of the same length: entry
    ``i`` of each array belongs to reading ``i``. Arrays are used because a day
    of the whole site is 1.44 million readings, which is slow as Python objects."""
    device_ids: np.ndarray  # int64
    timestamps: np.ndarray  # datetime64[us], naive UTC
    watts: np.ndarray  # float64

    def __len__(self) -> int:
        return len(self.device_ids)

    @classmethod
    def from_rows(cls, rows: Iterable[tuple[int, datetime, float]]) -> ReadingColumns:
        """Build from a list of (device_id, timestamp, watts) tuples."""
        device_ids, timestamps, watts = [], [], []
        for device_id, timestamp, reading_watts in rows:
            device_ids.append(device_id)
            timestamps.append(timestamp)
            watts.append(reading_watts)
        return cls(
            np.array(device_ids, dtype=np.int64),
            np.array(timestamps, dtype="datetime64[us]"),
            np.array(watts, dtype=np.float64),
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
        """Every per-minute reading of the given devices between ``start`` and
        ``end``, kept separate per device, in no particular order.

        Uses a raw database cursor instead of SQLAlchemy objects, because the
        MSB can have 1.44 million readings and creating an object for each one
        made the analysis about twice as slow."""
        if not device_ids:
            return ReadingColumns.from_rows([])
        # For many devices, "device_id + 0" stops SQLite using the device index,
        # because scanning by timestamp is faster then.
        uses_device_index = len(device_ids) <= self.PER_DEVICE_LOOKUP_MAX
        device_column = "device_id" if uses_device_index else "device_id + 0"
        placeholders = ", ".join("?" * len(device_ids))
        cursor = self.session.connection().connection.cursor()
        try:
            cursor.execute(
                "SELECT device_id, timestamp, watts FROM power_readings"
                f" WHERE {device_column} IN ({placeholders}) AND timestamp >= ? AND timestamp <= ?",
                [*device_ids, self._as_stored_timestamp(start), self._as_stored_timestamp(end)],
            )
            rows = cursor.fetchall()
        finally:
            cursor.close()
        if not rows:
            return ReadingColumns.from_rows([])
        device_ids_column, timestamps_column, watts_column = zip(*rows, strict=True)
        return ReadingColumns(
            np.fromiter(device_ids_column, dtype=np.int64, count=len(rows)),
            np.array(timestamps_column, dtype="datetime64[us]"),
            np.fromiter(watts_column, dtype=np.float64, count=len(rows)),
        )

    def _as_stored_timestamp(self, moment: datetime) -> str:
        """The timestamp as text, in the same format SQLite stores it."""
        dialect = self.session.get_bind().dialect
        timestamp_type = PowerReading.timestamp.type.dialect_impl(dialect)
        return timestamp_type.bind_processor(dialect)(moment)

    def load_by_minute_per_feeder(
        self, datacenter_id: int, start: datetime, end: datetime
    ) -> list[tuple[int, datetime, float]]:
        """For each PDU (each device that directly feeds rack PDUs), its total
        watts per minute, as (pdu_id, timestamp, watts) rows."""
        rack_pdu_ids = select(PowerDevice.id).where(
            PowerDevice.datacenter_id == datacenter_id, PowerDevice.device_type == "rack_pdu"
        )
        rows = self.session.execute(
            select(PowerConnection.source_id, PowerReading.timestamp, func.sum(PowerReading.watts))
            .join(PowerConnection, PowerConnection.target_id == PowerReading.device_id)
            .where(
                PowerConnection.target_id.in_(rack_pdu_ids),
                PowerReading.timestamp >= start,
                PowerReading.timestamp <= end,
            )
            .group_by(PowerConnection.source_id, PowerReading.timestamp)
        )
        return [tuple(row) for row in rows]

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
