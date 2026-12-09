"""Resolve what the simulator meters, and what a spike targets, from the database."""
from __future__ import annotations

from sqlalchemy.orm import Session

from db.models import Client, PowerConnection, PowerDevice, Rack, Space
from simulator.model import MeteredRack

TARGET_TYPES = ("rack", "pdu", "ups", "msb", "client")


def metered_racks(session: Session) -> list[MeteredRack]:
    """Rack PDUs of occupied spaces. Empty spaces draw nothing and aren't metered."""
    rows = (
        session.query(PowerDevice.id, PowerDevice.capacity_limit_kw)
        .join(Space, Space.power_device_id == PowerDevice.id)
        .join(Rack, Rack.space_id == Space.id)
        .order_by(PowerDevice.id)
    )
    return [MeteredRack(device_id, capacity) for device_id, capacity in rows]


def resolve(session: Session, target_type: str, target: str) -> set[int]:
    """Rack PDU ids behind a rack name, a PDU, UPS or MSB name (every rack beneath
    it), or a client name. Empty if unknown."""
    racks = (
        session.query(Space.power_device_id)
        .join(Rack, Rack.space_id == Space.id)
    )
    if target_type == "rack":
        racks = racks.filter(Rack.name == target)
    elif target_type in ("pdu", "ups", "msb"):
        racks = racks.filter(Space.power_device_id.in_(_beneath(session, target_type, target)))
    elif target_type == "client":
        racks = racks.join(Client, Client.id == Rack.client_id).filter(Client.name == target)
    else:
        raise ValueError(f"unknown target type {target_type!r}")
    return {device_id for (device_id,) in racks}


def _beneath(session: Session, device_type: str, name: str) -> set[int]:
    """Every device downstream of the named device."""
    frontier = {
        device_id
        for (device_id,) in session.query(PowerDevice.id).filter(
            PowerDevice.name == name, PowerDevice.device_type == device_type
        )
    }
    found: set[int] = set()
    while frontier:
        frontier = {
            target_id
            for (target_id,) in session.query(PowerConnection.target_id).filter(
                PowerConnection.source_id.in_(frontier)
            )
        } - found
        found |= frontier
    return found
