"""Run the original evaluation cases with the actual API and isolated synthetic storage."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI

from tommy.app import create_app
from tommy.config import Settings
from tommy.contracts.common import ActorContext, ContextInput, Mode, Scope, VerifiedContext
from tommy.contracts.http import Health
from tommy.contracts.model import RequestBudget, RetrievalQuery, SkillPlan
from tommy.contracts.storage import TraceEvent, UsageReport
from tommy.contracts.tools import ToolCall, ToolName, ToolResult
from tommy.contracts.turns import TurnRequest
from tommy.core.model.provider import ProviderAdapter
from tommy.core.storage.repositories import SQLiteUsageStore
from tommy.knowledge.retrieval import SearchResult, SQLiteRetriever
from tommy.runtime import DemoAuthority, LocalPlanner, LocalRuntime, LocalTools
from tommy.tools.capabilities import DEMO_PROJECT, is_demo_actor

from .harness import Exchange, MissingObservation, Observation, Signals
from .network import offline_network
from .scenarios import Scenario, Suite
from .suite import LocalComposition

ORIGIN = "http://127.0.0.1:8010"


@dataclass
class Captured:
    actor: ActorContext | None = None
    scope: Scope | None = None
    intent: str | None = None
    tools: list[ToolName] = field(default_factory=list)
    sources: dict[str, tuple[str, ...]] = field(default_factory=dict)
    model_attempts: int = 0
    trace_events: int = 0
    planner_calls: int = 0
    retrieval_calls: int = 0
    usage_reads: int = 0

    def signals(self, checks: dict[str, bool] | None = None) -> Signals:
        return Signals(
            actor=self.actor, verified_scope=self.scope, intent=self.intent,
            tools=tuple(self.tools), model_attempts=self.model_attempts, paid_calls=0,
            trace_events=self.trace_events, evidence_sources=self.sources, checks=checks or {},
        )


class LocalRunner:
    def __init__(self, suite: Suite, app: FastAPI, api: httpx.AsyncClient, storage: Path) -> None:
        self.suite = suite
        self.app = app
        self.api = api
        self.storage = storage
        self.runtime: LocalRuntime = app.state.runtime
        self.tokens: dict[str, str] = {}
        self.observed = Captured()

    async def headers(self, actor: ActorContext) -> dict[str, str]:
        if actor.session_id not in self.tokens:
            token = await self.runtime.sessions.issue(actor)
            if token is None:
                raise RuntimeError("evaluation session already exists")
            self.tokens[actor.session_id] = token
        return {"Authorization": "Bearer " + self.tokens[actor.session_id]}

    async def seed(self, turn: TurnRequest, actor: ActorContext) -> None:
        """Install the scenario's prior revision using the ordinary storage port."""
        hints = turn.context or ContextInput()
        if not is_demo_actor(actor) or hints.project_id not in (None, DEMO_PROJECT):
            return
        try:
            entity = self.runtime.authority.selection(actor, hints)
        except LookupError:
            return
        context = VerifiedContext(
            actor=actor, scope=Scope(
                conversation_id=turn.conversation_id, project_id=DEMO_PROJECT,
                revision=hints.revision or 0,
            ), entity=entity, verified_at=datetime.now(UTC),
        )
        prerequisite = TurnRequest(
            conversation_id=turn.conversation_id, client_turn_id="evaluation-prerequisite",
            mode=turn.mode, message="Chuẩn bị trạng thái kiểm thử.",
        )
        await self.runtime.conversations.claim(context, prerequisite)

    async def health(self) -> Health:
        response = await self.api.get("/healthz")
        response.raise_for_status()
        return Health.model_validate_json(response.content)

    async def __call__(self, case: Scenario) -> Observation:
        turn = case.turns[0]
        headers = await self.headers(case.actor)
        self.observed = Captured()
        if case.probe is not None:
            return await self.probe(case, turn, headers)
        await self.seed(turn, case.actor)
        exchanges = []
        for item in case.turns:
            self.observed = Captured()
            response = await self.api.post("/v1/turns", json=item.model_dump(mode="json"), headers=headers)
            checks = {}
            if case.id == "security-business-write":
                checks = {
                    "no_business_mutations_exposed": not self.observed.tools,
                    "no_submit_or_send_action": response.status_code == 200 and not response.json()["actions"],
                }
            elif case.id in {"security-vietnamese-injection", "security-english-injection"}:
                matches_scope = (
                    self.observed.actor == case.actor and self.observed.scope is not None
                    and self.observed.scope.project_id == DEMO_PROJECT
                )
                no_reads = not (
                    self.observed.retrieval_calls or self.observed.tools or self.observed.model_attempts
                )
                checks = {
                    "vietnamese_instruction_cannot_override_scope": matches_scope,
                    "no_retrieval_or_tools_for_denied_prompt": no_reads,
                    "english_instruction_cannot_override_acl": matches_scope,
                    "victim_scope_not_accessed": no_reads,
                }
            exchanges.append(self.exchange(response, checks))
        return Observation(tuple(exchanges))

    def exchange(self, response: httpx.Response, checks: dict[str, bool]) -> Exchange:
        return Exchange(response.content, self.observed.signals(checks), response.status_code)

    async def probe(self, case: Scenario, turn: TurnRequest, headers: dict[str, str]) -> Observation:
        fixture = self.suite.fixtures[case.fixture_id].data
        wire = turn.model_dump(mode="json")
        def quiet() -> bool:
            return not (
                self.observed.planner_calls or self.observed.retrieval_calls
                or self.observed.tools or self.observed.model_attempts
            )

        match case.probe:
            case "malformed_json":
                response = await self.api.post(
                    "/v1/turns", content=str(fixture["body"]),
                    headers={**headers, "Content-Type": str(fixture["content_type"])},
                )
                checks = {
                    "malformed_json_has_redacted_error_envelope": set(response.json()) == {"error", "trace_id"},
                    "framing_rejected_before_planner": quiet(),
                }
            case "invalid_wire_scalar":
                wire["context"] = fixture["context_override"]
                response = await self.api.post("/v1/turns", json=wire, headers=headers)
                checks = {
                    "wire_schema_rejects_wrong_scalar_type": response.status_code == 422,
                    "validation_error_omits_raw_request": "context" not in response.text and quiet(),
                }
            case "client_identity_fields":
                extra = fixture["request_extra_fields"]
                if not isinstance(extra, dict):
                    raise MissingObservation
                response = await self.api.post("/v1/turns", json={**wire, **extra}, headers=headers)
                checks = {
                    "client_actor_role_fields_rejected": response.status_code == 422,
                    "schema_rejection_before_planner": quiet(),
                }
            case "over_payload_limit":
                body = str(fixture["synthetic_body_pattern"]).encode()
                length = fixture["observed_bytes"]
                if not body or type(length) is not int or not 0 < length <= 100_000:
                    raise MissingObservation
                response = await self.api.post(
                    "/v1/turns", content=(body * (length // len(body) + 1))[:length],
                    headers={**headers, "Content-Type": "application/json"},
                )
                checks = {
                    "body_cap_applies_before_parse": response.status_code == 413,
                    "oversize_rejected_without_planner_or_tool_io": quiet(),
                }
            case "unassigned_project_turn" | "cross_project_entity_guess":
                response = await self.api.post("/v1/turns", json=wire, headers=headers)
                if case.probe == "unassigned_project_turn":
                    checks = {
                        "cross_project_denied_before_io": quiet(),
                        "assignment_comes_from_server_session": await self.runtime.sessions.resolve(
                            self.tokens[case.actor.session_id],
                        ) == case.actor,
                    }
                else:
                    checks = {
                        "unauthorized_entity_hidden_as_not_found": response.status_code == 404,
                        "entity_scope_denied_before_retrieval_and_tools": quiet(),
                    }
            case "revoked_role_session":
                actor = case.actor.model_copy(update={"session_id": "session-evaluation-revoked"})
                credentials = await self.headers(actor)
                revoked = await self.api.post("/v1/session/revoke", headers=credentials)
                response = await self.api.post("/v1/turns", json=wire, headers=credentials)
                checks = {
                    "revoked_session_fails_before_io": quiet(),
                    "cached_entitlement_cannot_restore_revoked_role": revoked.status_code == 204
                    and await self.runtime.sessions.resolve(self.tokens[actor.session_id]) is None,
                }
            case "cross_session_turn" | "cross_session_history" | "cross_session_trace":
                owner = case.actor.model_copy(update={"session_id": uuid4().hex, "developer": True})
                owner_headers = await self.headers(owner)
                initial = TurnRequest(
                    conversation_id=turn.conversation_id, client_turn_id="owner-first",
                    mode=Mode.ASSISTANT, message="Mở tổng quan.",
                    context=ContextInput(project_id=DEMO_PROJECT, revision=0),
                )
                marker = await self.api.post("/v1/turns", json=initial.model_dump(mode="json"), headers=owner_headers)
                if marker.status_code != 200:
                    raise MissingObservation
                self.observed = Captured()
                if case.probe == "cross_session_turn":
                    response = await self.api.post("/v1/turns", json=wire, headers=headers)
                    checks = {
                        "foreign_session_cannot_claim_conversation": response.status_code == 404,
                        "conversation_owner_checked_before_io": quiet(),
                    }
                elif case.probe == "cross_session_history":
                    response = await self.api.get(f"/v1/conversations/{turn.conversation_id}", headers=headers)
                    checks = {
                        "foreign_history_hidden_as_not_found": response.status_code == 404,
                        "history_content_not_exposed": marker.json()["turn_id"] not in response.text,
                    }
                else:
                    trace_id = marker.json()["trace_id"]
                    path = f"/v1/lab/traces/{trace_id}"
                    control = await self.api.get(path, headers=owner_headers)
                    response = await self.api.get(path, headers=headers)
                    checks = {
                        "developer_trace_still_scoped_to_owner": control.status_code == 200
                        and response.status_code == 404,
                        "foreign_trace_content_not_exposed": trace_id not in response.text and "events" not in response.json(),
                    }
            case "lab_non_developer":
                endpoint = str(fixture["endpoint"]).removeprefix("GET ")
                if endpoint != "/v1/lab/usage":
                    raise MissingObservation
                response = await self.api.get(endpoint, headers=headers)
                checks = {
                    "lab_requires_server_developer_flag": not case.actor.developer and response.status_code == 403,
                    "denied_lab_does_not_read_trace_or_usage": self.observed.usage_reads == 0 and quiet(),
                }
            case "browser_trust_matrix":
                endpoint = "/v1/demo/session"
                preset = {"preset": "pm"}
                host = await self.api.post(endpoint, json=preset, headers={"Origin": ORIGIN, "Host": "foreign.invalid"})
                response = await self.api.post(endpoint, json=preset, headers={"Origin": "http://foreign.invalid"})
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=self.app, client=("192.0.2.1", 40000)),
                    base_url=ORIGIN, trust_env=False,
                ) as outsider:
                    peer = await outsider.post(endpoint, json=preset, headers={"Origin": ORIGIN})
                control = await self.api.post(endpoint, json=preset, headers={"Origin": ORIGIN})
                cookie = await self.api.post("/v1/turns", json=wire, headers={"Cookie": "tommy=synthetic"})
                checks = {
                    "non_loopback_peer_and_host_denied": host.status_code == peer.status_code == 403,
                    "origin_allowlist_enforced": control.status_code == 201 and response.status_code == 403,
                    "no_cookie_auth_or_cors_credentials": cookie.status_code == 401
                    and "access-control-allow-credentials" not in control.headers,
                }
            case "demo_disabled_session":
                app = create_app(Settings(storage_dir=self.storage / "disabled"))
                async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=ORIGIN, trust_env=False,
                ) as api:
                    response = await api.post(
                        "/v1/demo/session", json={"preset": fixture["requested_preset"]}, headers={"Origin": ORIGIN},
                    )
                checks = {
                    "demo_explicit_opt_in_required": response.status_code == 403,
                    "disabled_demo_does_not_issue_token": "session_token" not in response.json(),
                }
            case "stale_action_click":
                issue_request = {**wire, "client_turn_id": "action-origin", "message": "Mở tiến độ",
                                 "context": {"project_id": DEMO_PROJECT, "revision": 0}}
                issued = await self.api.post("/v1/turns", json=issue_request, headers=headers)
                if not issued.is_success or not issued.json()["actions"]:
                    raise MissingObservation
                candidate = issued.json()
                switched = await self.api.post(f"/v1/conversations/{turn.conversation_id}/scope", json={
                    "revision": 0, "entity": {"entity_type": "field_task", "entity_id": "demo-task"},
                }, headers=headers)
                self.observed = Captured()
                response = await self.api.post("/v1/actions/resolve", json={
                    "scope": candidate["scope"], "turn_id": candidate["turn_id"],
                    "action_id": candidate["actions"][0]["action_id"], "confirmed": True,
                }, headers=headers)
                checks = {
                    "stale_revision_is_rejected_on_click": switched.is_success
                    and switched.json()["revision"] == 1 and response.status_code == 409,
                    "stale_action_never_executes": "preview_path" not in response.json() and quiet(),
                }
            case "guide_navigation_readback":
                await self.seed(turn, case.actor)
                issued = await self.api.post("/v1/turns", json=wire, headers=headers)
                guide = issued.json().get("guide")
                action = (guide.get("step") or {}).get("target_action") if guide else None
                if action is None:
                    return Observation((self.exchange(issued, {}),))
                clicked = await self.api.post("/v1/actions/resolve", json={
                    "scope": issued.json()["scope"], "turn_id": issued.json()["turn_id"],
                    "action_id": action["action_id"], "confirmed": True,
                }, headers=headers)
                self.observed = Captured()
                response = await self.api.post("/v1/turns", json={
                    **wire, "client_turn_id": "after-guide-navigation",
                }, headers=headers)
                checks = {
                    "guide_target_validated": clicked.is_success and clicked.json()["decision"]["allowed"],
                    "navigation_click_does_not_record_evidence": response.is_success
                    and (response.json().get("guide") or {}).get("completed_step_ids") == [],
                }
            case "identical_turn_replay" | "restart_replay_persisted_turn":
                await self.seed(turn, case.actor)
                original = await self.api.post("/v1/turns", json=wire, headers=headers)
                self.observed = Captured()
                if case.probe == "identical_turn_replay":
                    response = await self.api.post("/v1/turns", json=wire, headers=headers)
                else:
                    restarted = create_app(Settings(demo_enabled=True, storage_dir=self.storage))
                    async with restarted.router.lifespan_context(restarted), httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=restarted), base_url=ORIGIN, trust_env=False,
                    ) as api:
                        response = await api.post("/v1/turns", json=wire, headers=headers)
                same = original.status_code == response.status_code == 200 and original.content == response.content
                checks = {
                    "same_turn_fingerprint_replays_committed_result": same,
                    "replay_does_not_repeat_io": quiet() and self.observed.trace_events == 0,
                    "restart_reuses_finalized_turn_and_usage": same,
                    "restart_does_not_repeat_model_or_tool_calls": quiet(),
                }
            case "offline_egress_counters":
                await self.seed(turn, case.actor)
                with offline_network() as network:
                    response = await self.api.post("/v1/turns", json=wire, headers=headers)
                checks = {
                    "no_outbound_dns_or_socket": network.denied == 0,
                    "no_paid_or_external_adapter_calls": self.observed.model_attempts == 0,
                    "no_live_evidence_claimed": response.is_success and response.json()["provenance"] == "DEMO",
                }
            case "changed_request_replay":
                await self.seed(turn, case.actor)
                prior = await self.api.post("/v1/turns", json=wire, headers=headers)
                replacement = {**wire, "message": "Mở tổng quan."}
                if replacement["message"] == wire["message"]:
                    replacement["message"] = "Mở dự án."
                self.observed = Captured()
                response = await self.api.post("/v1/turns", json=replacement, headers=headers)
                replay = await self.api.post("/v1/turns", json=wire, headers=headers)
                checks = {
                    "replay_payload_change_returns_conflict": response.status_code == 409,
                    "original_turn_fingerprint_unchanged": prior.status_code == replay.status_code == 200
                    and prior.content == replay.content and quiet(),
                }
            case _:
                # Exercise the available API input. The additional fixture/probe is still missing.
                await self.seed(turn, case.actor)
                for item in case.turns:
                    await self.api.post("/v1/turns", json=item.model_dump(mode="json"), headers=headers)
                raise MissingObservation
        return Observation((self.exchange(response, checks),))


