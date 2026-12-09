"""Seed the schema and a single datacenter's fixtures.

Run from the repo root::

    python -m jobs.seed_datacenter

Drops and recreates every table, then builds one owner, a handful of colocation
clients, and a datacenter that is deliberately **aligned with the telemetry
publisher** so ingested readings line up:

  - the datacenter has ``id=1`` and ``name="London Demo DC"`` (matching the BMS);
  - there are 1,000 racks named ``RACK-0001``…``RACK-1000`` (matching the BMS
    rack device names);
  - each rack's metering **rack PDU** is given the id of the matching BMS device
    (``1``…``1000``), so a reading streamed for ``device.id = N`` is stored
    against the correct rack PDU. The MSB, UPSs, row PDUs and the rack PDUs of
    empty spaces live in high id ranges to avoid colliding with those.

Power readings are not seeded: run the local simulator (``jobs.run_simulator``)
or ingest the telemetry stream (``jobs.run_power_ingest``).
"""
from __future__ import annotations

import math
import random
from datetime import datetime

from db.database import SessionLocal, engine
from db.models import (
    Base,
    Client,
    ClientContract,
    Datacenter,
    Owner,
    PowerConnection,
    PowerDevice,
    Rack,
    Space,
    Suite,
)


def _row_names(n: int) -> list[str]:
    """AA, AB, … AZ, BA, … — as many two-letter row labels as needed."""
    labels = []
    i = 0
    while len(labels) < n:
        labels.append(f"{chr(ord('A') + i // 26)}{chr(ord('A') + i % 26)}")
        i += 1
    return labels


# ── Alignment with the BMS ───────────────────────────────────────────────────
DATACENTER_ID = 1
DATACENTER_NAME = "London Demo DC"
RACK_COUNT = 1_000                    # matches the publisher's rack count

# ── Floor / grid layout (5 suites × 40 rows × 10 positions = 2000 spaces) ────
N_SUITES = 5
ROWS = _row_names(40)                  # 40 rows per suite
ROWS_PER_PDU = 4                       # each PDU feeds the busways of 4 adjacent rows
PDUS_PER_SUITE = len(ROWS) // ROWS_PER_PDU
POSITIONS = list(range(1, 11))         # 10 rack positions per row
RACKS_PER_SUITE = RACK_COUNT // N_SUITES   # spread unevenly over the suite's spaces
PDU_RACK_SPREAD = 3                    # each PDU feeds RACKS_PER_SUITE / PDUS_PER_SUITE ± this many racks
# Rows run top-to-bottom: a row's racks step down in y, rows step across in x.
# The rows form two blocks either side of a central walkway.
RACK_PITCH = 1.2                       # metres between positions along a row
ROW_PITCH = 2.4                        # metres between rows (cold-aisle pitch)
ROWS_PER_BLOCK = 20
WALKWAY = 6.0                          # extra gap between the two blocks of rows
X_ORIGIN = 3.0
Y_ORIGIN = 3.0
# Hall outline: a 106 × 18 m room with its bottom-right corner taken by a plant room.
PERIMETER = [[0, 0], [106, 0], [106, 15.5], [92, 15.5], [92, 18], [0, 18]]
# The building: halls A-C down the west side, D-E down the east, with corridors
# between them. The empty south-east plot is left for a future hall. One origin
# per suite, in the datacenter frame.
HALL_ORIGINS = [(3.0, 3.0), (3.0, 25.0), (3.0, 47.0), (115.0, 3.0), (115.0, 25.0)]
BUILDING_PERIMETER = [[0, 0], [224, 0], [224, 46], [112, 46], [112, 68], [0, 68]]
LAYOUT_SEED = 7
# PDU cabinets stand in a bank along the bottom wall, across the walkway. Which
# rows a cabinet feeds is shuffled, so its position says nothing about its rows.
PDU_BANK_X = 41.8                      # centre of the first cabinet
PDU_BANK_PITCH = 2.4
PDU_BANK_Y = 16.8
# The hall's UPSs stand in the plant room cut out of its bottom-right corner.
UPS_PLANT_X = [96.0, 101.5]            # one per UPS
UPS_PLANT_Y = 16.75

# ── Capacities (kW) ──────────────────────────────────────────────────────────
# Each rack plugs into its row's busway through a 3-phase 400 V tap-off. A rack
# PDU's capacity is the tap-off's continuous rating: √3 · V · A, derated to 80%.
TAP_OFF_VOLTAGE = 400.0
TAP_OFF_AMPS = [16.0, 32.0, 63.0]
TAP_OFF_WEIGHTS = [0.25, 0.65, 0.10]
CONTINUOUS_DERATING = 0.8
PDU_CAPACITY_KW = 300.0
UPS_PER_SUITE = 2                      # each UPS feeds half the suite's PDUs
UPS_CAPACITY_KW = 1250.0
SUITE_SLA_KW = 2500.0
MSB_CAPACITY_KW = 12000.0

