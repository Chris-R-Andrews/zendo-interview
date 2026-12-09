"""Keeps the feeder roll-up (``FeederMinuteLoad``) in step with ``power_readings``.

``ReadingStore`` calls ``refresh_feeder_rollup`` after every batch of readings and
``drop_feeder_rollup_before`` when it prunes or clears. ``ensure_feeder_rollup``
builds the roll-up in a database created before it existed (the API runs it at
startup); ``rebuild_feeder_rollup`` recomputes it after readings were written
some other way or the power tree was rewired.

Why not triggers: they kept it exact whoever wrote, but cost about 30 µs per
reading, which made the simulator's 1.44 M-reading backfill 4× slower (32 s to
142 s). Refreshing per batch costs about 1 ms per minute of readings.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import Connection, DateTime, Engine, bindparam, delete, inspect, text
from sqlalchemy.orm import Session

from db.models import FeederMinuteLoad

_SUM = """
INSERT INTO feeder_minute_loads (device_id, timestamp, watts, readings)
SELECT pc.source_id, r.timestamp, SUM(r.watts), COUNT(*)
FROM power_connections pc JOIN power_readings r ON r.device_id = pc.target_id
WHERE {where}
GROUP BY pc.source_id, r.timestamp
ON CONFLICT (device_id, timestamp) DO UPDATE SET watts = excluded.watts, readings = excluded.readings
"""

_REFRESH = text(_SUM.format(where="""
    pc.source_id IN (SELECT source_id FROM power_connections WHERE target_id IN :rack_pdu_ids)
    AND r.timestamp BETWEEN :start AND :end""")).bindparams(
    bindparam("rack_pdu_ids", expanding=True),
    # Typed, so they're stored-format strings ('… 12:00:00.000000') like the column.
    bindparam("start", type_=DateTime),
    bindparam("end", type_=DateTime),
)

_FILL = _SUM.format(where="true")


def refresh_feeder_rollup(
    session: Session | Connection, rack_pdu_ids: Iterable[int], start: datetime, end: datetime
) -> None:
    """Recompute every feeder of ``rack_pdu_ids`` for each minute in [start, end]
    from the readings, in the caller's transaction. Readings only ever disappear
    through ``drop_feeder_rollup_before`` and clears, so recomputing is enough."""
    ids = sorted(set(rack_pdu_ids))
    if ids:
        session.execute(_REFRESH, {"rack_pdu_ids": ids, "start": start, "end": end})


def drop_feeder_rollup_before(session: Session | Connection, before: datetime | None = None) -> None:
    """Delete roll-up minutes before ``before`` (all of them if None), with the readings."""
    query = delete(FeederMinuteLoad)
    if before is not None:
        query = query.where(FeederMinuteLoad.timestamp < before)
    session.execute(query)


def ensure_feeder_rollup(engine: Engine) -> bool:
    """Create and fill the roll-up if the database lacks it. Returns whether it
    did. About 2 s for 1.44 M readings."""
    if inspect(engine).has_table(FeederMinuteLoad.__tablename__):
        return False
    FeederMinuteLoad.__table__.create(engine, checkfirst=True)
    rebuild_feeder_rollup(engine)
    return True


def rebuild_feeder_rollup(engine: Engine) -> None:
    """Recompute the whole roll-up from the readings, in one transaction."""
    with engine.begin() as connection:
        drop_feeder_rollup_before(connection)
        connection.execute(text(_FILL))
