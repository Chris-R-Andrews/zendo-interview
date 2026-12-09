"""FastAPI dependencies."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from db.database import SessionLocal


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# A request's database session: declare a parameter as ``db: DbSession``.
DbSession = Annotated[Session, Depends(get_db)]