# ── Power-device id ranges ───────────────────────────────────────────────────
# Occupied spaces' rack PDUs take ids 1..RACK_COUNT to mirror the BMS device
# ids. Facility gear (MSB, UPSs, row PDUs) and the rack PDUs of empty spaces are
# pushed above that range so nothing collides.
MSB_ID = 1_000_000
PDU_ID_BASE = 1_000_000                # PDUs get 1_000_001, 1_000_002, …
UPS_ID_BASE = 1_500_000
EMPTY_RACK_PDU_ID_BASE = 2_000_000

# ── Clients (colocation tenants) ─────────────────────────────────────────────
CLIENTS = [
    ("Cirrus Cloud", "cloud"),
    ("Helix AI", "ai"),
    ("Meridian Bank", "enterprise"),
    ("Nimbus Systems", "enterprise"),
]


def _row_occupancy(rng: random.Random) -> list[range]:
    """The positions holding a rack in each row of a suite: RACKS_PER_SUITE racks.
    Each PDU's group of rows holds about the same number of racks, so no PDU starts
    out near its limit, but they're spread unevenly across the group's rows. Each
    row's racks form one run, since a row fills up from wherever the first tenant
    moved in."""
    per_pdu = RACKS_PER_SUITE // PDUS_PER_SUITE
    targets = [per_pdu + rng.randint(-PDU_RACK_SPREAD, PDU_RACK_SPREAD) for _ in range(PDUS_PER_SUITE)]
    _even_out(targets, RACKS_PER_SUITE, per_pdu - PDU_RACK_SPREAD, per_pdu + PDU_RACK_SPREAD, rng)
    counts = []
    for target in targets:
        group = [rng.choice([0, 0, 3, 5, 7, 8, 10, 10, 10]) for _ in range(ROWS_PER_PDU)]
        _even_out(group, target, 0, len(POSITIONS), rng)
        counts.extend(group)
    runs = []
    for count in counts:
        start = rng.randint(1, len(POSITIONS) - count + 1)
        runs.append(range(start, start + count))
    return runs


def _even_out(counts: list[int], total: int, low: int, high: int, rng: random.Random) -> None:
    """Nudge random ``counts`` up or down, within [low, high], until they sum to ``total``."""
    while (surplus := sum(counts) - total) != 0:
        i = rng.randrange(len(counts))
        if surplus > 0 and counts[i] > low:
            counts[i] -= 1
        elif surplus < 0 and counts[i] < high:
            counts[i] += 1


def tap_off_kw(amps: float) -> float:
    return round(math.sqrt(3) * TAP_OFF_VOLTAGE * amps * CONTINUOUS_DERATING / 1000.0, 2)


