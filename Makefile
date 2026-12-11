.PHONY: help install seed simulate spike scenarios ingest run-api web test clean

# Everything runs in the project's virtualenv (`make install` creates it). Using
# another environment? Activate it and pass PYTHON=python.
PYTHON ?= .venv/bin/python

help:
	@echo "Targets:"
	@echo "  install   create .venv and install everything (API, simulator, ingester, tests)"
	@echo "  seed      build the schema + datacenter fixtures (hierarchy; no readings)"
	@echo "  simulate  local rack power simulator: 24h backfill, then live 5s samples; spikes via :8020/docs"
	@echo "  spike     spike a device in the simulator and watch it: make spike DEVICE=B-PDU-03 MINUTES=30"
	@echo "  scenarios load the simulator with incidents to investigate (ARGS=--list to describe them)"
	@echo "  ingest    run the ingesters against the telemetry publisher (needs BMS_WS_URL, BMS_TOKEN)"
	@echo "  run-api   uvicorn dev server on :8000"
	@echo "  web       Vite dev server for the frontend on :5173 (proxies /api to :8000)"
	@echo "  test      run the Python and frontend tests"
	@echo "  clean     delete the local SQLite database"

install:
	test -d .venv || python3 -m venv .venv
	$(PYTHON) -m pip install -e '.[api,ingest,dev]'

# Run Python from the repo root; module paths are top-level (db, jobs, api).
seed:
	$(PYTHON) -m jobs.seed_datacenter

simulate:
	$(PYTHON) -m jobs.run_simulator

# ARGS passes options through, e.g. ARGS="--to-pct 110 --ramp 5". See jobs/spike.py.
spike:
	$(PYTHON) -m jobs.spike "$(DEVICE)" $(MINUTES) $(ARGS)

scenarios:
	$(PYTHON) -m jobs.scenarios $(ARGS)

ingest:
	$(PYTHON) -m jobs.run_power_ingest

run-api:
	$(PYTHON) -m uvicorn api.main:app --reload

web:
	npm --prefix web install
	npm --prefix web run dev

test:
	$(PYTHON) -m pytest
	npm --prefix web test

clean:
	rm -f data/model_dc.db
