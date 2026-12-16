import asyncio
import json
import socket
from collections.abc import AsyncIterator
from dataclasses import replace
from decimal import Decimal
from typing import Any

import httpx
import pytest

from tommy.contracts.common import ErrorCode, Scope
from tommy.contracts.model import (
    BudgetDecision,
    BudgetLimits,
    FinishReason,
    ModelMessage,
    ModelRequest,
)
from tommy.contracts.tools import ToolName
from tommy.contracts.turns import Usage
from tommy.core.model import provider


class Budget:
    def __init__(self, *, allowed: bool = True, limits: BudgetLimits | None = None) -> None:
        self.cancelled = False
        self.allowed = allowed
        self.limits = limits or BudgetLimits()
        self.reservations: list[Decimal | None] = []

    async def reserve_model(self, estimated_vnd: Decimal | None) -> BudgetDecision:
        self.reservations.append(estimated_vnd)
        return BudgetDecision(allowed=self.allowed, reason="fixture")

    async def reserve_tool(self, call_id: str) -> BudgetDecision:
        pytest.fail(f"Provider attempted to reserve tool {call_id}")

    async def reserve_round(self) -> BudgetDecision:
        pytest.fail("Provider attempted to reserve a tool round")

    async def usage(self) -> Usage:
        return Usage()


def model_request(
    mode: provider.OutputMode = "json", *, limits: BudgetLimits | None = None
) -> ModelRequest:
    return ModelRequest(
        provenance="DEMO",
        scope=Scope(conversation_id="demo-dialog", project_id="demo-project", revision=3),
        policy_version="demo-v1",
        policy_instructions="Use only the verified evidence.",
        skill_instructions=("Use short sentences.",),
        visible_context="DEMO visible context",
        messages=(ModelMessage(role="user", text="DEMO synthetic test question"),),
        allowed_tools=(ToolName.GET_PENDING_TASKS,),
        output_mode=mode,
        limits=limits or BudgetLimits(),
    )


@pytest.fixture
def config() -> provider.ProviderConfig:
    return provider.ProviderConfig(
        approved=True,
        base_url="https://demo-provider.invalid/v1",
        model="demo/synthetic-model",
        credential_ref="DEMO_PROVIDER_CREDENTIAL",
        timeout_ms=250,
        capabilities=frozenset({"text", "json", "tool_calls"}),
    )


def resolve_credential(ref: str) -> str | None:
    assert ref == "DEMO_PROVIDER_CREDENTIAL"
    return "demo-synthetic-token"


