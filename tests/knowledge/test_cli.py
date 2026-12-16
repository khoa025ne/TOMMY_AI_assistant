import json
import sqlite3
from pathlib import Path

import pytest
from test_catalog import source_entry, write_manifest

from tommy.knowledge.local_cli import main

ROOT = Path(__file__).resolve().parents[2]


def call(capsys, *args):
    assert main(list(args), root=ROOT) == 0
    captured = capsys.readouterr()
    return json.loads(captured.out)


def test_default_audit_reports_real_source_gap(capsys, tmp_path):
    audit = call(capsys, "audit", "--db", str(tmp_path / "empty.sqlite"))
    assert audit["approved_sources"] == 0 and audit["setup"]["research_only"] == 49
    assert not audit["setup"]["runtime_ingestion_approved"]
    assert audit["index"]["status"] == "unavailable"
    assert "locator" not in str(audit)


def test_cli_dry_run_apply_and_search(tmp_path, capsys):
    db = tmp_path / "demo.sqlite"
    common = ("--demo", "--db", str(db))
    assert call(capsys, "ingest", *common)["dry_run"] is True
    assert not db.exists()
    assert call(capsys, "ingest", *common, "--apply")["updated_chunks"] == 7
    first = call(capsys, "status", *common)
    assert first["status"] == "ready" and first["demo"]
    assert "path" not in first and first["vector_model"] is None
    assert call(capsys, "rebuild", *common, "--apply")["generation"] == first["generation"]
    hits = call(capsys, "search", *common, "do phu")
    assert hits["evidence"][0]["source"]["source_id"] == "coverage"
    assert not call(capsys, "search", *common, "RESTRICTED_MARKER")["evidence"]
    assert call(capsys, "search", *common, "PROPOSAL_MARKER", "--proposed")["status"] == "found"


def test_cli_no_live_context(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main(["search", "--db", str(tmp_path / "local.sqlite"), "READY_OK"], root=ROOT)
    assert error.value.code == 2
    assert "requires --demo" in capsys.readouterr().err


def test_runtime_publish_requires_owner_confirmed_digest(tmp_path, capsys):
    doc = tmp_path / "redacted.md"
    doc.write_text("Redacted synthetic test of the runtime intake contract.", encoding="utf-8")
    manifest, digest = write_manifest(
        tmp_path, [source_entry(doc, classification="internal")], runtime_ingestion_approved=True,
    )
    db = tmp_path / "runtime.sqlite"
    common = ("--manifest", str(manifest), "--manifest-sha256", digest, "--db", str(db))
    assert call(capsys, "ingest", *common)["approved_sources"] == 1
    for approval in ([], ["--confirm-owner", "0" * 64]):
        with pytest.raises(SystemExit) as error:
            main(["ingest", *common, "--apply", *approval], root=ROOT)
        assert error.value.code == 2
        assert "owner" in capsys.readouterr().err
        assert not db.exists()
    result = call(capsys, "ingest", *common, "--apply", "--confirm-owner", digest)
    assert result["catalog_digest"] == digest
    assert result["updated_sources"] == 1


def test_retire_and_rollback_require_active_generation(tmp_path, capsys):
    doc = tmp_path / "policy.md"
    doc.write_text("Approved synthetic policy used in local test.", encoding="utf-8")
    spec = source_entry(doc, classification="internal")
    original, old_digest = write_manifest(tmp_path, [spec], runtime_ingestion_approved=True)
    original = original.rename(tmp_path / "original.json")
    retired, new_digest = write_manifest(
        tmp_path, [spec | {"approval": "withdrawn"}], runtime_ingestion_approved=True,
    )
    db = tmp_path / "runtime.sqlite"

    def arguments(path, digest):
        return (
            "--db", str(db), "--manifest", str(path), "--manifest-sha256", digest,
            "--confirm-owner", digest, "--apply",
        )

    old = arguments(original, old_digest)
    new = arguments(retired, new_digest)
    initial = call(capsys, "ingest", *old)
    assert main(["retire", *new, "--expect-generation", "0" * 64], root=ROOT) == 1
    assert "generation" in capsys.readouterr().err
    empty = call(capsys, "retire", *new, "--expect-generation", initial["generation"])
    assert empty["retired_sources"] == 1
    assert call(capsys, "status", "--db", str(db))["indexed_chunks"] == 0
    assert main(["retire", *old, "--expect-generation", empty["generation"]], root=ROOT) == 1
    assert "retire" in capsys.readouterr().err.lower()
    recovered = call(capsys, "rollback", *old, "--expect-generation", empty["generation"])
    assert recovered["updated_sources"] == 1
    assert recovered["generation"] != initial["generation"]


def test_published_demo_corpus_contains_role_scoped_guide(tmp_path, capsys):
    db = tmp_path / "guide.sqlite"
    common = ("--demo", "--service-corpus", "--db", str(db))
    assert call(capsys, "ingest", *common, "--apply")["updated_sources"] == 4
    for role in ("PM", "SUP"):
        result = call(capsys, "search", *common, "--project", "demo-project",
                      "--role", role, "Hướng dẫn vận hành dự án")
        assert result["status"] == "found"
        assert {item["source"]["source_id"] for item in result["evidence"]} == {
            f"demo.guide.{role.lower()}"
        }


def test_runtime_manifest_requires_approval_flag_and_explicit_database_target(tmp_path, capsys):
    draft, digest = write_manifest(tmp_path, [])
    db = tmp_path / "runtime.sqlite"
    args = ["ingest", "--manifest", str(draft), "--manifest-sha256", digest,
            "--confirm-owner", digest, "--db", str(db), "--apply"]
    assert main(args, root=ROOT) == 1
    assert "runtime_ingestion_approved" in capsys.readouterr().err
    assert not db.exists()

    demo = tmp_path / "unexpected.json"
    assert main(["ingest", "--demo", "--db", str(demo), "--apply"], root=ROOT) == 1
    assert "database path" in capsys.readouterr().err
    assert not demo.exists()


def test_operator_cannot_publish_to_a_database_owned_by_other_app(tmp_path, capsys):
    db = tmp_path / "different-app.sqlite"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE original (name TEXT)")
        connection.execute("INSERT INTO original VALUES ('unchanged')")
    assert main(["ingest", "--demo", "--db", str(db), "--apply"], root=ROOT) == 1
    assert "another application" in capsys.readouterr().err
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT name FROM original").fetchone() == ("unchanged",)
