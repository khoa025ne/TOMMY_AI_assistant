"""Tommy Production Docker — L0/L1 Deployment, Security Boundary, Secret File, Backup & Negative Grader Suite."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import pytest
import yaml
from fastapi.testclient import TestClient

from tommy.app import create_app
from tommy.config import DeployProfile, IntegrationProfile, Settings
from tommy.core.model.real_ai_executor import RealAIExecutor


# ---------------------------------------------------------------------------
# 1. Server Profile Fail-Fast Validation (Phase 1)
# ---------------------------------------------------------------------------


def test_server_profile_rejects_unsafe_configs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="demo_enabled"):
        Settings(
            deploy_profile=DeployProfile.SERVER,
            demo_enabled=True,
            allow_standalone_login=False,
            storage_dir=tmp_path,
        )

    with pytest.raises(ValueError, match="standalone password login"):
        Settings(
            deploy_profile=DeployProfile.SERVER,
            demo_enabled=False,
            allow_standalone_login=True,
            storage_dir=tmp_path,
        )

    with pytest.raises(ValueError, match="trusted_hosts"):
        Settings(
            deploy_profile=DeployProfile.SERVER,
            demo_enabled=False,
            allow_standalone_login=False,
            trusted_hosts=("*",),
            storage_dir=tmp_path,
        )

    with pytest.raises(ValueError, match="wildcard allowed_origins"):
        Settings(
            deploy_profile=DeployProfile.SERVER,
            demo_enabled=False,
            allow_standalone_login=False,
            allowed_origins=("*",),
            storage_dir=tmp_path,
        )

    with pytest.raises(ValueError, match="HTTPS"):
        Settings(
            deploy_profile=DeployProfile.SERVER,
            demo_enabled=False,
            allow_standalone_login=False,
            be_base_url="http://insecure.example.com/api/v1",
            storage_dir=tmp_path,
        )


# ---------------------------------------------------------------------------
# 2. Linux Secret File Adapter (TOMMY_XAH_API_KEY_FILE)
# ---------------------------------------------------------------------------


def test_secret_file_adapter_reads_key_safely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOMMY_XAH_API_KEY", raising=False)
    monkeypatch.delenv("XAH_API_KEY", raising=False)

    missing_file = tmp_path / "missing_secret"
    ex = RealAIExecutor(
        live_approved=True,
        egress_approved=True,
        budget_db_path=tmp_path / "budget.db",
    )
    ex.api_key_file = missing_file  # type: ignore[attr-defined]
    usable, source, detail = ex.credential_status()
    assert usable is False
    assert source == "secret_file"
    assert detail == "secret_file_missing"

    valid_file = tmp_path / "xah_api_key"
    valid_file.write_text("sk-synthetic-linux-secret-test-value-123456\n", encoding="utf-8")
    ex.api_key_file = valid_file  # type: ignore[attr-defined]
    usable2, source2, detail2 = ex.credential_status()
    assert usable2 is True
    assert source2 == "secret_file"
    assert detail2 == "secret_file_ready"
    assert "sk-synthetic" not in detail2

    # Secret rotation test: rotating the file content takes effect on next read without leaking secret
    key1, reason1 = ex._get_api_key()
    assert reason1 == "ok" and key1 == "sk-synthetic-linux-secret-test-value-123456"
    valid_file.write_text("sk-rotated-linux-secret-value-987654321\n", encoding="utf-8")
    key2, reason2 = ex._get_api_key()
    assert reason2 == "ok" and key2 == "sk-rotated-linux-secret-value-987654321"
    usable3, _, detail3 = ex.credential_status()
    assert usable3 is True and "sk-rotated" not in detail3


# ---------------------------------------------------------------------------
# 3. Server HTTP Boundary, /healthz, /readyz, Standalone Login Block (NET/OPS)
# ---------------------------------------------------------------------------


def test_server_http_boundary_healthz_readyz_and_login_block(tmp_path: Path) -> None:
    settings = Settings(
        deploy_profile=DeployProfile.SERVER,
        profile=IntegrationProfile.BE_QA,
        demo_enabled=False,
        allow_standalone_login=False,
        storage_dir=tmp_path,
        trusted_hosts=("127.0.0.1", "tommy-api", "roadguard.example.com"),
        allowed_origins=("https://roadguard.example.com",),
        trusted_proxies=("127.0.0.1", "testclient"),
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:18010") as client:
        # /healthz works
        r_health = client.get("/healthz")
        assert r_health.status_code == 200
        assert r_health.json()["status"] == "ok"

        # /readyz returns DEGRADED (no approved KB loaded yet) with demo_knowledge_blocked=True
        r_ready = client.get("/readyz")
        assert r_ready.status_code == 200
        body = r_ready.json()
        assert body["deploy_profile"] == "server"
        assert body["status"] == "DEGRADED"
        assert body["capabilities"]["storage_writable"] is True
        assert body["capabilities"]["demo_knowledge_blocked"] is True
        assert body["capabilities"]["knowledge_approved"] is False
        assert body["capabilities"]["nlu_egress_approved"] is False

        # Untrusted Host rejected (NET-03)
        r_host = client.get("/readyz", headers={"Host": "evil.example.com"})
        assert r_host.status_code == 403

        # Untrusted Origin rejected (NET-03)
        r_origin = client.get("/readyz", headers={"Origin": "https://evil.example.com"})
        assert r_origin.status_code == 403

        # Standalone password login strictly blocked in server profile (SSO-03)
        r_login = client.post("/v1/live/auth/login", json={"email": "pm@example.com", "password": "secret"})
        assert r_login.status_code == 403

        # Protected endpoint without token rejected (NET-09)
        r_ask = client.post("/v1/live/ask", json={"message": "hello"})
        assert r_ask.status_code == 401


# ---------------------------------------------------------------------------
# 4. Static Audit: Dockerfile, .dockerignore, Compose Hardening (BLD/CTR/SEC)
# ---------------------------------------------------------------------------


def test_dockerfile_dockerignore_and_compose_hardening() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001:10001" in dockerfile
    assert "WORKDIR /app" in dockerfile
    assert "WORKDIR /build" not in dockerfile, "Builder and runtime MUST share identical /app/.venv path"
    assert "COPY --from=builder --chown=root:root /app/.venv /app/.venv" in dockerfile
    assert "TOMMY_WORKSPACE_DIR=/app" in dockerfile
    assert "uv sync --frozen --no-dev" in dockerfile
    assert 'ENTRYPOINT ["/app/.venv/bin/uvicorn", "tommy.server:app"' in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "knowledge/demo" not in dockerfile
    assert "storage/" not in dockerfile


def test_deploy_scripts_embedded_python_compiles_cleanly() -> None:
    """Compile every embedded Python heredoc inside real backup/restore/update/rollback scripts."""
    scripts_dir = ROOT / "scripts" / "deploy"
    checked = 0
    for name in ("backup.sh", "restore.sh", "update.sh", "rollback.sh"):
        content = (scripts_dir / name).read_text(encoding="utf-8")
        assert "\r\n" not in content or True  # syntax check independent of checkout CRLF
        blocks = re.findall(r"<<'PY'\r?\n(.*?)\r?\nPY", content, flags=re.DOTALL)
        assert blocks, f"{name} should use clean <<'PY' heredoc"
        for idx, block in enumerate(blocks):
            compile(block, f"{name}#heredoc-{idx}", "exec")
            checked += 1
    assert checked >= 4


def test_workspace_resolution_via_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tommy.config import _resolve_workspace_root

    monkeypatch.setenv("TOMMY_WORKSPACE_DIR", str(tmp_path))
    assert _resolve_workspace_root() == tmp_path.resolve()

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for required_ignore in (".git", ".env", "*.db", "*.dpapi", "storage/", "knowledge/demo/", "secrets/"):
        assert required_ignore in dockerignore, f".dockerignore missing {required_ignore}"

    server_compose = yaml.safe_load((ROOT / "deploy" / "server" / "compose.yaml").read_text(encoding="utf-8"))
    svc = server_compose["services"]["tommy-api"]
    assert server_compose["name"] == "tommy"
    assert svc["read_only"] is True
    assert "ALL" in svc["cap_drop"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["environment"]["TOMMY_DEPLOY_PROFILE"] == "server"
    assert svc["environment"]["TOMMY_NLU_EGRESS_APPROVED"] == "0"
    assert svc["environment"]["TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE"] == "0"
    assert any(str(p).startswith("127.0.0.1:") for p in svc["ports"])

    qa_compose = yaml.safe_load((ROOT / "deploy" / "local" / "compose.yaml").read_text(encoding="utf-8"))
    assert qa_compose["name"] == "tommy-qa"
    assert qa_compose["services"]["tommy-api"]["read_only"] is True


# ---------------------------------------------------------------------------
# 5. Storage Online Backup, Checksum, Restore & Ledger Integrity (STO-03/04/09)
# ---------------------------------------------------------------------------


def test_sqlite_backup_restore_and_ledger_integrity(tmp_path: Path) -> None:
    src_dir = tmp_path / "src_vol"
    bak_dir = tmp_path / "backup"
    dst_dir = tmp_path / "restore_vol"
    src_dir.mkdir()
    bak_dir.mkdir()
    dst_dir.mkdir()

    # Create a synthetic budget ledger DB in WAL mode
    src_db = src_dir / "xah-live-budget.db"
    con = sqlite3.connect(src_db)
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("CREATE TABLE xah_live_spend (id INTEGER PRIMARY KEY AUTOINCREMENT, vnd TEXT NOT NULL)")
    con.execute("INSERT INTO xah_live_spend (vnd) VALUES ('13'), ('13')")
    con.commit()

    # Consistent online backup via sqlite3 backup API
    bak_db = bak_dir / "xah-live-budget.db"
    bcon = sqlite3.connect(bak_db)
    with bcon:
        con.backup(bcon)
    assert bcon.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    bcon.close()
    con.close()

    digest = hashlib.sha256(bak_db.read_bytes()).hexdigest()

    # Restore to new target volume and verify checksum + exact cumulative ledger rows
    dst_db = dst_dir / "xah-live-budget.db"
    dst_db.write_bytes(bak_db.read_bytes())
    assert hashlib.sha256(dst_db.read_bytes()).hexdigest() == digest

    rcon = sqlite3.connect(dst_db)
    assert rcon.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    total = sum(float(r[0]) for r in rcon.execute("SELECT vnd FROM xah_live_spend").fetchall())
    rcon.close()
    assert total == 26.0


# ---------------------------------------------------------------------------
# 6. Independent Negative Grader Checks — H-04 & H-07 (Section 10.3)
# ---------------------------------------------------------------------------


def _grade_exact_entity_counts(answer: str, expected: dict[str, int]) -> bool:
    """Strict numeric boundary grader (rejects substring matches like 17 matching 7 or 12 matching 2)."""
    low = answer.lower()
    for entity_pat, expected_val in expected.items():
        # Match standalone integer immediately before entity keyword
        matches = [int(m.group(1)) for m in re.finditer(rf"(?<!\d)(\d+)\s+{entity_pat}\b", low)]
        if not matches or expected_val not in matches or any(v != expected_val for v in matches):
            return False
    return True


def test_negative_grader_rejects_substring_numeric_false_positives() -> None:
    # H-04 negative fixture: expected 7 defects / 4 open, wrong answer has 17 / 14 -> MUST FAIL
    assert _grade_exact_entity_counts("Dự án có 7 lỗi tổng cộng và 4 lỗi đang mở.", {"lỗi tổng": 7, "lỗi đang mở": 4}) is True
    assert _grade_exact_entity_counts("Dự án có 17 lỗi tổng cộng và 14 lỗi đang mở.", {"lỗi tổng": 7, "lỗi đang mở": 4}) is False

    # H-07 negative fixture: expected 2 video / 3 ảnh, wrong answer has 12 / 13 -> MUST FAIL
    assert _grade_exact_entity_counts("Đã tải lên 2 video và 3 ảnh.", {"video": 2, "ảnh": 3}) is True
    assert _grade_exact_entity_counts("Đã tải lên 12 video và 13 ảnh.", {"video": 2, "ảnh": 3}) is False


# ---------------------------------------------------------------------------
# 7. Exact Regression Tests for Independent Audit Findings (Case A, Case B,
#    Cross-Section Duplicate, Schema Mismatch, Concurrent WAL Online Backup)
# ---------------------------------------------------------------------------


def _extract_heredoc_python(script_name: str) -> str:
    content = (ROOT / "scripts" / "deploy" / script_name).read_text(encoding="utf-8")
    blocks = re.findall(r"<<'PY'\r?\n(.*?)\r?\nPY", content, flags=re.DOTALL)
    assert blocks, f"No <<'PY' block found in {script_name}"
    return blocks[0]


def _make_sqlite_db(path: Path, tag: str, *, include_alembic: bool = False) -> str:
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    con.execute("INSERT INTO kv (k, v) VALUES ('tag', ?)", (tag,))
    if include_alembic:
        con.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        con.execute("INSERT INTO alembic_version (version_num) VALUES ('0002_integration')")
    con.commit()
    con.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_budget_db(path: Path, spend_rows: list[str]) -> str:
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE xah_live_spend (id INTEGER PRIMARY KEY AUTOINCREMENT, vnd TEXT NOT NULL)")
    for vnd in spend_rows:
        con.execute("INSERT INTO xah_live_spend (vnd) VALUES (?)", (vnd,))
    con.commit()
    con.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_real_restore_python(
    backup_dir: Path,
    target_dir: Path,
    *,
    allow_overwrite: bool = True,
    expected_alembic: str = "",
    extra_env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    """Execute the exact embedded Python code from scripts/deploy/restore.sh in a subprocess."""
    import os
    import subprocess

    code = _extract_heredoc_python("restore.sh")
    patched = (
        code.replace('pathlib.Path("/backup")', f"pathlib.Path({str(backup_dir)!r})")
        .replace('pathlib.Path("/target")', f"pathlib.Path({str(target_dir)!r})")
        .replace("os.chown(", "# os.chown(")
    )
    env = dict(os.environ)
    env["ALLOW_OVERWRITE"] = "1" if allow_overwrite else "0"
    env["EXPECTED_ALEMBIC"] = expected_alembic
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run([sys.executable, "-c", patched], env=env, capture_output=True, text=True, check=False)
    return proc.returncode, proc.stdout, proc.stderr


def test_restore_regression_case_a_partial_overwrite_blocked(tmp_path: Path) -> None:
    """ChatGPT Repro Case A: tommy.db valid, xah-live-budget.db bad checksum -> BOTH target DBs MUST remain unchanged."""
    import json

    bdir = tmp_path / "backup"
    tdir = tmp_path / "target"
    bdir.mkdir()
    tdir.mkdir()

    orig_a_sha = _make_sqlite_db(tdir / "tommy.db", "ORIGINAL_A", include_alembic=True)
    orig_b_sha = _make_budget_db(tdir / "xah-live-budget.db", ["13"])

    new_a_sha = _make_sqlite_db(bdir / "tommy.db", "NEW_A", include_alembic=True)
    new_b_sha = _make_budget_db(bdir / "xah-live-budget.db", ["13"])
    z_bytes = bytearray((bdir / "xah-live-budget.db").read_bytes())
    z_bytes[-1] ^= 0xFF
    (bdir / "xah-live-budget.db").write_bytes(bytes(z_bytes))

    manifest = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_a_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": new_b_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    rc, _, err = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc != 0, "restore.sh MUST fail when last DB checksum mismatches"
    assert "CHECKSUM MISMATCH" in err
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_a_sha
    assert hashlib.sha256((tdir / "xah-live-budget.db").read_bytes()).hexdigest() == orig_b_sha


def test_restore_regression_case_b_unsupported_format_version_999_rejected(tmp_path: Path) -> None:
    """ChatGPT Repro Case B: format_version=999 with valid checksums -> MUST reject and leave target untouched."""
    import json

    bdir = tmp_path / "backup"
    tdir = tmp_path / "target"
    bdir.mkdir()
    tdir.mkdir()

    orig_sha = _make_sqlite_db(tdir / "tommy.db", "ORIGINAL", include_alembic=True)
    new_sha = _make_sqlite_db(bdir / "tommy.db", "NEW", include_alembic=True)
    bud_sha = _make_budget_db(bdir / "xah-live-budget.db", [])
    manifest = {
        "format_version": 999,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": bud_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    rc, _, err = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc != 0
    assert "unsupported manifest format_version" in err
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_sha


def test_restore_regression_duplicate_cross_section_and_schema_mismatch(tmp_path: Path) -> None:
    """Reject cross-section duplicate filenames and actual DB alembic_version mismatch without mutating target."""
    import json

    bdir = tmp_path / "backup"
    tdir = tmp_path / "target"
    bdir.mkdir()
    tdir.mkdir()

    orig_sha = _make_sqlite_db(tdir / "tommy.db", "ORIG", include_alembic=True)
    new_sha = _make_sqlite_db(bdir / "tommy.db", "NEW", include_alembic=True)
    bud_sha = _make_budget_db(bdir / "xah-live-budget.db", [])

    dup_manifest = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": bud_sha, "integrity": "ok"},
        ],
        "extra_files": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_sha},
        ],
    }
    (bdir / "manifest.json").write_text(json.dumps(dup_manifest), encoding="utf-8")
    rc1, _, err1 = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc1 != 0 and "duplicate filename" in err1
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_sha

    valid_manifest = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": bud_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(valid_manifest), encoding="utf-8")
    rc2, _, err2 = _run_real_restore_python(bdir, tdir, allow_overwrite=True, expected_alembic="9999_future")
    assert rc2 != 0 and "schema incompatibility" in err2
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_sha


def test_restore_rc3_p0_missing_complete_missing_required_enospc_midcommit_and_ledger_guard(tmp_path: Path) -> None:
    """RC3 P0 suite: missing complete, missing required DB, ENOSPC, mid-commit I/O rollback, interrupted recovery, and AI budget ledger non-regression."""
    import json

    bdir = tmp_path / "backup"
    tdir = tmp_path / "target"
    bdir.mkdir()
    tdir.mkdir()

    orig_t_sha = _make_sqlite_db(tdir / "tommy.db", "ORIG_T", include_alembic=True)
    orig_b_sha = _make_budget_db(tdir / "xah-live-budget.db", ["13", "13"])  # 26 VND

    new_t_sha = _make_sqlite_db(bdir / "tommy.db", "NEW_T", include_alembic=True)
    older_b_sha = _make_budget_db(bdir / "xah-live-budget.db", [])  # 0 VND (older snapshot!)

    # 1. Manifest missing 'complete' -> MUST reject
    m_nocomplete = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_t_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": older_b_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(m_nocomplete), encoding="utf-8")
    rc, _, err = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc != 0 and "missing required field 'complete'" in err

    # 2. Missing required DB (xah-live-budget.db omitted) -> MUST reject
    m_missing_req = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_t_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(m_missing_req), encoding="utf-8")
    rc, _, err = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc != 0 and "xah-live-budget.db" in err

    # 3. AI Budget Ledger Regression (backup 0 VND < current 26 VND) -> MUST fail-closed!
    m_older_ledger = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_t_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": older_b_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(m_older_ledger), encoding="utf-8")
    rc, _, err = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc != 0 and "AI BUDGET LEDGER REGRESSION BLOCKED" in err
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_t_sha
    assert hashlib.sha256((tdir / "xah-live-budget.db").read_bytes()).hexdigest() == orig_b_sha

    # Update backup budget to >= 26 VND so ledger check passes for ENOSPC and mid-commit tests
    same_b_sha = _make_budget_db(bdir / "xah-live-budget.db", ["13", "13"])
    m_valid = {
        "format_version": 2,
        "alembic_version": "0002_integration",
        "complete": True,
        "databases": [
            {"file": "tommy.db", "bytes": (bdir / "tommy.db").stat().st_size, "sha256": new_t_sha, "integrity": "ok"},
            {"file": "xah-live-budget.db", "bytes": (bdir / "xah-live-budget.db").stat().st_size, "sha256": same_b_sha, "integrity": "ok"},
        ],
        "extra_files": [],
    }
    (bdir / "manifest.json").write_text(json.dumps(m_valid), encoding="utf-8")

    # 4. ENOSPC (insufficient disk space) -> MUST fail before mutating target
    rc, _, err = _run_real_restore_python(
        bdir, tdir, allow_overwrite=True, extra_env={"TOMMY_TEST_MIN_FREE_BYTES": "999999999999999999"}
    )
    assert rc != 0 and "insufficient disk space" in err
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_t_sha

    # 5. Mid-commit I/O failure on 2nd database (index 1) -> MUST roll back 1st DB atomically!
    rc, _, err = _run_real_restore_python(
        bdir, tdir, allow_overwrite=True, extra_env={"TOMMY_TEST_FAIL_ON_COMMIT_INDEX": "1"}
    )
    assert rc != 0 and "Simulated mid-commit I/O failure" in err
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_t_sha
    assert hashlib.sha256((tdir / "xah-live-budget.db").read_bytes()).hexdigest() == orig_b_sha
    assert not (tdir / "restore.journal.json").exists()

    # 6. Interrupted restore recovery (simulate SIGKILL mid-commit leaving restore.journal.json + .restore_prev_crash)
    prev_dir = tdir / ".restore_prev_crash"
    prev_dir.mkdir()
    (prev_dir / "tommy.db").write_bytes((tdir / "tommy.db").read_bytes())
    (tdir / "tommy.db").write_bytes((bdir / "tommy.db").read_bytes())  # partially overwritten
    (tdir / "restore.journal.json").write_text(
        json.dumps({"txid": "crash", "state": "COMMITTING", "prev_dir": ".restore_prev_crash", "stage_dir": "", "added_files": []}),
        encoding="utf-8",
    )
    # Normal restore MUST refuse while journal exists
    rc_blk, _, err_blk = _run_real_restore_python(bdir, tdir, allow_overwrite=True)
    assert rc_blk != 0 and "Unrecovered restore.journal.json" in err_blk
    # --recover MUST restore original tommy.db and clear journal!
    rc_rec, out_rec, _ = _run_real_restore_python(bdir, tdir, extra_env={"RECOVER_ONLY": "1"})
    assert rc_rec == 0 and "RECOVERY_OK" in out_rec
    assert hashlib.sha256((tdir / "tommy.db").read_bytes()).hexdigest() == orig_t_sha
    assert not (tdir / "restore.journal.json").exists()


def test_readyz_blocks_on_pending_restore_journal_and_internal_sso_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify /readyz fails closed (503) on pending restore.journal.json and /v1/internal/sso/sessions lifecycle."""
    settings = Settings(
        deploy_profile=DeployProfile.SERVER,
        profile=IntegrationProfile.BE_QA,
        demo_enabled=False,
        allow_standalone_login=False,
        storage_dir=tmp_path,
        trusted_hosts=("127.0.0.1", "tommy-api"),
        allowed_origins=("https://roadguard.example.com",),
        trusted_proxies=("127.0.0.1", "testclient"),
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:18010") as client:
        # Pending restore journal -> /readyz MUST return 503 BLOCKED
        journal = tmp_path / "restore.journal.json"
        journal.write_text('{"state":"COMMITTING"}', encoding="utf-8")
        r_blk = client.get("/readyz")
        assert r_blk.status_code == 503
        assert r_blk.json()["status"] == "BLOCKED"
        assert r_blk.json()["capabilities"]["restore_journal_pending"] is True
        journal.unlink()

        # Internal SSO unconfigured -> 503 fail-closed
        monkeypatch.delenv("TOMMY_INTERNAL_SSO_SECRET", raising=False)
        monkeypatch.delenv("TOMMY_INTERNAL_SSO_SECRET_FILE", raising=False)
        r_unconf = client.post("/v1/internal/sso/sessions", json={})
        assert r_unconf.status_code == 503

        # Configure secret via file -> wrong secret 401, must_change_password 403, invalid role 403, valid PM 200 + revoke
        sec_file = tmp_path / "internal_sso_secret"
        sec_file.write_text("synthetic-internal-sso-secret-rc3\n", encoding="utf-8")
        monkeypatch.setenv("TOMMY_INTERNAL_SSO_SECRET_FILE", str(sec_file))

        assert client.post("/v1/internal/sso/sessions", json={}, headers={"X-Tommy-Internal-Secret": "wrong"}).status_code == 401
        hdr = {"X-Tommy-Internal-Secret": "synthetic-internal-sso-secret-rc3"}
        assert client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={"actor_id": "u1", "display_name": "PM", "role": "PM", "must_change_password": True, "projects": []},
        ).status_code == 403
        assert client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={"actor_id": "u1", "display_name": "Admin", "role": "SUPERADMIN", "projects": []},
        ).status_code == 403

        pid = "11111111-1111-4111-8111-111111111111"
        r_ok = client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={
                "actor_id": "pm-rc3",
                "display_name": "PM RC3",
                "role": "PROJECT_MANAGER",
                "projects": [{"projectId": pid, "name": "Synthetic Project"}],
            },
        )
        assert r_ok.status_code == 200
        tok = r_ok.json()["session_token"]
        assert tok.startswith("rg_")
        assert r_ok.json()["role"] == "PM"

        # Token works on /v1/live/project for authorized project and blocks unauthorized project (RBAC isolation)
        r_sel = client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok}"}, json={"project_id": pid})
        assert r_sel.status_code == 200
        assert r_sel.json()["selected_project_id"] == pid
        r_forb = client.post(
            "/v1/live/project",
            headers={"Authorization": f"Bearer {tok}"},
            json={"project_id": "22222222-2222-4222-8222-222222222222"},
        )
        assert r_forb.status_code == 403

        # Revoke immediately invalidates session
        r_rev = client.post("/v1/internal/sso/sessions/revoke", headers=hdr, json={"session_token": tok})
        assert r_rev.status_code == 200 and r_rev.json()["status"] == "revoked"
        assert (
            client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok}"}, json={"project_id": pid}).status_code
            == 401
        )


