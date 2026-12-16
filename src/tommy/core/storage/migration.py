from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, inspect

from tommy.config import WORKSPACE

CORE_TABLES = {
    "core_sessions", "core_conversations", "core_turns", "core_guide_progress",
    "core_usage", "core_trace_events",
}


def migrate(engine: Engine, target: str = "head", *, downgrade: bool = False) -> None:
    cfg = Config()
    cfg.set_main_option("path_separator", "os")
    cfg.set_main_option("script_location", (WORKSPACE / "migrations").as_posix())
    cfg.set_main_option("version_locations", (WORKSPACE / "migrations/core").as_posix())
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        cfg.attributes["connection"] = connection
        existing = set(inspect(connection).get_table_names())
        if "alembic_version" not in existing and existing:
            if existing != CORE_TABLES:
                raise ValueError("unrecognized Tommy database schema")
            command.stamp(cfg, "0001_core")
        if downgrade:
            command.downgrade(cfg, target)
        else:
            command.upgrade(cfg, target)
        connection.commit()


def database_path(storage: Path, name: str) -> Path:
    if not storage.is_absolute():
        raise ValueError("storage directory must be absolute")
    path = storage / name
    if path.resolve().parent != storage.resolve() or path.is_symlink():
        raise ValueError("database path leaves the storage directory")
    return path
