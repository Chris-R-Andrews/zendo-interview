"""FastAPI application entrypoint.

Run from the repo root::

    python -m uvicorn api.main:app --reload

Swagger UI at http://localhost:8000/docs.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.routers import client, rack, rollup, root_cause, suite
from db.database import engine
from db.rollups import ensure_feeder_rollup


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # A database seeded before the feeder roll-up existed gets it now (~1 s).
    ensure_feeder_rollup(engine)
    yield


app = FastAPI(title="dc-interview", version="0.1.0", lifespan=lifespan)
app.include_router(rollup.router)
app.include_router(client.router)
app.include_router(suite.router)
app.include_router(rack.router)
app.include_router(root_cause.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