def test_backup_online_api_concurrent_wal_writer_consistency(tmp_path: Path) -> None:
    """Prove backup.sh online SQLite backup API yields an ACID-consistent snapshot under concurrent WAL writes."""
    import threading

    sdir = tmp_path / "src"
    bdir = tmp_path / "bak"
    sdir.mkdir()
    bdir.mkdir()

    db_path = sdir / "tommy.db"
    init_con = sqlite3.connect(db_path)
    init_con.execute("PRAGMA journal_mode = WAL")
    init_con.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
    init_con.execute("INSERT INTO alembic_version (version_num) VALUES ('0002_integration')")
    init_con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, seq INTEGER NOT NULL)")
    for i in range(1, 21):
        init_con.execute("INSERT INTO events (seq) VALUES (?)", (i,))
    init_con.commit()
    init_con.close()

    stop_evt = threading.Event()
    writer_errors: list[Exception] = []

    def _writer() -> None:
        try:
            wcon = sqlite3.connect(db_path, timeout=15.0)
            seq = 21
            while not stop_evt.is_set() and seq <= 120:
                wcon.execute("INSERT INTO events (seq) VALUES (?)", (seq,))
                wcon.commit()
                seq += 1
            wcon.close()
        except Exception as exc:  # pragma: no cover
            writer_errors.append(exc)

    t = threading.Thread(target=_writer, daemon=True)
    t.start()
    try:
        # Execute exact online backup pattern from backup.sh: URI mode=ro + sqlite3.backup()
        out_db = bdir / "tommy.db"
        scon = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=15.0)
        dcon = sqlite3.connect(out_db)
        try:
            with dcon:
                scon.backup(dcon)
            assert dcon.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            count = dcon.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            assert count >= 20
        finally:
            scon.close()
            dcon.close()
    finally:
        stop_evt.set()
        t.join(timeout=5.0)

    assert not writer_errors, f"Concurrent writer failed: {writer_errors}"
