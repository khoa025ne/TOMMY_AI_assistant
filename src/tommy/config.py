import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import URL, create_engine, event
from sqlalchemy.engine import Engine

from .contracts.model import BudgetLimits

WORKSPACE = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    demo_enabled: bool = False
    allowed_origins: tuple[str, ...] = ("http://127.0.0.1:5178", "http://127.0.0.1:8010")
    storage_dir: Path = WORKSPACE / "storage"
    developer_enabled: bool = False
    budget_limits: BudgetLimits = field(default_factory=BudgetLimits)

    @classmethod
    def from_environment(cls) -> "Settings":
        storage = Path(os.environ.get("TOMMY_STORAGE_DIR", str(WORKSPACE / "storage")))
        if not storage.is_absolute():
            raise ValueError("TOMMY_STORAGE_DIR must be absolute")
        caps = {
            name: value
            for name in ("max_vnd", "user_daily_vnd", "user_monthly_vnd", "total_monthly_vnd")
            if (value := os.environ.get(f"TOMMY_BUDGET_{name.upper()}")) is not None
        }
        return cls(
            demo_enabled=os.environ.get("TOMMY_LOCAL_DEMO") == "1",
            storage_dir=storage,
            developer_enabled=os.environ.get("TOMMY_LOCAL_DEVELOPER") == "1",
            budget_limits=BudgetLimits.model_validate(caps),
        )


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
