import json
from pathlib import Path

import pytest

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