def response_body(
    *,
    content: str | None = '{"message":"DEMO reply"}',
    finish: str = "stop",
    calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    message = {"role": "assistant", "content": content}
    if calls is not None:
        message["tool_calls"] = calls
    return {"choices": [{"index": 0, "finish_reason": finish, "message": message}]}


def tool_call(name: str = "get_pending_tasks", arguments: str = '{"limit":2}') -> dict[str, Any]:
    return {
        "id": "demo-tool-1",
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def test_disabled() -> None:
    budget = Budget()
    outbound_attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal outbound_attempts
        outbound_attempts += 1
        return httpx.Response(200, json=response_body())

    adapter = provider.ProviderAdapter(transport=httpx.MockTransport(handler))
    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == FinishReason.UNAVAILABLE and outbound_attempts == 0
    assert result.error.code == ErrorCode.UNCONFIGURED
    assert result.usage == Usage()
    assert budget.reservations == []


@pytest.mark.parametrize(
    ("overrides", "error_code"),
    [
        ({"approved": False}, ErrorCode.UNCONFIGURED),
        ({"base_url": "https://user@demo-provider.invalid/v1"}, ErrorCode.UNCONFIGURED),
        ({"base_url": "http://demo-provider.invalid/v1"}, ErrorCode.UNCONFIGURED),
        ({"base_url": "https://demo-provider.invalid/v1?secret=demo"}, ErrorCode.UNCONFIGURED),
        ({"model": " "}, ErrorCode.UNCONFIGURED),
        ({"credential_ref": ""}, ErrorCode.UNCONFIGURED),
        ({"timeout_ms": 0}, ErrorCode.UNCONFIGURED),
        ({"capabilities": frozenset({"text"})}, ErrorCode.UNSUPPORTED),
    ],
)
def test_incomplete_or_unapproved_configuration_stops_before_credentials_and_io(
    config: provider.ProviderConfig, overrides: dict[str, Any], error_code: ErrorCode
) -> None:
    def unexpected(_: object) -> Any:
        pytest.fail("Unapproved capability reached an external dependency")

    budget = Budget()
    adapter = provider.ProviderAdapter(
        replace(config, **overrides),
        transport=httpx.MockTransport(unexpected),
        resolve_credential=unexpected,
    )

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == FinishReason.UNAVAILABLE and result.error.code == error_code
    assert budget.reservations == []


def test_configured_provider_requires_mock_transport(config: provider.ProviderConfig) -> None:
    def unexpected(_: object) -> Any:
        pytest.fail("No credential lookup should run without a mock transport")

    budget = Budget()
    adapter = provider.ProviderAdapter(config, resolve_credential=unexpected)

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == FinishReason.UNAVAILABLE and result.error.code == ErrorCode.UNCONFIGURED
    assert budget.reservations == []


@pytest.mark.parametrize("credential", [None, "", "demo\r\nInjected: value"])
def test_missing_or_invalid_credential_stops_before_attempt(
    config: provider.ProviderConfig, credential: str | None
) -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        pytest.fail("Invalid credential reached transport")

    budget = Budget()
    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(unexpected), resolve_credential=lambda _: credential
    )

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.error.code == ErrorCode.UNCONFIGURED
    assert budget.reservations == []


def test_json_mode_reserves_before_transport_and_uses_only_mock_network(
    config: provider.ProviderConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget = Budget(limits=BudgetLimits(max_output_tokens=98))

    def forbid_socket(*args: object, **kwargs: object) -> None:
        pytest.fail("Provider tried to open a network connection")

    def handler(request: httpx.Request) -> httpx.Response:
        assert budget.reservations == [None]
        assert request.method == "POST"
        assert request.url == "https://demo-provider.invalid/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer demo-synthetic-token"
        body = json.loads(request.content)
        assert body["model"] == "demo/synthetic-model"
        assert body["max_tokens"] == 98
        assert body["stream"] is False
        assert body["response_format"] == {"type": "json_object"}
        assert "tools" not in body
        content = response_body()
        content["usage"] = {"prompt_tokens": 0, "completion_tokens": 8}
        return httpx.Response(200, json=content)

    async def complete() -> Any:
        monkeypatch.setattr(socket.socket, "connect", forbid_socket)
        monkeypatch.setattr(socket.socket, "connect_ex", forbid_socket)
        monkeypatch.setattr(socket, "getaddrinfo", forbid_socket)
        adapter = provider.ProviderAdapter(
            config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
        )
        return await adapter.complete(model_request(), budget)

    result = asyncio.run(complete())

    assert result.finish == FinishReason.COMPLETE
    assert json.loads(result.text) == {"message": "DEMO reply"}
    assert result.usage == Usage(
        model_attempts=1, model_successes=1, input_tokens=0, output_tokens=8
    )


def test_tool_mode_advertises_allowed_schema_and_validates_result(
    config: provider.ProviderConfig,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert "response_format" not in body
        assert len(body["tools"]) == 1
        function = body["tools"][0]["function"]
        assert function["name"] == "get_pending_tasks"
        assert function["parameters"]["properties"]["limit"]["type"] == "integer"
        assert function["parameters"]["properties"]["filter"]["anyOf"][0]["type"] == "object"
        return httpx.Response(
            200, json=response_body(content=None, finish="tool_calls", calls=[tool_call()])
        )

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request("tool_calls"), Budget()))

    assert result.finish == FinishReason.TOOL_CALLS
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].model_dump(mode="json", exclude_none=True) == {
        "call_id": "demo-tool-1",
        "name": "get_pending_tasks",
        "context_revision": 3,
        "arguments": {"limit": 2},
    }
    assert result.usage == Usage(model_attempts=1, model_successes=1)


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, ErrorCode.UPSTREAM_UNAVAILABLE, False),
        (429, ErrorCode.RATE_LIMITED, True),
        (500, ErrorCode.UPSTREAM_UNAVAILABLE, True),
        (307, ErrorCode.UPSTREAM_UNAVAILABLE, False),
    ],
)
def test_upstream_failure_is_redacted_and_charged_once(
    config: provider.ProviderConfig, status: int, code: ErrorCode, retryable: bool
) -> None:
    budget = Budget()
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status, text="demo-provider-secret", headers={"location": "/other"})

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == FinishReason.UNAVAILABLE
    assert result.error.code == code and result.error.retryable is retryable
    assert "demo-provider-secret" not in result.model_dump_json()
    assert result.usage == Usage(model_attempts=1, model_failures=1)
    assert calls == 1 and budget.reservations == [None]