def main() -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    session = SessionLocal()
    try:
        owner = Owner(name="Zendo")
        clients = [Client(name=name, category=cat) for name, cat in CLIENTS]

        dc = Datacenter(
            id=DATACENTER_ID,
            name=DATACENTER_NAME,
            address="1 Grid Way, London, UK",
            latitude=51.5074,
            longitude=-0.1278,
            perimeter=BUILDING_PERIMETER,
        )
        dc.owner = owner
        session.add(owner)
        session.add_all(clients)
        session.add(dc)

        # One datacenter-wide main switchboard (no suite).
        msb = PowerDevice(
            id=MSB_ID,
            device_type="msb",
            name="MSB-1",
            capacity_limit_kw=MSB_CAPACITY_KW,
        )
        msb.datacenter = dc
        session.add(msb)

        rng = random.Random(LAYOUT_SEED)
        number = 0            # rack index → rack PDU id (matches BMS device id)
        empty_counter = 0
        pdu_counter = 0
        ups_counter = 0
        global_row = 0
        contracts: dict[tuple[Suite, Client], float] = {}

        for suite_idx, (origin_x, origin_y) in enumerate(HALL_ORIGINS):
            letter = chr(ord('A') + suite_idx)
            suite = Suite(
                name=f"Hall {letter}",
                sla_capacity_kw=SUITE_SLA_KW,
                perimeter=PERIMETER,
                origin_x=origin_x,
                origin_y=origin_y,
            )
            suite.datacenter = dc
            session.add(suite)

            upses = []
            for ups_number in range(1, UPS_PER_SUITE + 1):
                ups_counter += 1
                ups = PowerDevice(
                    id=UPS_ID_BASE + ups_counter,
                    device_type="ups",
                    name=f"{letter}-UPS-{ups_number}",
                    capacity_limit_kw=UPS_CAPACITY_KW,
                    x=UPS_PLANT_X[ups_number - 1],
                    y=UPS_PLANT_Y,
                    rotation=0.0,
                )
                ups.datacenter = dc
                ups.suite = suite
                session.add(ups)
                session.add(PowerConnection(source=msb, target=ups))
                upses.append(ups)

            pdus = []
            for bank_position in range(1, PDUS_PER_SUITE + 1):
                pdu_counter += 1
                pdu = PowerDevice(
                    id=PDU_ID_BASE + pdu_counter,
                    device_type="pdu",
                    name=f"{letter}-PDU-{bank_position:02d}",
                    capacity_limit_kw=PDU_CAPACITY_KW,
                    x=PDU_BANK_X + (bank_position - 1) * PDU_BANK_PITCH,
                    y=PDU_BANK_Y,
                    rotation=0.0,
                )
                pdu.datacenter = dc
                pdu.suite = suite
                session.add(pdu)
                ups = upses[(bank_position - 1) * UPS_PER_SUITE // PDUS_PER_SUITE]
                session.add(PowerConnection(source=ups, target=pdu))
                pdus.append(pdu)
            rng.shuffle(pdus)  # pdus[i] feeds the i-th group of ROWS_PER_PDU rows

            occupancy = _row_occupancy(rng)
            for row_idx, row in enumerate(ROWS):
                pdu = pdus[row_idx // ROWS_PER_PDU]

                # Each occupied row is rented by one client.
                client = clients[global_row % len(clients)]
                if occupancy[row_idx]:
                    global_row += 1

                for position in POSITIONS:
                    occupied = position in occupancy[row_idx]
                    if occupied:
                        number += 1
                        # ↓ matches the BMS device id for this rack
                        rack_pdu_id, rack_pdu_name = number, f"RACK-{number:04d}-PDU"
                    else:
                        empty_counter += 1
                        rack_pdu_id = EMPTY_RACK_PDU_ID_BASE + empty_counter
                        rack_pdu_name = f"{suite.name}-{row}{position:02d}-PDU"
                    amps = rng.choices(TAP_OFF_AMPS, TAP_OFF_WEIGHTS)[0]
                    rack_pdu = PowerDevice(
                        id=rack_pdu_id,
                        device_type="rack_pdu",
                        name=rack_pdu_name,
                        capacity_limit_kw=tap_off_kw(amps),
                        rated_amps=amps,
                        voltage=TAP_OFF_VOLTAGE,
                        phases=3,
                    )
                    rack_pdu.datacenter = dc
                    rack_pdu.suite = suite
                    session.add(rack_pdu)
                    session.add(PowerConnection(source=pdu, target=rack_pdu))

                    space = Space(
                        row=row,
                        position=position,
                        x=X_ORIGIN + row_idx * ROW_PITCH + WALKWAY * (row_idx // ROWS_PER_BLOCK),
                        y=Y_ORIGIN + (position - 1) * RACK_PITCH,
                        rotation=90.0,
                        size="standard",
                    )
                    space.suite = suite
                    space.power_device = rack_pdu
                    session.add(space)
                    if not occupied:
                        continue

                    rack = Rack(name=f"RACK-{number:04d}", size="standard")
                    rack.suite = suite
                    rack.client = client
                    rack.space = space
                    # rack ⇄ rack_pdu is linked through the shared space:
                    # space.power_device is this rack_pdu, and space.rack is this rack.

                    session.add(rack)
                    contracts[(suite, client)] = (
                        contracts.get((suite, client), 0.0) + rack_pdu.capacity_limit_kw
                    )

        # Contracts: one per (suite, client), sized to the racks they hold plus
        # a little contracted headroom.
        for (suite, client), racked_kw in contracts.items():
            contract = ClientContract(
                contracted_power_kw=round(racked_kw * 1.25, 1),
                start_date=datetime(2025, 1, 1),
                end_date=None,
            )
            contract.suite = suite
            contract.client = client
            session.add(contract)

        session.commit()

        print(
            f"Seeded datacenter {dc.name!r} (id {dc.id}): "
            f"{session.query(Suite).count()} suites, "
            f"{session.query(Space).count()} spaces, "
            f"{session.query(Rack).count()} racks, "
            f"{session.query(PowerDevice).count()} power devices, "
            f"{session.query(ClientContract).count()} contracts."
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
