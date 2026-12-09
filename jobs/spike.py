"""Spike a device in the running simulator by name, then watch its live load.

    python -m jobs.spike B-PDU-03 30               # 30 minutes, up to 95% of capacity
    python -m jobs.spike A-UPS-1 20 --to-pct 110   # push a UPS past its limit
    python -m jobs.spike RACK-0042 10 --kw 12
    python -m jobs.spike "Helix AI" 60 --kw 600 --ramp 15

The name can be a rack, a PDU, a UPS, the MSB or a client. The spike starts now
and lasts ``minutes``. Without ``--kw`` it adds whatever takes the device from its
current load to ``--to-pct`` of its capacity (a client has no one capacity, so it
needs ``--kw``). The load lands on random racks beneath the target: as few as can
take it with none rising by more than 30% of its capacity, or ``--racks N`` of
them. It then prints the live load every 5 seconds until the spike ends; Ctrl-C
stops watching and leaves the spike in place.

Needs the simulator running (``make simulate``); set SIMULATOR_URL if it isn't on
http://localhost:8020.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta

from api.repositories.power_repository import PowerRepository
from api.services.rollup_service import LIVE_WINDOW, RollupService
from db.database import SessionLocal
from db.models import Client, PowerDevice, Rack, Space
from lib.clock import utcnow

SIMULATOR_URL = os.getenv("SIMULATOR_URL", "http://localhost:8020")
WATCH_SECONDS = 5
BAR_WIDTH = 30


@dataclass(frozen=True)
class Target:
    target_type: str             # as the simulator's spike API names it
    name: str
    device_id: int | None        # the device whose load to watch; None for a client
    rack_pdu_ids: set[int]       # a client's racks, whose load to watch
    capacity_kw: float | None


def find(name: str) -> Target:
    with SessionLocal() as session:
        device = session.query(PowerDevice).filter(
            PowerDevice.name == name, PowerDevice.device_type.in_(("pdu", "ups", "msb"))
        ).first()
        if device is not None:
            return Target(device.device_type, name, device.id, set(), device.capacity_limit_kw)
        rack = session.query(Rack).filter(Rack.name == name).first()
        if rack is not None and (pdu := rack.rack_pdu) is not None:
            return Target("rack", name, pdu.id, set(), pdu.capacity_limit_kw)
        client = session.query(Client).filter(Client.name == name).first()
        if client is not None:
            ids = {rack.rack_pdu.id for rack in client.racks if rack.rack_pdu is not None}
            return Target("client", name, None, ids, None)
    raise SystemExit(f"No rack, PDU, UPS, MSB or client is named {name!r}.")


def live_kw(target: Target) -> tuple[float | None, datetime | None]:
    """The target's load now, from the raw samples, and when it was sampled."""
    with SessionLocal() as session:
        if target.device_id is not None:
            live = RollupService(session).live(target.device_id)
            return (live.load_kw, live.as_of) if live else (None, None)
        latest = PowerRepository(session).latest_samples(target.rack_pdu_ids, utcnow() - LIVE_WINDOW)
        if not latest:
            return None, None
        return sum(watts for _, _, watts in latest) / 1000.0, min(ts for _, ts, _ in latest)


def add_spike(
    target: Target, kw: float, minutes: int, ramp: int, racks: int | None, client: str | None
) -> dict:
    body = {
        "target_type": target.target_type,
        "target": target.name,
        "kw": kw,
        "duration_minutes": minutes,
        "ramp_minutes": ramp,
        "racks": racks,
        "client": client,
    }
    request = urllib.request.Request(
        f"{SIMULATOR_URL}/spikes",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"The simulator refused the spike: {exc.read().decode()}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"Can't reach the simulator at {SIMULATOR_URL} ({exc.reason}). Is `make simulate` running?"
        ) from exc


def rack_names(rack_pdu_ids: list[int]) -> list[str]:
    with SessionLocal() as session:
        rows = (
            session.query(Rack.name)
            .join(Space, Rack.space_id == Space.id)
            .filter(Space.power_device_id.in_(rack_pdu_ids))
            .order_by(Rack.name)
        )
        return [name for (name,) in rows]


def line(target: Target, load_kw: float | None, as_of: datetime | None) -> str:
    stamp = as_of.strftime("%H:%M:%S UTC") if as_of else "--:--:-- UTC"
    if load_kw is None:
        return f"{stamp}  {target.name}  no live samples"
    if not target.capacity_kw:
        return f"{stamp}  {target.name}  {load_kw:,.1f} kW"
    pct = load_kw / target.capacity_kw * 100
    filled = min(round(pct / 100 * BAR_WIDTH), BAR_WIDTH)
    bar = "█" * filled + "░" * (BAR_WIDTH - filled)
    over = "  OVER CAPACITY" if pct > 100 else ""
    return (
        f"{stamp}  {target.name}  {load_kw:,.1f} / {target.capacity_kw:,.1f} kW"
        f"  {bar} {pct:5.1f}%{over}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="rack, PDU, UPS, MSB or client name")
    parser.add_argument("minutes", type=int, help="how long the spike lasts")
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--kw", type=float, help="extra load to add (default: enough to reach --to-pct)")
    size.add_argument("--to-pct", type=float, default=95.0, help="target %% of capacity (default 95)")
    parser.add_argument("--ramp", type=int, default=0, help="minutes to ramp in over (default 0)")
    parser.add_argument("--racks", type=int, help="land on this many racks (default: auto-sized)")
    # Deliberately undocumented: only land on racks this client rents.
    parser.add_argument("--client", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.minutes <= 0:
        parser.error("minutes must be positive")

    target = find(args.name)
    load_kw, as_of = live_kw(target)
    print(line(target, load_kw, as_of))

    kw = args.kw
    if kw is None:
        if target.capacity_kw is None:
            raise SystemExit(f"{target.name} is a client, with no one capacity to aim for: pass --kw.")
        if load_kw is None:
            raise SystemExit("No live load to size the spike from. Is `make simulate` running? Or pass --kw.")
        kw = target.capacity_kw * args.to_pct / 100 - load_kw
        if kw <= 0:
            raise SystemExit(f"{target.name} is already above {args.to_pct:g}% of capacity.")

    spike = add_spike(target, round(kw, 2), args.minutes, args.ramp, args.racks, args.client)
    # The simulator works in whole minutes: a spike covers the minutes it starts
    # and ends in, so it comes off at the top of its end's minute.
    ends = datetime.fromisoformat(spike["end"]).replace(second=0, microsecond=0)
    print(
        f"Spike {spike['id']}: +{spike['kw']:,.1f} kW on {target.target_type} {target.name}"
        f"{f' (only {args.client} racks)' if args.client else ''}, until {ends:%H:%M} UTC.\n"
        f"Landed on {spike['rack_count']} racks: {', '.join(rack_names(spike['device_ids']))}\n"
        "Remove it early with:\n"
        f"  curl -X DELETE {SIMULATOR_URL}/spikes/{spike['id']}\n"
        "Watching live load (Ctrl-C stops watching; the spike stays)…"
    )
    try:
        # One more sample after the end, to show it coming off.
        while utcnow() < ends + timedelta(seconds=WATCH_SECONDS):
            time.sleep(WATCH_SECONDS)
            print(line(target, *live_kw(target)))
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
