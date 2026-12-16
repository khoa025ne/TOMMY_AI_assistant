import json
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from tommy.app import create_app
from tommy.config import Settings
from tommy.local_ops import main


def test_init_repeat_backup_restore_preserves_sqlite(tmp_path: Path, capsys) -> None:
    storage = tmp_path / "service"
    backup = tmp_path / "backup"
    restored = tmp_path / "restore"
    settings = Settings(demo_enabled=True, storage_dir=storage)
    assert main(["status"], settings=settings) == 0
    assert not storage.exists()
    for _ in range(2):
        assert main(["init"], settings=settings) == 0
    assert main(["doctor"], settings=settings) == 0
    assert main(["backup", str(backup)], settings=settings) == 0
    assert main(["backup", str(backup)], settings=settings) == 2
    assert main(["restore", str(backup), str(restored)], settings=settings) == 0
    assert main(["restore", str(backup), str(storage)], settings=settings) == 2
    assert (restored / "knowledge-demo.db").is_file()
    with closing(sqlite3.connect(restored / "tommy.db")) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert json.loads((backup / "snapshot.json").read_text("utf-8"))["version"] == 1
    assert "session_token" not in capsys.readouterr().out


def test_restore_rejects_modified_backup_without_creating_target(tmp_path: Path) -> None:
    settings = Settings(storage_dir=tmp_path / "service")
    backup = tmp_path / "backup"
    target = tmp_path / "target"
    assert main(["init"], settings=settings) == 0
    assert main(["backup", str(backup)], settings=settings) == 0
    with (backup / "tommy.db").open("ab") as db:
        db.write(b"synthetic marker")
    assert main(["restore", str(backup), str(target)], settings=settings) == 2
    assert not target.exists()


def test_restore_does_not_reactivate_a_revoked_session(tmp_path: Path) -> None:
    settings = Settings(demo_enabled=True, storage_dir=tmp_path / "service")
    snapshot = tmp_path / "backup"
    restored = tmp_path / "target"
    origin = "http://127.0.0.1:8010"
    with TestClient(create_app(settings), base_url=origin, client=("127.0.0.1", 41000)) as active:
        session = active.post("/v1/demo/session", json={"preset": "pm"}, headers={"Origin": origin})
        assert session.status_code == 201
        auth = {"Authorization": "Bearer " + session.json()["session_token"]}
        assert main(["backup", str(snapshot)], settings=settings) == 0
        assert active.post("/v1/session/revoke", headers=auth).status_code == 204
    assert main(["restore", str(snapshot), str(restored)], settings=settings) == 0
    restored_settings = Settings(demo_enabled=True, storage_dir=restored)
    with TestClient(create_app(restored_settings), base_url=origin, client=("127.0.0.1", 41000)) as api:
        old_session_status = api.get("/v1/conversations", headers=auth).status_code
        assert old_session_status == 401
        assert api.post("/v1/demo/session", json={"preset": "sup"}, headers={"Origin": origin}).status_code == 201
