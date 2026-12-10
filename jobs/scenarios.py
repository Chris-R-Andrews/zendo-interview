"""Load the running simulator with a set of capacity incidents to investigate.

    python -m jobs.scenarios           # add every scenario
    python -m jobs.scenarios --list    # describe them without adding anything

Each scenario is one or more spikes, sized from the target device's live load
when the script runs, so the device lands near the intended utilization
whatever the time of day. Spikes that start in the past rewrite the simulator's
history, so each incident has a visible onset in the load charts.

Spikes live in the simulator's memory: rerun this after restarting it.
Needs the simulator running (``make simulate``); set SIMULATOR_URL if it isn't
on http://localhost:8020.
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from jobs.spike import SIMULATOR_URL, find, live_kw, rack_names


@dataclass(frozen=True)
class SpikeSpec:
    target: str                    # a PDU, UPS, MSB, rack or client name
    to_pct: float                  # the target device's utilization once fully applied
    start_offset_minutes: int      # negative: started in the past
    ramp_minutes: int = 0
    client: str | None = None      # only land on this tenant's racks


@dataclass(frozen=True)
class Scenario:
    key: str
    title: str
    expected: str                  # what the analysis should find
    spikes: tuple[SpikeSpec, ...]


SCENARIOS = (
    Scenario(
        key="A",
        title="Single tenant on a shared PDU",
        expected="B-PDU-03 (four tenants) rose to ~95% about 40 minutes ago; the whole "
        "increase is on Nimbus Systems racks.",
        spikes=(SpikeSpec("B-PDU-03", 95, -40, client="Nimbus Systems"),),
    ),
    Scenario(
        key="B",
        title="Gradual ramp under a UPS",
        expected="C-UPS-1 climbed over an hour, starting three hours ago, to ~92%; the "
        "increase is spread over racks of several tenants and PDUs.",
        spikes=(SpikeSpec("C-UPS-1", 92, -180, ramp_minutes=60),),
    ),
    Scenario(
        key="C",
        title="Two overlapping increases under one UPS",
        expected="D-UPS-2 stepped up twice: D-PDU-07 two hours ago, then D-PDU-08 45 "
        "minutes ago. Both PDUs are near their limit.",
        spikes=(
            SpikeSpec("D-PDU-07", 90, -120),
            SpikeSpec("D-PDU-08", 92, -45, ramp_minutes=5),
        ),
    ),
    Scenario(
        key="D",
        title="Control: normal behaviour only",
        expected="Hall E has no spikes. Any movement is daily cycles and batch jobs, and "
        "the analysis should report no abnormal change.",
        spikes=(),
    ),
)


def post_spike(body: dict) -> dict:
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
            f"Can't reach the simulator at {SIMULATOR_URL} ({exc.reason}). "
            "Is `make simulate` running?"
        ) from exc


def add_spike(spec: SpikeSpec) -> str:
    """Add the spike to the simulator, sized from the target's live load, and
    describe what was added."""
    target = find(spec.target)
    load_kw, _ = live_kw(target)
    if load_kw is None or target.capacity_kw is None:
        raise SystemExit(f"No live load for {spec.target}. Is `make simulate` running?")
    spike_kw = round(target.capacity_kw * spec.to_pct / 100 - load_kw, 2)
    if spike_kw <= 0:
        return f"  {spec.target}: already above {spec.to_pct:g}%, skipped"
    spike = post_spike({
        "target_type": target.target_type,
        "target": target.name,
        "kw": spike_kw,
        "client": spec.client,
        "start_offset_minutes": spec.start_offset_minutes,
        "ramp_minutes": spec.ramp_minutes,
    })
    racks = ", ".join(rack_names(spike["device_ids"]))
    only_tenant = f" ({spec.client} racks only)" if spec.client else ""
    start_time = spike["start"][11:16]
    return (
        f"  spike {spike['id']}: +{spike_kw:,.1f} kW on {spec.target}{only_tenant}, "
        f"from {start_time} UTC, {spike['rack_count']} racks: {racks}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--list", action="store_true", help="describe the scenarios only")
    args = parser.parse_args()

    for scenario in SCENARIOS:
        print(f"{scenario.key}. {scenario.title}\n   Expected: {scenario.expected}")
        if not args.list:
            for spec in scenario.spikes:
                print(add_spike(spec))
        print()


if __name__ == "__main__":
    main()
