"""HTTP control surface for the simulator: add, list and remove spikes.

Swagger UI at ``/docs`` on the simulator's port.
"""
from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema
from sqlalchemy.orm import Session, sessionmaker

from lib.clock import utcnow
from simulator.engine import Simulator
from simulator.model import Spike, pick_racks, split_by_capacity
from simulator.targets import resolve


class SpikeRequest(BaseModel):
    target_type: Literal["rack", "pdu", "ups", "msb", "client"]
    target: str = Field(
        description="Rack name (RACK-0042), PDU, UPS or MSB name (B-PDU-03, B-UPS-1, MSB-1), "
        "or client name"
    )
    kw: float = Field(
        description="Total extra load. It lands on random racks beneath the target, as few as "
        "can take it without any rising by more than 30% of its capacity (or all of them if "
        "that's not enough), shared in proportion to capacity."
    )
    racks: int | None = Field(
        None, gt=0, description="Land on this many random racks beneath the target instead"
    )
    # Deliberately left out of the docs: only land on racks this client rents.
    client: SkipJsonSchema[str | None] = None
    start_offset_minutes: int = Field(0, description="Relative to now; negative starts in the past")
    duration_minutes: int | None = Field(None, gt=0, description="Omit to hold until removed")
    ramp_minutes: int = Field(0, ge=0)


class SpikeOut(BaseModel):
    id: int
    target_type: str
    target: str
    rack_count: int
    device_ids: list[int]            # the rack PDUs of the racks it landed on
    kw: float
    start: datetime
    end: datetime | None
    ramp_minutes: int

    @classmethod
    def of(cls, spike: Spike) -> SpikeOut:
        return cls(
            id=spike.id,
            target_type=spike.target_type,
            target=spike.target,
            rack_count=len(spike.device_ids),
            device_ids=sorted(spike.device_ids),
            kw=spike.kw,
            start=spike.start,
            end=spike.end,
            ramp_minutes=int(spike.ramp.total_seconds() // 60),
        )


def create_app(
    simulator: Simulator,
    session_factory: sessionmaker[Session],
    clock: Callable[[], datetime] = utcnow,
    rng: random.Random | None = None,
) -> FastAPI:
    rng = rng or random.Random()
    app = FastAPI(title="rack power simulator")

    @app.get("/spikes", response_model=list[SpikeOut])
    def list_spikes() -> list[SpikeOut]:
        return [SpikeOut.of(spike) for spike in simulator.spikes]

    @app.post("/spikes", response_model=SpikeOut, status_code=201)
    def add_spike(request: SpikeRequest) -> SpikeOut:
        with session_factory() as session:
            device_ids = resolve(session, request.target_type, request.target)
            if request.client is not None:
                device_ids &= resolve(session, "client", request.client)
        racks = simulator.racks_among(device_ids)
        if not racks:
            raise HTTPException(404, f"No racks found for {request.target_type} {request.target!r}")
        racks = pick_racks(racks, request.kw, rng, request.racks)
        now = clock()
        start = now + timedelta(minutes=request.start_offset_minutes)
        spike = Spike(
            id=0,
            target_type=request.target_type,
            target=request.target,
            kw_by_device=split_by_capacity(request.kw, racks),
            start=start,
            end=(
                start + timedelta(minutes=request.duration_minutes)
                if request.duration_minutes is not None
                else None
            ),
            ramp=timedelta(minutes=request.ramp_minutes),
        )
        return SpikeOut.of(simulator.add_spike(spike, now))

    @app.delete("/spikes/{spike_id}", response_model=SpikeOut)
    def remove_spike(spike_id: int) -> SpikeOut:
        spike = simulator.remove_spike(spike_id, clock())
        if spike is None:
            raise HTTPException(404, "Spike not found")
        return SpikeOut.of(spike)

    return app
