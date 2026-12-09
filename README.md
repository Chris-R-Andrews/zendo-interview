# model-dc

A deliberately simplified **datacenter digital twin**. It models one
datacenter's buildings, racks and electrical hierarchy, the colocation tenants
who rent the racks, and live power telemetry, with a web app for exploring it.

Your brief came from us separately. This README covers setup and how the
codebase fits together.

- **Product engineering** (the root-cause tooling brief) mostly works in the
  app: `web/` and `api/`, with the local simulator generating power data. Follow
  [Setup](#setup), then [Running the app](#running-the-app).
- **Systems engineering** (the ingestion brief) works in `ingestion/`, starting
  from `ingestion/power_ingester.py`. Follow [Setup](#setup), then
  [Ingesting live telemetry](#ingesting-live-telemetry).

## Setup

You need **Python 3.10+** and **Node 20+**. From the repo root:

```bash
make install   # creates .venv and installs everything: API, simulator, ingester, tests
make seed      # creates data/model_dc.db: halls, racks, power devices, tenants
make test      # optional: the Python tests
```

Every `make` target runs in `.venv`, so there's nothing to activate. To use your
own environment instead, activate it and pass `PYTHON=python`. `make help` lists
all the targets.

`make seed` wipes and rebuilds the database. It doesn't add any power readings;
the simulator or the ingester provides those.

## Running the app

Run each of these in its own terminal, and leave them running:

```bash
make simulate   # power data: backfills 24h, then writes live readings
make run-api    # the API, on http://localhost:8000 (endpoints at /docs)
make web        # the app, on http://localhost:5173
```

Then open http://localhost:5173.

- **Floor plan:** the whole building, with every hall's racks, busways, and PDU
  and UPS cabinets. Scroll to zoom and drag to pan. Click a rack, PDU or UPS to
  open its details at the bottom of the screen: live load, metadata and load
  over time. Drag the top of that panel to resize it.
- **Power path:** the MSB, its UPSs and their PDUs, collapsible, with any
  device over 80% of its capacity in red. Click a device for its details.

### Making a capacity crunch

Out of the box every device is comfortably within its limits. The simulator adds
load on demand. The quickest way is `make spike`: name a rack, PDU, UPS, the MSB
or a client, and a duration in minutes. It adds the load starting now and prints
the device's live load every 5 seconds until the spike ends.

```bash
make spike DEVICE=B-PDU-03 MINUTES=15                     # up to 95% of capacity
make spike DEVICE=A-UPS-1 MINUTES=15 ARGS="--to-pct 110"  # past its limit
make spike DEVICE=RACK-0042 MINUTES=10 ARGS="--kw 5"      # an exact amount
make spike DEVICE="Helix AI" MINUTES=60 ARGS="--kw 400 --ramp 15"
```

A spike lands on random racks beneath its target: as few as can take the load
without any of them rising by more than 30% of its own capacity (or
`--racks N` of them). The load is shared between those racks in proportion to
their capacity. The script prints which racks the spike landed on.

For more control, use the simulator's API at http://localhost:8020/docs. There,
spikes can also start in the past, which rewrites history to include them:

```bash
curl -X POST localhost:8020/spikes -H 'Content-Type: application/json' \
  -d '{"target_type": "pdu", "target": "B-PDU-10", "kw": 80,
       "start_offset_minutes": -240, "ramp_minutes": 90}'
curl localhost:8020/spikes             # list them
curl -X DELETE localhost:8020/spikes/1 # remove one, rewriting the history it covered
```

Spikes live in the simulator's memory, so restarting it clears them.

### Ready-made incidents

`make scenarios` adds a fixed set of incidents to the running simulator, each
sized from the device's live load: a single tenant overloading a shared PDU, a
UPS-wide ramp that started three hours ago, two staggered increases under one
UPS, and an untouched hall as a control. `make scenarios ARGS=--list` describes
them and what root cause analysis should find. Rerun it after restarting the
simulator.

## Ingesting live telemetry

The ingesters read from our telemetry publisher, which streams 5-second samples
for every rack PDU over a websocket. We'll give you its URL and a token.

```bash
export BMS_WS_URL=<url from us>
export BMS_TOKEN=<token from us>
export BMS_DATACENTER_ID=1   # the default
make ingest
```

`make ingest` fans the stream out to the raw ingester, which already works and
fills `power_samples`, and to the per-minute ingester, which is yours to
implement and should fill `power_readings`. Until you implement it, it raises
`NotImplementedError` and raw ingestion carries on.

Don't run the ingester and the simulator at the same time: both write the same
tables. The app works against either one.

## How it fits together

### The model

```
Owner                         the company that owns the datacenter
  └─ Datacenter               has a building outline
       └─ Suite                a data hall: SLA power ceiling, outline, place in the building
            ├─ Space           a fixed floor position (row, position, x/y)
            │    └─ Rack       occupies a space; rented by a Client
            └─ power tree:  MSB ──▶ UPS ──▶ PDU ──▶ rack PDU
                                                     └─ metered here

Client                        a colocation tenant (rents racks, holds contracts)
```

- **5 halls**, each with 40 rows of 10 rack spaces. 1,000 racks are spread
  unevenly across them, rented by 4 tenants.
- **The power tree** is MSB → UPS → PDU → rack PDU, wired with single feeds
  through `power_connections`. Each hall has two UPSs, each feeding half of its
  PDUs. Each PDU feeds the busways of four rows, and each rack plugs into its
  row's busway through a rated tap-off: its rack PDU.
- **Only rack PDUs are metered.** Any other device's load is the sum of every
  rack PDU beneath it.
- **Floor coordinates** for spaces and cabinets are in their suite's frame. Each
  suite's origin places it within the building.

### Power data

Telemetry arrives as **5-second samples**, from the publisher or, locally, the
simulator. Both are a `SampleStream`, read through a single fan-out subscriber
that hands each consumer its own copy of the stream:

```
publisher ─┐             ┌─ RawIngester ────▶ power_samples    raw 5s samples, last hour
           ├─▶ FanOut ───┤
simulator ─┘             └─ PowerIngester ──▶ power_readings   per-minute averages
```

- `power_readings` is the **history**: one row per rack PDU per minute. Charts
  and roll-ups read from it.
- `power_samples` is **live**: the raw samples from the last hour. The app's
  "now" values read from it.
- `feeder_minute_loads` is a **roll-up** of `power_readings`: each PDU's total
  per minute, so history above rack level reads one row per PDU instead of one
  per rack (alerts, and the series of PDUs, UPSs and the MSB). `ReadingStore`
  keeps it in step: every batch of readings it writes, including rewrites of
  history, refreshes the PDU-minutes that batch touched. The API, simulator and
  ingester build it at startup in a database seeded before it existed. Readings
  written any other way need `db.rollups.rebuild_feeder_rollup`.

The database runs in WAL mode (`db/database.py`), so the simulator's writes
every minute don't block the API's reads.

With the simulator, the per-minute ingester isn't run. The simulator writes
`power_readings` itself, because it backfills history and rewrites it for
spikes. Each minute's samples average exactly to that minute's reading.

### API

The endpoints are listed at http://localhost:8000/docs. The two main ones:

- `GET /api/devices/{id}/series`: any device's load over time.
- `GET /api/devices/{id}/live`: any device's load right now.

Both roll up through the tree.

### Layout

```
db/         database.py (SQLite), models.py (the schema above)
api/        FastAPI app: routers → services → repositories
ingestion/  samples, the fan-out, the readings store, the publisher client, and
            the raw and per-minute ingesters
simulator/  the local power simulator: load model, live stream, spike API
jobs/       entrypoints: seed_datacenter, run_simulator, spike, run_power_ingest
lib/        shared helpers (lib/retry: reconnect with backoff)
web/        React + Vite + TypeScript frontend
tests/      pytest suite, mirroring the packages
```

Packages sit at the repo root and import top-level (`db`, `api`, `ingestion`,
…). Run Python from the repo root. The database is a single SQLite file,
`data/model_dc.db`, which is git-ignored. `make clean` deletes it and
`make seed` rebuilds it.

## Troubleshooting

- **"502 Bad Gateway" in the app.** The API isn't reachable. Check that
  `make run-api` is running. If you've set `API_URL` (to point the app at an API
  on another port), include the scheme: `API_URL=http://127.0.0.1:8001`.
- **`make web` says port 5173 is in use.** Another dev server has it. Stop that
  one, or run this one elsewhere with `npm --prefix web run dev -- --port 5174`.
- **Charts are empty, or the live load says "No live samples".** The simulator
  (or ingester) isn't running. Readings stop when it stops.
- **Things look wrong after `make seed`.** Restart the simulator. It loads the
  racks once at startup, and seeding clears the readings it wrote.
- **`.venv/bin/python: No such file or directory`.** Run `make install`, or pass
  `PYTHON=python` to use your own activated environment.
