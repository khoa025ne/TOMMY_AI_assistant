"""Local lifecycle and SQLite snapshots for an operator-owned Tommy workspace."""

import argparse
import asyncio
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID, uuid4

import httpx
import uvicorn

from .config import Settings
from .contracts.http import Health
from .core.storage.migration import database_path
from .runtime import LocalRuntime

DATABASE_NAMES = ("tommy.db", "knowledge.db", "knowledge-demo.db")
MANIFEST_NAME = "snapshot.json"
SERVICE_ORIGIN = "http://127.0.0.1:8010"


def _digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _readonly(path: Path) -> sqlite3.Connection:
    if not path.is_file() or path.is_symlink():
        raise ValueError("database file unavailable")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def _validate_db(path: Path) -> None:
    with closing(_readonly(path)) as database:
        if database.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("database integrity check failed")
        if database.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("database integrity check failed")
        if path.name == "tommy.db" and database.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='core_turns'"
        ).fetchone() is None:
            raise ValueError("Tommy core schema missing")


def _target(path: Path) -> Path:
    if (
        not path.is_absolute() or path.exists() or path.is_symlink()
        or not path.parent.is_dir() or path.resolve() != path
    ):
        raise ValueError("use a new absolute directory under an existing parent")
    return path


def _backup(storage: Path, destination: Path) -> dict[str, object]:
    target = _target(destination)
    if target.is_relative_to(storage.resolve()):
        raise ValueError("backup must reside outside the active storage")
    _validate_db(database_path(storage, "tommy.db"))
    with TemporaryDirectory(prefix=".tommy-backup-", dir=target.parent) as scratch:
        stage = Path(scratch) / "snapshot"
        stage.mkdir()
        digests = {}
        for name in DATABASE_NAMES:
            source = database_path(storage, name)
            if not source.exists():
                continue
            output = stage / name
            with closing(_readonly(source)) as reader, closing(sqlite3.connect(output)) as writer:
                reader.backup(writer)
            _validate_db(output)
            digests[name] = _digest(output)
        manifest = {"version": 1, "sha256": digests}
        (stage / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        stage.rename(target)
    return {"status": "backed_up", "destination": str(target), "databases": sorted(digests)}


def _restore(source: Path, destination: Path) -> dict[str, object]:
    target = _target(destination)
    if not source.is_absolute() or source.resolve() != source or not source.is_dir():
        raise ValueError("backup source must be an absolute snapshot directory")
    manifest_path = database_path(source, MANIFEST_NAME)
    with manifest_path.open("rb") as manifest_file:
        raw = manifest_file.read(4097)
    if len(raw) > 4096:
        raise ValueError("invalid manifest")
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("invalid manifest")
    digests = manifest.get("sha256")
    if not isinstance(digests, dict) or "tommy.db" not in digests or set(digests) - set(DATABASE_NAMES):
        raise ValueError("invalid database inventory")
    with TemporaryDirectory(prefix=".tommy-restore-", dir=target.parent) as scratch:
        stage = Path(scratch) / "restore"
        stage.mkdir()
        for name, expected_digest in digests.items():
            stored = database_path(source, name)
            if not stored.is_file() or stored.is_symlink():
                raise ValueError("backup file unavailable")
            output = stage / name
            shutil.copyfile(stored, output)
            if _digest(output) != expected_digest:
                raise ValueError("backup file digest mismatch")
            _validate_db(output)
            if name == "tommy.db":
                # A snapshot may predate a revocation. Restoring never reissues a bearer grant.
                with closing(sqlite3.connect(output)) as database, database:
                    database.execute(
                        "UPDATE core_sessions SET token_hash=NULL, actor_json=NULL, expires_at=NULL"
                    )
        stage.rename(target)
    return {"status": "restored", "destination": str(target), "databases": sorted(digests)}


def _status(settings: Settings) -> dict[str, object]:
    files = [name for name in DATABASE_NAMES if database_path(settings.storage_dir, name).is_file()]
    return {"storage": str(settings.storage_dir), "databases": files, "demo": settings.demo_enabled}


async def _initialize(settings: Settings) -> dict[str, object]:
    runtime = LocalRuntime(settings)
    try:
        await runtime.initialize()
        return _status(settings)
    finally:
        runtime.engine.dispose()


def _doctor(settings: Settings) -> dict[str, object]:
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE fts_probe USING fts5(text, tokenize='unicode61 remove_diacritics 2')")
    result = _status(settings)
    for name in DATABASE_NAMES:
        path = database_path(settings.storage_dir, name)
        if path.exists():
            _validate_db(path)
    with closing(_readonly(database_path(settings.storage_dir, "tommy.db"))) as db:
        return {
            **result, "fts5": True, "sqlite_version": sqlite3.sqlite_version,
            "core_migration": db.execute("SELECT version_num FROM alembic_version").fetchone()[0],
            "journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0],
        }


class LocalServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, stop_request: Path) -> None:
        super().__init__(config)
        self.stop_request = stop_request

    async def on_tick(self, counter: int) -> bool:
        return self.stop_request.is_file() or await super().on_tick(counter)


def _run(settings: Settings, port: int) -> int:
    from .app import create_app

    storage = settings.storage_dir
    storage.mkdir(parents=True, exist_ok=True)
    marker = database_path(storage, "server.instance")
    instance = uuid4()
    stop_request = database_path(storage, f"stop-{instance.hex}.request")
    with marker.open("x", encoding="ascii") as file:
        file.write(instance.hex)
    try:
        server = LocalServer(uvicorn.Config(
            create_app(settings), host="127.0.0.1", port=port, proxy_headers=False,
            access_log=False, timeout_graceful_shutdown=25,
        ), stop_request)
        server.run()
        return 0 if server.started else 2
    finally:
        stop_request.unlink(missing_ok=True)
        marker.unlink()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Vận hành Tommy cục bộ")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "doctor", "stop"):
        commands.add_parser(name)
    for name in ("run", "health"):
        commands.add_parser(name).add_argument("--port", type=int, default=8010)
    backup = commands.add_parser("backup")
    backup.add_argument("destination", type=Path)
    restore = commands.add_parser("restore")
    restore.add_argument("backup", type=Path)
    restore.add_argument("destination", type=Path)
    return parser


def main(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = settings or Settings.from_environment()
        result: dict[str, Any]
        match args.command:
            case "run":
                if not 1024 <= args.port <= 65535:
                    raise ValueError("invalid port")
                config = replace(config, allowed_origins=tuple(dict.fromkeys((
                    *config.allowed_origins, f"http://127.0.0.1:{args.port}",
                ))))
                return _run(config, args.port)
            case "stop":
                marker = database_path(config.storage_dir, "server.instance")
                instance = UUID(hex=marker.read_text(encoding="ascii"))
                database_path(config.storage_dir, f"stop-{instance.hex}.request").touch()
                result = {"status": "stopping"}
            case "health":
                if not 1024 <= args.port <= 65535:
                    raise ValueError("invalid port")
                with httpx.Client(trust_env=False, timeout=2, follow_redirects=False) as client:
                    response = client.get(f"http://127.0.0.1:{args.port}/healthz")
                    response.raise_for_status()
                    result = Health.model_validate(response.json()).model_dump(mode="json")
            case "init":
                result = asyncio.run(_initialize(config))
            case "doctor":
                result = _doctor(config)
            case "backup":
                result = _backup(config.storage_dir, args.destination)
            case "restore":
                result = _restore(args.backup, args.destination)
            case _:
                result = _status(config)
    except (OSError, ValueError, sqlite3.Error, httpx.HTTPError):
        print(json.dumps({"status": "unavailable", "command": args.command}))
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
