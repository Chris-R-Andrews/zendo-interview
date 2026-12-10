from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import sessionmaker

# A local SQLite file by default. Override with DATABASE_URL to point elsewhere.
DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "model_dc.db"


def get_database_url() -> str:
    if database_url := os.getenv("DATABASE_URL"):
        return database_url
    DEFAULT_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{DEFAULT_DB_PATH}"


DATABASE_URL = get_database_url()

# check_same_thread=False lets the FastAPI dev server share the connection across
# threads; harmless for a single-user demo DB.
engine = create_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)


MEMORY_MAP_BYTES = 1024**3
PAGE_CACHE_KIB = 64 * 1024  # per connection


def configure_sqlite(engine: Engine) -> None:
    """SQLite settings applied to every new connection.

    - WAL mode, so the simulator can write while the API reads.
    - synchronous=NORMAL, the usual setting with WAL.
    - Memory-mapped reads and a bigger cache, because the history queries read
      hundreds of MB.
    """
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def apply_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute(f"PRAGMA mmap_size={MEMORY_MAP_BYTES}")
        cursor.execute(f"PRAGMA cache_size=-{PAGE_CACHE_KIB}")  # negative: KiB, not pages
        cursor.close()


configure_sqlite(engine)
SessionLocal = sessionmaker(
    bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
)
