"""Small database helper. PostgreSQL in Docker/Kubernetes, SQLite in tests."""

import os

from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./outagelab-dev.db")

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,  # drop dead connections (e.g. after the database restarts)
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)


def db_health():
    """Returns (ok, detail) for the /health endpoint."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, {"database": "ok"}
    except Exception as e:  # noqa: BLE001
        return False, {"database": "unreachable", "error": type(e).__name__}
