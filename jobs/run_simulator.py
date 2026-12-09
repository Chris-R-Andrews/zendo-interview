"""Run the local rack power simulator.

    python -m jobs.run_simulator
    python -m jobs.run_simulator --history-hours 48 --port 8020

Backfills ``power_readings`` with the last ``--history-hours`` of synthetic load
(replacing whatever is there), then writes a reading for every metered rack each
minute. Alongside, it streams live 5-second samples through the same fan-out and
raw ingester the publisher's feed uses, into ``power_samples``. Spikes are managed
over HTTP; see http://localhost:8020/docs. Spikes live in memory, so restarting
the simulator clears them and rewrites the history.

Don't run this alongside ``jobs.run_power_ingest``: both write those tables.
"""
from __future__ import annotations

import argparse
import threading
import time
from datetime import timedelta

import uvicorn

from db.database import SessionLocal, engine
from db.models import PowerSample
from db.rollups import ensure_feeder_rollup
from ingestion.fanout import FanOut
from ingestion.raw_ingester import RawIngester
from ingestion.store import ReadingStore
from lib.clock import utcnow
from simulator.api import create_app
from simulator.engine import Simulator
from simulator.stream import SimulatorStream
from simulator.targets import metered_racks


def _tick_every_minute(simulator: Simulator, stop: threading.Event) -> None:
    while not stop.wait(60 - time.time() % 60):
        simulator.tick(utcnow())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history-hours", type=float, default=24.0)
    parser.add_argument("--port", type=int, default=8020)
    parser.add_argument("--seed", type=int, default=0, help="varies every rack's baseline")
    args = parser.parse_args()

    ensure_feeder_rollup(engine)  # the store keeps it in step from here
    with SessionLocal() as session:
        racks = metered_racks(session)
    if not racks:
        raise SystemExit("No racks to simulate. Run `make seed` first.")

    simulator = Simulator(
        SessionLocal, racks, history=timedelta(hours=args.history_hours), seed=args.seed
    )
    print(f"Backfilling {args.history_hours:g}h for {len(racks)} racks…")
    written = simulator.backfill(utcnow())
    # The backfill takes a while: write any minute that started during it, which
    # the ticker (waiting for the next minute) would otherwise skip.
    written += simulator.tick(utcnow())
    print(f"Wrote {written:,} readings. Control API on http://localhost:{args.port}/docs")

    # Live samples: the simulator's stream, fanned out to the raw ingester. Samples
    # from an earlier run would be stale, so start empty.
    samples = ReadingStore(SessionLocal, PowerSample)
    samples.clear()
    fanout = FanOut(SimulatorStream(simulator))
    fanout.start(RawIngester(samples).consume, name="raw")
    threading.Thread(target=fanout.run, name="fanout", daemon=True).start()

    stop = threading.Event()
    threading.Thread(target=_tick_every_minute, args=(simulator, stop), daemon=True).start()
    try:
        uvicorn.run(create_app(simulator, SessionLocal), port=args.port, log_level="warning")
    finally:
        stop.set()


if __name__ == "__main__":
    main()