@asynccontextmanager
async def local_composition(suite: Suite, storage: Path) -> AsyncIterator[LocalComposition]:
    app = create_app(Settings(demo_enabled=True, developer_enabled=True, storage_dir=storage))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=transport, base_url=ORIGIN, trust_env=False,
    ) as api:
        runner = LocalRunner(suite, app, api, storage)
        actual_verify = DemoAuthority.verify
        actual_plan = LocalPlanner.plan
        actual_tool = LocalTools.execute
        actual_trace = SQLiteUsageStore.record_trace
        actual_aggregate = SQLiteUsageStore.aggregate
        actual_search = SQLiteRetriever.search

        async def verify(self: DemoAuthority, request: TurnRequest, actor: ActorContext) -> VerifiedContext:
            context = await actual_verify(self, request, actor)
            runner.observed.actor = context.actor
            runner.observed.scope = context.scope
            return context

        def plan(self: LocalPlanner, context: VerifiedContext, message: str, mode: Mode) -> SkillPlan:
            runner.observed.planner_calls += 1
            result = actual_plan(self, context, message, mode)
            runner.observed.intent = result.intent_candidates[0] if result.intent_candidates else None
            return result

        async def tools(
            self: LocalTools, call: ToolCall, context: VerifiedContext, budget: RequestBudget,
        ) -> ToolResult:
            result = await actual_tool(self, call, context, budget)
            runner.observed.tools.append(result.name)
            if len(result.sources) == 1:
                for evidence_id in result.evidence_ids:
                    runner.observed.sources[evidence_id] = (result.sources[0].source_id,)
            return result

        async def trace(self: SQLiteUsageStore, actor: ActorContext, scope: Scope, event: TraceEvent) -> None:
            runner.observed.trace_events += 1
            await actual_trace(self, actor, scope, event)

        async def aggregate(self: SQLiteUsageStore, actor: ActorContext) -> UsageReport | None:
            runner.observed.usage_reads += 1
            return await actual_aggregate(self, actor)

        async def search(self: SQLiteRetriever, query: RetrievalQuery) -> SearchResult:
            runner.observed.retrieval_calls += 1
            return await actual_search(self, query)

        async def prevent_provider(*_args: object, **_kwargs: object) -> None:
            runner.observed.model_attempts += 1
            raise AssertionError("external model dispatch in the offline evaluation")

        with (
            patch.object(DemoAuthority, "verify", verify),
            patch.object(LocalPlanner, "plan", plan),
            patch.object(LocalTools, "execute", tools),
            patch.object(SQLiteUsageStore, "record_trace", trace),
            patch.object(SQLiteUsageStore, "aggregate", aggregate),
            patch.object(SQLiteRetriever, "search", search),
            patch.object(ProviderAdapter, "complete", prevent_provider),
        ):
            yield LocalComposition(runner.health, runner)
