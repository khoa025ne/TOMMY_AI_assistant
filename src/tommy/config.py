import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class Settings:
    demo_enabled: bool = False
    allowed_origins: tuple[str, ...] = ("http://127.0.0.1:5178", "http://127.0.0.1:8010")

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(demo_enabled=os.environ.get("TOMMY_LOCAL_DEMO") == "1")


def sqlite_engine(path: Path) -> Engine:
    """Create an engine for a caller-owned worktree-local or temporary database."""
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(path.resolve())))

    @event.listens_for(engine, "connect")
    def set_pragmas(conn: sqlite3.Connection, record: object) -> None:
        with conn:
            cursor = conn.cursor()
            try:
                cursor.execute("PRAGMA busy_timeout = 5000")
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA foreign_keys = ON")
            finally:
                cursor.close()

    return engine