@pytest.mark.parametrize("deadline", [False, True])
def test_transport_and_budget_timeouts_are_typed(
    config: provider.ProviderConfig, deadline: bool
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if deadline:
            await asyncio.sleep(0.1)
            pytest.fail("Budget timeout did not cancel mock transport")
        raise httpx.ReadTimeout("DEMO private detail", request=request)

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(
        adapter.complete(model_request(limits=BudgetLimits(timeout_ms=10)), Budget())
    )

    assert result.finish == FinishReason.UNAVAILABLE and result.error.code == ErrorCode.TIMEOUT
    assert result.error.retryable is True and "DEMO private detail" not in result.model_dump_json()
    assert result.usage == Usage(model_attempts=1, model_failures=1)


@pytest.mark.parametrize(
    ("body", "mode", "code"),
    [
        (None, "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        ({"choices": []}, "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content="  "), "text", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content="not-json"), "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content='{"n": NaN}'), "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content='{"n": 1e999}'), "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content=r'{"message": "\ud800"}'), "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (response_body(content='{"x": 1, "x": 2}'), "json", ErrorCode.UPSTREAM_UNAVAILABLE),
        (
            response_body(content=None, finish="tool_calls", calls=[tool_call("unknown_tool")]),
            "tool_calls",
            ErrorCode.UNSUPPORTED,
        ),
        (
            response_body(content=None, finish="tool_calls", calls=[tool_call("list_projects")]),
            "tool_calls",
            ErrorCode.UNSUPPORTED,
        ),
        (
            response_body(
                content=None, finish="tool_calls", calls=[tool_call(arguments='{"limit": "2"}')]
            ),
            "tool_calls",
            ErrorCode.UPSTREAM_UNAVAILABLE,
        ),
        (
            response_body(content=None, finish="tool_calls", calls=[tool_call(), tool_call()]),
            "tool_calls",
            ErrorCode.UPSTREAM_UNAVAILABLE,
        ),
        (
            response_body(content=None, finish="tool_calls", calls=[tool_call()]),
            "json",
            ErrorCode.UNSUPPORTED,
        ),
    ],
)
def test_malformed_or_disallowed_output_is_never_exposed(
    config: provider.ProviderConfig,
    body: dict[str, Any] | None,
    mode: provider.OutputMode,
    code: ErrorCode,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return (
            httpx.Response(200, content=b"not-json")
            if body is None
            else httpx.Response(200, json=body)
        )

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request(mode), Budget()))

    assert result.finish == FinishReason.ERROR and result.error.code == code
    assert result.text is None and result.tool_calls == ()
    assert result.usage == Usage(model_attempts=1, model_failures=1)


def test_streaming_response_is_disabled(config: provider.ProviderConfig) -> None:
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            pytest.fail("Provider consumed a response stream")
            yield b""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream; charset=utf-8"},
            stream=Stream(),
        )

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request(), Budget()))

    assert result.finish == FinishReason.ERROR and result.error.code == ErrorCode.UNSUPPORTED
    assert result.text is None and result.usage == Usage(model_attempts=1, model_failures=1)


@pytest.mark.parametrize(
    ("allowed", "cancelled", "limits", "finish", "code", "reservations"),
    [
        (False, False, BudgetLimits(), FinishReason.ERROR, ErrorCode.BUDGET_EXHAUSTED, [None]),
        (True, True, BudgetLimits(), FinishReason.CANCELLED, ErrorCode.CANCELLED, []),
        (
            True,
            False,
            BudgetLimits(max_input_bytes=5),
            FinishReason.ERROR,
            ErrorCode.PAYLOAD_TOO_LARGE,
            [],
        ),
    ],
)
def test_budget_denial_and_cancellation_prevent_transport(
    config: provider.ProviderConfig,
    allowed: bool,
    cancelled: bool,
    limits: BudgetLimits,
    finish: FinishReason,
    code: ErrorCode,
    reservations: list[None],
) -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        pytest.fail("Unauthorized model attempt reached transport")

    budget = Budget(allowed=allowed, limits=limits)
    budget.cancelled = cancelled
    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(unexpected), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == finish and result.error.code == code
    assert budget.reservations == reservations
    assert result.usage == Usage()


def test_late_model_response_is_discarded_after_cancellation(
    config: provider.ProviderConfig,
) -> None:
    budget = Budget()

    def handler(_: httpx.Request) -> httpx.Response:
        budget.cancelled = True
        return httpx.Response(200, json=response_body())

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request(), budget))

    assert result.finish == FinishReason.CANCELLED and result.error.code == ErrorCode.CANCELLED
    assert result.text is None and result.tool_calls == () and result.usage.model_attempts == 1


def test_demo_is_explicit_deterministic_and_labelled() -> None:
    adapter = provider.DemoModelAdapter()
    budget = Budget()

    first = asyncio.run(adapter.complete(model_request(), budget))
    second = asyncio.run(adapter.complete(model_request(), budget))

    assert first == second
    assert first.finish == FinishReason.COMPLETE
    assert json.loads(first.text)["message"].startswith("DEMO")
    assert first.usage == Usage(model_attempts=1, model_successes=1, estimated_vnd=Decimal("0"))
    assert budget.reservations == [Decimal("0"), Decimal("0")]


def test_text_mode_keeps_null_usage_unknown_and_omits_reasoning(
    config: provider.ProviderConfig,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)
        assert "response_format" not in sent and "tools" not in sent
        body = response_body(content="DEMO short reply")
        body["usage"] = None
        body["choices"][0]["message"]["reasoning_content"] = "DEMO private reasoning"
        return httpx.Response(200, json=body)

    adapter = provider.ProviderAdapter(
        config, transport=httpx.MockTransport(handler), resolve_credential=resolve_credential
    )

    result = asyncio.run(adapter.complete(model_request("text"), Budget()))

    assert result.finish == FinishReason.COMPLETE and result.text == "DEMO short reply"
    assert result.usage == Usage(model_attempts=1, model_successes=1)
    assert "DEMO private reasoning" not in result.model_dump_json()
