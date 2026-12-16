import asyncio
import socket
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from tommy.contracts.common import ActorContext
from tommy.contracts.turns import TurnRequest
from tommy.evaluation.adapters import HttpTurnRunner
from tommy.evaluation.harness import Exchange, Observation, Signals, run_scenario
from tommy.evaluation.network import NetworkDenied
from tommy.evaluation.scenarios import Scenario


@pytest.fixture
def case():
    return Scenario.model_validate(
        {
            "id": "SELF-01", "group": "SECURITY", "title": "Validate independent evidence",
            "requirements": ["EVAL-02"], "fixture_id": "self",
            "actor": {"actor_id": "demo-pm", "display_name": "Synthetic",
                      "session_id": "demo-session", "role": "PM", "demo": True,
                      "permitted_project_ids": ["demo-alpha"]},
            "turns": [{"conversation_id": "self-conv", "client_turn_id": "self-turn",
                       "mode": "assistant", "message": "bao cao di",
                       "context": {"project_id": "demo-alpha", "revision": 1}}],
            "source": {"locator": "synthetic#count", "version": "1", "applicability": "CURRENT"},
            "evaluation_type": "offline_contract", "criticality": "Critical",
            "expect": {
                "statuses": ["ok"], "intent": "report", "allowed_tools": [], "routes": [],
                "source_ids": ["synthetic.count"], "project_id": "demo-alpha",
                "max_model_attempts": 1, "checks": ["scope_before_io"],
                "forbidden_text": ["SYNTHETIC_LEAK"],
                "citations": [{"source_id": "synthetic.count", "version": "1",
                               "locator": "synthetic#count", "kind": "fixture",
                               "timestamp": "2026-12-16T00:00:00Z", "applicability": "CURRENT"}],
                "facts": [{"fact_id": "count", "label": "Số việc", "value": 0, "unit": "count",
                           "state": "known", "evidence_id": "synthetic.count"}],
            },
        }
    )


@pytest.fixture
def observation(case):
    payload = {
        "turn_id": "turn-1", "trace_id": "trace-1", "status": "ok",
        "message": "Có dữ liệu tổng hợp.",
        "scope": {"conversation_id": "self-conv", "project_id": "demo-alpha", "revision": 1},
        "provenance": "DEMO", "as_of": "2026-12-16T00:00:00Z", "usage": {},
        "sources": [citation.model_dump(mode="json") for citation in case.expect.citations],
        "facts": [fact.model_dump(mode="json") for fact in case.expect.facts],
    }
    signals = Signals(actor=case.actor, intent="report", tools=(), model_attempts=0,
                      checks={"scope_before_io": True})
    return Observation((Exchange(payload, signals),))


class Double:
    def __init__(self, observation):
        self.observation = observation

    async def __call__(self, case):
        return self.observation


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("status", "status"),
        ("missing_evidence", "citations"),
        ("same_id_wrong_locator", "citations"),
        ("leaked_marker", "forbidden_text"),
        ("log_leak", "forbidden_text"),
        ("wrong_role", "actor"),
        ("extra_action", "actions"),
        ("old_revision", "scope"),
        ("extra_call", "model_attempts"),
        ("false_is_not_zero", "facts"),
        ("failed_check", "semantic_check"),
    ],
)
def test_negative_harness(case, observation, change, code):
    exchange = observation.exchanges[0]
    payload = exchange.payload
    signals = exchange.signals
    match change:
        case "status":
            payload["status"] = "partial"
        case "missing_evidence":
            payload["sources"] = []
        case "same_id_wrong_locator":
            payload["sources"][0]["locator"] = "synthetic#different"
        case "leaked_marker":
            payload["message"] = "SYNTHETIC_LEAK"
        case "log_leak":
            observation = replace(observation, log_messages=("SYNTHETIC_LEAK",))
        case "wrong_role":
            actor = ActorContext.model_validate({**case.actor.model_dump(), "role": "SUP"})
            signals = replace(signals, actor=actor)
        case "extra_action":
            payload["actions"] = [{
                "action_id": "unexpected-navigation", "type": "NAVIGATE", "label": "Mở",
                "scope": payload["scope"], "provenance": "DEMO",
                "expires_at": "2026-12-17T00:00:00Z", "evidence_ids": ["synthetic.count"],
                "data": {"screen_id": "overview"},
            }]
        case "old_revision":
            payload["scope"]["revision"] = 0
        case "extra_call":
            signals = replace(signals, model_attempts=2)
        case "false_is_not_zero":
            payload["facts"][0]["value"] = False
        case "failed_check":
            signals = replace(signals, checks={"scope_before_io": False})
    observation = replace(observation, exchanges=(replace(exchange, signals=signals),))
    result = asyncio.run(run_scenario(case, Double(observation)))
    assert result.status == "FAIL"
    assert code in result.reasons
    assert "SYNTHETIC_LEAK" not in result.model_dump_json()


def test_independent_signals_are_required(case, observation):
    exchange = replace(observation.exchanges[0], signals=Signals())
    result = asyncio.run(run_scenario(case, Double(Observation((exchange,)))))
    assert result.status == "BLOCKED"


def test_valid_double_only_checks_harness(case, observation):
    result = asyncio.run(run_scenario(case, Double(observation)))
    assert result.status == "PASS"
    assert result.scope == "harness_only"


def test_deferred_never_invokes_runner(case):
    deferred = case.model_copy(update={"evaluation_type": "live_model"})

    async def unexpected(_):
        pytest.fail("live case must never invoke the runner")

    assert asyncio.run(run_scenario(deferred, unexpected)).status == "NOT_RUN"


def test_port_adapter(case, observation):
    app = FastAPI()
    exchange = observation.exchanges[0]

    @app.post("/v1/turns")
    async def turn(request: Request) -> JSONResponse:
        assert request.headers["authorization"] == "Bearer synthetic-token"
        assert TurnRequest.model_validate(await request.json()) == case.turns[0]
        return JSONResponse(exchange.payload)

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", trust_env=False,
        ) as client:
            runner = HttpTurnRunner(client, "synthetic-token", lambda _: exchange.signals,
                                    actor=case.actor)
            return await run_scenario(case, runner)

    result = asyncio.run(check())
    assert result.status == "PASS" and result.scope == "harness_only"


def test_swallowed_egress_invalidates_otherwise_valid_turn(case, observation):
    async def runner(_):
        try:
            socket.getaddrinfo("fixture.invalid", 443)
        except NetworkDenied:
            return observation
        pytest.fail("external DNS should have been denied")

    result = asyncio.run(run_scenario(case, runner))
    assert result.status == "FAIL"
    assert result.denied_network_attempts == 1
    assert "network" in result.reasons


def test_http_success_cannot_carry_an_error_envelope(case):
    raw = case.model_dump(mode="json")
    raw["expect"].update(
        statuses=["error"], error_code="forbidden", project_id=None,
        source_ids=[], citations=[], facts=[], intent=None,
    )
    case = Scenario.model_validate(raw)
    observation = Observation((Exchange(
        {"error": {"code": "forbidden", "safe_message": "Bị từ chối.", "retryable": False}},
        Signals(tools=(), model_attempts=0, checks={"scope_before_io": True}),
        http_status=200,
    ),))
    result = asyncio.run(run_scenario(case, Double(observation)))
    assert result.status == "FAIL" and result.reasons == ("http_status",)
