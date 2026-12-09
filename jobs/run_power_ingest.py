"""Ingest live telemetry from the publisher.

    BMS_WS_URL=<url> BMS_TOKEN=<token> python -m jobs.run_power_ingest

Subscribes once and fans the stream out to two consumers: the raw ingester
(every sample into ``power_samples``, for live values) and the per-minute
ingester (averages into ``power_readings``, for history).

Don't run this alongside ``jobs.run_simulator``: both write those tables.
"""
from __future__ import annotations

import os

from db.database import SessionLocal, engine
from db.models import PowerReading, PowerSample
from db.rollups import ensure_feeder_rollup
from ingestion.fanout import FanOut
from ingestion.power_ingester import PowerIngester
from ingestion.raw_ingester import RawIngester
from ingestion.store import ReadingStore
from ingestion.stream_client import BmsSampleStream, RealDatacenterStream


def main() -> None:
    url, token = os.getenv("BMS_WS_URL"), os.getenv("BMS_TOKEN")
    if not url or not token:
        raise SystemExit(
            "Set BMS_WS_URL and BMS_TOKEN (and optionally BMS_DATACENTER_ID) to connect "
            "to the telemetry publisher."
        )

    ensure_feeder_rollup(engine)  # the store keeps it in step from here
    data_center_id = int(os.getenv("BMS_DATACENTER_ID", "1"))
    stream = BmsSampleStream(RealDatacenterStream(url), token, data_center_id)
    fanout = FanOut(stream)
    fanout.start(RawIngester(ReadingStore(SessionLocal, PowerSample)).consume, name="raw")
    fanout.start(PowerIngester(ReadingStore(SessionLocal, PowerReading)).consume, name="per-minute")
    fanout.run()
    print(f"Stopped ingesting stream for data center {data_center_id}.")


if __name__ == "__main__":
    main()
