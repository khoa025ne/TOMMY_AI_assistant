import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

BASE = Path(__file__).resolve().parents[2]


def fixture(name):
    path = BASE / "contracts" / "fixtures" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_health_reports_integration_with_demo_disabled(tmp_path):
    from tommy.app import create_app
    from tommy.config import Settings

    with TestClient(
        create_app(Settings(storage_dir=tmp_path)), base_url="http://127.0.0.1:8010", client=("127.0.0.1", 5050)
    ) as client:
        assert client.get("/healthz").json() == {"status": "ok", "stage": "integration"}
        assert all(not item["available"] for item in client.get("/v1/capabilities").json()["items"])


def test_identity_spoof_and_disabled_demo_are_denied(tmp_path):
    from tommy.app import create_app
    from tommy.config import Settings
    from tommy.contracts.turns import TurnRequest

    with pytest.raises(ValidationError):
        TurnRequest.model_validate({**fixture("turn-request"), "role": "SUP"})
    with TestClient(
        create_app(Settings(storage_dir=tmp_path)), base_url="http://127.0.0.1:8010", client=("127.0.0.1", 5050)
    ) as client:
        assert client.post("/v1/turns", json=fixture("turn-request")).status_code == 401
        assert client.post("/v1/demo/session", json={"preset": "pm"}).status_code == 403


@pytest.mark.parametrize(
    "peer, origin",
    [
        ("192.0.2.10", "http://127.0.0.1:5178"),
        ("127.0.0.1", "https://example.invalid"),
        ("127.0.0.1", None),
    ],
)
def test_demo_requires_loopback_and_allowed_origin(peer, origin, tmp_path):
    from tommy.app import create_app
    from tommy.config import Settings

    with TestClient(
        create_app(Settings(demo_enabled=True, storage_dir=tmp_path)),
        base_url="http://127.0.0.1:8010",
        client=(peer, 5050),
    ) as client:
        headers = {"Origin": origin} if origin else {}
        assert (
            client.post("/v1/demo/session", json={"preset": "pm"}, headers=headers).status_code
            == 403
        )


@pytest.mark.parametrize("preset, role", [("pm", "PM"), ("sup", "SUP")])
def test_explicit_demo_server_assignment_and_stale_turn(preset, role, tmp_path):
    from tommy.app import create_app
    from tommy.config import Settings

    with TestClient(
        create_app(Settings(demo_enabled=True, storage_dir=tmp_path)),
        base_url="http://127.0.0.1:8010",
        client=("127.0.0.1", 5050),
    ) as client:
        origin = {"Origin": "http://127.0.0.1:5178"}
        result = client.post("/v1/demo/session", json={"preset": preset}, headers=origin)
        assert result.status_code == 201
        assert result.json()["label"] == "DEMO"
        assert result.json()["actor"]["role"] == role
        headers = {**origin, "Authorization": f"Bearer {result.json()['session_token']}"}
        bad = client.post(
            "/v1/turns", json={**fixture("turn-request"), "actor_id": "spoof"}, headers=headers
        )
        assert bad.status_code == 422
        assert "spoof" not in bad.text
        reply = client.post("/v1/turns", json=fixture("turn-request"), headers=headers)
        assert reply.status_code == 409
        assert reply.json()["error"]["code"] == "stale_context"
        assert client.get("/v1/lab/usage", headers=headers).status_code == 403


def test_time_action_and_scope_are_strict():
    from tommy.contracts.actions import Action
    from tommy.contracts.turns import TurnResponse

    sample = fixture("turn-response")
    assert TurnResponse.model_validate(sample).as_of.utcoffset().total_seconds() == 0
    for bad in ("2026-12-16T10:00:00", "1797390000", 1797390000, "0001-01-01T00:00:00+01:00"):
        with pytest.raises(ValidationError):
            TurnResponse.model_validate({**sample, "as_of": bad})
    action = sample["actions"][0]
    with pytest.raises(ValidationError):
        TypeAdapter(Action).validate_python(
            {**action, "data": {"screen_id": "https://example.invalid"}}
        )
    with pytest.raises(ValidationError):
        mismatched = {**action, "scope": {**action["scope"], "revision": 9}}
        TurnResponse.model_validate({**sample, "actions": [mismatched]})


@pytest.mark.parametrize("context", [{"entity_id": "incident-1"}, {"entity_type": "incident"}])
def test_entity_context_requires_a_complete_reference(context):
    from tommy.contracts.turns import TurnRequest

    with pytest.raises(ValidationError, match="entity_type and entity_id"):
        TurnRequest.model_validate({**fixture("turn-request"), "context": context})


def test_verified_context_cannot_exceed_actor_project_scope():
    from tommy.contracts.common import VerifiedContext

    with pytest.raises(ValidationError, match="outside actor scope"):
        VerifiedContext.model_validate(
            {
                "actor": {
                    "actor_id": "demo-pm",
                    "display_name": "PM Demo",
                    "role": "PM",
                    "session_id": "sample-session",
                    "permitted_project_ids": ["demo-project"],
                    "demo": True,
                },
                "scope": {"conversation_id": "sample-1", "project_id": "other", "revision": 0},
                "verified_at": "2026-12-16T10:00:00+07:00",
            }
        )


def test_verified_response_rejects_fixture_source():
    from tommy.contracts.turns import TurnResponse

    sample = fixture("turn-response")
    with pytest.raises(ValidationError, match="fixture source"):
        TurnResponse.model_validate({**sample, "provenance": "VERIFIED", "actions": []})


@pytest.mark.parametrize("state", ["missing", "unsupported"])
def test_unknown_fact_never_becomes_zero(state):
    from tommy.contracts.common import Fact

    known_zero = fixture("turn-response")["facts"][0]
    assert Fact.model_validate(known_zero).value == 0
    assert Fact.model_validate({**known_zero, "state": state, "value": None}).value is None
    with pytest.raises(ValidationError, match="fact state does not allow a value"):
        Fact.model_validate({**known_zero, "state": state})


def test_draft_only_requires_a_boolean():
    from tommy.contracts.actions import PrefillFormData

    with pytest.raises(ValidationError, match="expected true"):
        PrefillFormData.model_validate(
            {"screen_id": "reports", "draft_title": "A", "draft_notes": "B", "draft_only": 1}
        )


def test_sqlite_works_in_temp_with_fts5(tmp_path):
    from tommy.config import sqlite_engine

    engine = sqlite_engine(tmp_path / "baseline.sqlite3")
    try:
        with engine.begin() as connection:
            assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
            assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
            connection.exec_driver_sql("CREATE VIRTUAL TABLE sample USING fts5(body)")
            connection.exec_driver_sql("INSERT INTO sample VALUES ('tommy offline')")
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM sample WHERE sample MATCH 'tommy'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
