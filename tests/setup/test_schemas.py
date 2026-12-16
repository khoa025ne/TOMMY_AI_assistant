import asyncio
import json
import socket
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import TypeAdapter

from tommy.contracts.common import ErrorEnvelope
from tommy.contracts.tools import ToolCall
from tommy.contracts.turns import TurnRequest, TurnResponse

ROOT = Path(__file__).resolve().parents[2] / "contracts"


@pytest.mark.parametrize(
    ("model", "alias", "fixture"),
    [
        (TurnRequest, "TurnRequest", "turn-request"),
        (TurnResponse, "TurnResponse", "turn-response"),
        (ToolCall, "ToolCall", "tool-call"),
        (ErrorEnvelope, "ErrorEnvelope", "error"),
    ],
)
def test_contract_fixtures_validate_in_python_and_json_schema(model, alias, fixture):
    data = (ROOT / "fixtures" / f"{fixture}.json").read_text(encoding="utf-8")
    schema = json.loads((ROOT / "schemas" / f"{alias}.json").read_text(encoding="utf-8"))
    TypeAdapter(model).validate_json(data)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(data))


def test_assembled_service_has_no_outbound_provider(monkeypatch, tmp_path):
    from httpx import ASGITransport, AsyncClient

    from tommy.app import create_app
    from tommy.config import Settings

    def forbid(*args, **kwargs):
        pytest.fail("Unexpected network connection")

    async def exercise():
        # The Windows event loop initializes its local wakeup socket before these patches.
        monkeypatch.setattr(socket.socket, "connect", forbid)
        monkeypatch.setattr(socket.socket, "connect_ex", forbid)
        monkeypatch.setattr(socket, "getaddrinfo", forbid)
        app = create_app(Settings(storage_dir=tmp_path))
        transport = ASGITransport(app=app, client=("127.0.0.1", 5300))
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=transport, base_url="http://127.0.0.1:8010") as client,
        ):
            assert (await client.get("/healthz")).status_code == 200
            assert (await client.get("/v1/capabilities")).status_code == 200
            assert (await client.post("/v1/turns", json={})).status_code == 401
            assert (await client.post("/v1/demo/session", json={"preset": "pm"})).status_code == 403

    asyncio.run(exercise())


def test_openapi_declares_bearer_on_protected_routes():
    from tommy.app import create_app

    spec = create_app().openapi()
    assert spec["components"]["securitySchemes"]["TommySession"] == {
        "type": "http",
        "scheme": "bearer",
    }
    for route, method in (
        ("/v1/turns", "post"),
        ("/v1/turns/stream", "post"),
        ("/v1/turns/{turn_id}/cancel", "post"),
        ("/v1/conversations", "get"),
        ("/v1/conversations/{conversation_id}", "get"),
        ("/v1/lab/usage", "get"),
        ("/v1/lab/traces/{trace_id}", "get"),
        ("/v1/lab/knowledge", "get"),
        ("/v1/lab/evaluation", "get"),
    ):
        assert spec["paths"][route][method]["security"] == [{"TommySession": []}]
    assert "security" not in spec["paths"]["/v1/demo/session"]["post"]
