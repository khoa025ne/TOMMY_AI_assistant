"""Prompt 2 Independent Adversarial QA Suite — Security, Session Expiry, Isolation, SSRF, SQLi & Catalog Fail-Closed."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from tommy.app import create_app
from tommy.config import DeployProfile, IntegrationProfile, Settings
from tommy.tools.reporting_adapter import validate_egress_url


def _make_server_app(tmp_path: Path):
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
    return create_app(settings)


def test_adversarial_sso_expiry_enforcement_and_malformed_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reproduces & verifies fix for Bug #1 (expired delegated SSO session) and Bug #2 (malformed ttl_seconds/actor_id)."""
    sec_file = tmp_path / "sso_secret"
    sec_file.write_text("adv-test-secret-001\n", encoding="utf-8")
    monkeypatch.setenv("TOMMY_INTERNAL_SSO_SECRET_FILE", str(sec_file))
    hdr = {"X-Tommy-Internal-Secret": "adv-test-secret-001"}
    pid = "11111111-1111-4111-8111-111111111111"

    app = _make_server_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:18010") as client:
        # Malformed ttl_seconds -> clean 400 (never 500)
        for bad_ttl in ("not-an-int", True, 12.5):
            r_bad = client.post(
                "/v1/internal/sso/sessions",
                headers=hdr,
                json={"actor_id": "u1", "display_name": "PM", "role": "PM", "projects": [], "ttl_seconds": bad_ttl},
            )
            assert r_bad.status_code == 400

        # Control-char / oversized actor_id -> clean 400
        assert (
            client.post(
                "/v1/internal/sso/sessions",
                headers=hdr,
                json={"actor_id": "u1\r\nInjected: 1", "display_name": "PM", "role": "PM", "projects": []},
            ).status_code
            == 400
        )

        # Register valid session, then expire it server-side -> get_session MUST return 401 and evict!
        r_ok = client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={
                "actor_id": "pm-exp",
                "display_name": "PM Exp",
                "role": "PM",
                "projects": [{"projectId": pid, "name": "P1"}],
                "ttl_seconds": 60,
            },
        )
        assert r_ok.status_code == 200
        tok = r_ok.json()["session_token"]
        assert client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok}"}, json={"project_id": pid}).status_code == 200

        # Force expiry into the past and verify immediate 401 rejection + eviction
        rec = app.state.runtime.live_gateway._sessions[tok]
        rec.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        r_exp = client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok}"}, json={"project_id": pid})
        assert r_exp.status_code == 401
        assert tok not in app.state.runtime.live_gateway._sessions


def test_adversarial_cross_session_cross_project_sqli_and_forged_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify strict isolation between concurrent PM/SUP sessions, SQLi payloads, and forged tokens."""
    sec_file = tmp_path / "sso_secret"
    sec_file.write_text("adv-test-secret-002\n", encoding="utf-8")
    monkeypatch.setenv("TOMMY_INTERNAL_SSO_SECRET_FILE", str(sec_file))
    hdr = {"X-Tommy-Internal-Secret": "adv-test-secret-002"}
    p1 = "11111111-1111-4111-8111-111111111111"
    p2 = "22222222-2222-4222-8222-222222222222"

    app = _make_server_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:18010") as client:
        tok_a = client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={"actor_id": "pm-a", "display_name": "PM A", "role": "PM", "projects": [{"projectId": p1, "name": "P1"}]},
        ).json()["session_token"]
        tok_b = client.post(
            "/v1/internal/sso/sessions",
            headers=hdr,
            json={"actor_id": "sup-b", "display_name": "SUP B", "role": "SUPERVISOR", "projects": [{"projectId": p2, "name": "P2"}]},
        ).json()["session_token"]

        # Cross-project access strictly blocked (403)
        assert client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok_a}"}, json={"project_id": p2}).status_code == 403
        assert client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok_b}"}, json={"project_id": p1}).status_code == 403

        # SQL injection & path traversal in project_id strictly rejected (400)
        for bad_pid in ("' OR '1'='1", "../../etc/passwd", "00000000-0000-0000-0000-000000000000"):
            r_sqli = client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok_a}"}, json={"project_id": bad_pid})
            assert r_sqli.status_code == 400

        # Forged / empty Bearer tokens rejected (401)
        for bad_tok in ("rg_forged_token", "eyJhbGciOiJIUzI1NiJ9.fake.sig", ""):
            r_forg = client.post("/v1/live/project", headers={"Authorization": f"Bearer {bad_tok}"}, json={"project_id": p1})
            assert r_forg.status_code == 401

        # Revoking Session A does NOT affect Session B
        assert client.post("/v1/internal/sso/sessions/revoke", headers=hdr, json={"session_token": tok_a}).status_code == 200
        assert client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok_a}"}, json={"project_id": p1}).status_code == 401
        assert client.post("/v1/live/project", headers={"Authorization": f"Bearer {tok_b}"}, json={"project_id": p2}).status_code == 200


def test_adversarial_ssrf_allowlist_and_32_empty_role_gets_fail_closed() -> None:
    """Verify SSRF egress blocklist and confirm all 32 empty-role GETs in full_tool_catalog.json stay fail-closed."""
    for bad_url in (
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:1433/admin",
        "file:///etc/passwd",
        "https://evil.example.com/api/v1/projects",
    ):
        with pytest.raises(ValueError):
            validate_egress_url(bad_url)

    catalog = json.loads((ROOT / "src" / "tommy" / "tools" / "full_tool_catalog.json").read_text(encoding="utf-8"))
    tools = catalog["tools"]
    assert len(tools) == 125
    empty_role_gets = [t for t in tools if str(t.get("method", "")).upper() == "GET" and not t.get("roles")]
    assert len(empty_role_gets) == 32
    # Confirm none of the 32 empty-role GETs is falsely marked as APPROVED_LIVE_CONTRACT
    for t in empty_role_gets:
        assert t.get("role_source") != "APPROVED_LIVE_CONTRACT"
        assert not t.get("live_operation")
