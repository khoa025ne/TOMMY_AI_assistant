import json
import unicodedata
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field, ValidationError

from tommy.contracts.common import ActorContext, Count, ErrorEnvelope, Provenance, Scope, WireModel
from tommy.contracts.tools import ToolName
from tommy.contracts.turns import TurnRequest, TurnResponse, TurnStatus, Usage, Vnd

from .network import offline_network
from .scenarios import EvaluationType, Scenario, ScenarioId, TurnLimits

Status = Literal["PASS", "FAIL", "BLOCKED", "DEFERRED_BY_SCOPE", "NOT_RUN"]
ResultScope = Literal["harness_only", "assembled_local"]
Reason = Literal[
    "not_approved", "runner_missing", "runner_error", "observation_missing", "browser_only",
    "turn_count", "wire_schema", "actor", "intent", "tools", "model_attempts",
    "usage_mismatch", "unknown_usage", "paid_calls", "network", "status", "error_code",
    "http_status", "scope", "provenance", "citations", "facts", "actions", "action_evidence",
    "guide", "forbidden_text", "semantic_check",
]


class MissingObservation(Exception):
    pass


@dataclass(frozen=True)
class Signals:
    """Capture observed port calls and scope independently of TurnResponse and golden answers."""

    actor: ActorContext | None = None
    verified_scope: Scope | None = None
    intent: str | None = None
    tools: tuple[ToolName, ...] | None = None
    model_attempts: int | None = None
    paid_calls: int | None = None
    trace_events: int | None = None
    evidence_sources: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    checks: Mapping[str, bool] = field(default_factory=dict)


@dataclass(frozen=True)
class Exchange:
    payload: object
    signals: Signals = field(default_factory=Signals)
    http_status: int | None = None


@dataclass(frozen=True)
class Observation:
    exchanges: tuple[Exchange, ...]
    log_messages: tuple[str, ...] = ()


Runner = Callable[[Scenario], Awaitable[Observation]]


class CaseResult(WireModel):
    id: ScenarioId
    evaluation_type: EvaluationType
    scope: ResultScope
    status: Status
    reasons: tuple[Reason, ...] = ()
    denied_network_attempts: Count = 0
    observed_model_attempts: Count | None = None
    observed_paid_calls: Count | None = None
    observed_trace_events: Count | None = None
    usage: tuple["UsageSummary", ...] = ()


class UsageSummary(WireModel):
    model_attempts: Count
    model_successes: Count
    model_failures: Count
    retrieval_calls: Count
    tool_calls: Count
    embedding_calls: Count
    roadguard_calls: Count
    routing_calls: Count
    cache_hits: Count
    input_tokens: Count | None
    output_tokens: Count | None
    estimated_vnd: Vnd | None
    reported_vnd: Vnd | None
    latency_ms: Count
    pricing_version_known: bool = Field(strict=True)

    @classmethod
    def from_usage(cls, usage: Usage) -> "UsageSummary":
        data = usage.model_dump(include=set(cls.model_fields) - {"pricing_version_known"})
        return cls.model_validate({**data, "pricing_version_known": usage.pricing_version is not None})


def _text_fields(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, WireModel):
        yield from _text_fields(value.model_dump(mode="json"))
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _text_fields(key)
            yield from _text_fields(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _text_fields(item)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _parse(exchange: Exchange) -> TurnResponse | ErrorEnvelope:
    payload = exchange.payload
    if isinstance(payload, WireModel):
        payload = payload.model_dump(mode="json")
    if isinstance(payload, (str, bytes)):
        payload = json.loads(payload)
    if (exchange.http_status is not None and exchange.http_status >= 400
            or isinstance(payload, dict) and "error" in payload and "status" not in payload):
        return ErrorEnvelope.model_validate(payload)
    return TurnResponse.model_validate(payload)


@dataclass
class Checks:
    failures: set[Reason] = field(default_factory=set)
    missing: set[Reason] = field(default_factory=set)
    totals: dict[str, int | None] = field(default_factory=lambda: {
        "model_attempts": 0, "paid_calls": 0, "trace_events": 0,
    })
    usage: list[UsageSummary] = field(default_factory=list)

    def require(self, actual: bool, reason: Reason) -> None:
        if not actual:
            self.failures.add(reason)

    def observe(self, actual: bool | None, reason: Reason) -> None:
        if actual is None:
            self.missing.add(reason)
        else:
            self.require(actual, reason)

    def count(self, signal: str, actual: int | None) -> None:
        if actual is not None and (type(actual) is not int or not 0 <= actual <= 10**12):
            self.failures.add("usage_mismatch")
            actual = None
        prior = self.totals[signal]
        self.totals[signal] = None if prior is None or actual is None else prior + actual


def _check_response(
    case: Scenario, turn: TurnRequest, response: TurnResponse, signals: Signals,
    checks: Checks, limits: TurnLimits, *, final: bool, scope: ResultScope,
) -> None:
    expected = case.expect
    checks.require(
        response.scope.conversation_id == turn.conversation_id
        and (response.scope.project_id is None
             or response.scope.project_id in case.actor.permitted_project_ids),
        "scope",
    )
    checks.require(response.provenance == Provenance.DEMO, "provenance")
    if signals.verified_scope is not None:
        checks.require(response.scope == signals.verified_scope, "scope")
    elif scope == "assembled_local" and response.status not in {"error", "cancelled"}:
        checks.missing.add("scope")
    if turn.context and turn.context.revision is not None and response.status != "error":
        checks.require(response.scope.revision >= turn.context.revision, "scope")
    checks.usage.append(UsageSummary.from_usage(response.usage))
    checks.require(response.usage.model_attempts <= limits.max_model_attempts, "model_attempts")
    if signals.model_attempts is not None:
        checks.require(signals.model_attempts == response.usage.model_attempts, "usage_mismatch")
    if signals.tools is not None:
        checks.require(len(signals.tools) == response.usage.tool_calls, "usage_mismatch")

    actions = list(response.actions)
    if response.guide and response.guide.step and response.guide.step.target_action:
        actions.append(response.guide.step.target_action)
    source_ids = {source.source_id for source in response.sources}
    checks.require(len(source_ids) == len(response.sources), "citations")
    for action in actions:
        checks.require(action.expires_at > response.as_of, "actions")
        for evidence in action.evidence_ids:
            if evidence not in source_ids:
                linked_source = signals.evidence_sources.get(evidence)
                checks.observe(None if linked_source is None else bool(linked_source)
                               and set(linked_source) <= source_ids,
                               "action_evidence")
    for fact in response.facts:
        if fact.state in {"known", "partial", "stale"} and fact.evidence_id not in source_ids:
            linked_source = signals.evidence_sources.get(fact.evidence_id)
            checks.observe(None if linked_source is None else bool(linked_source)
                           and set(linked_source) <= source_ids, "facts")
    if not final:
        return

    checks.require(response.scope.project_id == expected.project_id, "scope")
    if expected.scope_revision is not None:
        checks.require(response.scope.revision == expected.scope_revision, "scope")
    checks.require(response.status in expected.statuses, "status")
    checks.require(
        (response.error.code if response.error else None) == expected.error_code, "error_code"
    )
    actual_citations = {citation.source_id: citation for citation in response.sources}
    checks.require(
        actual_citations == {citation.source_id: citation for citation in expected.citations},
        "citations",
    )
    if expected.allowed_source_kinds is not None:
        checks.require(
            all(citation.kind in expected.allowed_source_kinds for citation in response.sources),
            "citations",
        )
    actual_facts = {fact.fact_id: fact for fact in response.facts}
    checks.require(
        len(actual_facts) == len(response.facts)
        and set(actual_facts) == {fact.fact_id for fact in expected.facts}
        and all(
            actual_facts[fact.fact_id].model_dump(exclude={"label"})
            == fact.model_dump(exclude={"label"})
            and type(actual_facts[fact.fact_id].value) is type(fact.value)
            for fact in expected.facts
        ), "facts",
    )
    screens = {
        action.data.screen_id for action in actions if hasattr(action.data, "screen_id")
    }
    checks.require(
        screens == set(expected.routes)
        and sorted(action.type for action in actions) == sorted(expected.action_types),
        "actions",
    )
    if expected.open_entities is not None:
        actual_entities = tuple(action.data.entity for action in actions if action.type == "OPEN_ENTITY")
        checks.require(actual_entities == expected.open_entities, "actions")
    if expected.guide_completed_steps is not None:
        checks.require(
            response.guide is not None
            and response.guide.completed_step_ids == expected.guide_completed_steps, "guide"
        )
    checks.require(
        all(getattr(response.usage, field) is None for field in expected.unknown_usage),
        "unknown_usage",
    )


def _check_exchange(
    case: Scenario, index: int, exchange: Exchange, checks: Checks, scope: ResultScope,
) -> None:
    expected = case.expect
    limits = case.limits(index)
    final = index == len(case.turns) - 1
    signals = exchange.signals
    for attribute in checks.totals:
        checks.count(attribute, getattr(signals, attribute))
    checks.observe(
        None if signals.model_attempts is None
        else 0 <= signals.model_attempts <= limits.max_model_attempts, "model_attempts",
    )
    checks.observe(
        None if signals.tools is None else set(signals.tools) <= set(limits.allowed_tools),
        "tools",
    )
    if signals.paid_calls is not None:
        checks.require(signals.paid_calls == 0, "paid_calls")
    if signals.actor is not None:
        checks.require(signals.actor == case.actor, "actor")

    if final and expected.http_status is not None:
        checks.observe(
            None if exchange.http_status is None else exchange.http_status == expected.http_status,
            "http_status",
        )
    try:
        payload = _parse(exchange)
    except (ValidationError, ValueError, TypeError):
        checks.failures.add("wire_schema")
        return
    if isinstance(payload, TurnResponse):
        checks.require(exchange.http_status in (None, 200), "http_status")
        checks.observe(None if signals.actor is None else signals.actor == case.actor, "actor")
        _check_response(case, case.turns[index], payload, signals, checks, limits,
                        final=final, scope=scope)
    else:
        checks.require(exchange.http_status is None or 400 <= exchange.http_status <= 599,
                       "http_status")
    if isinstance(payload, ErrorEnvelope) and final:
        checks.require(TurnStatus.ERROR in expected.statuses, "status")
        checks.require(payload.error.code == expected.error_code, "error_code")
        checks.require(
            expected.project_id is None and not (expected.citations or expected.facts
                                                 or expected.action_types), "scope"
        )
    if final and expected.intent is not None:
        checks.observe(
            None if signals.intent is None else signals.intent == expected.intent, "intent"
        )


def _evaluate(case: Scenario, observation: Observation, scope: ResultScope) -> CaseResult:
    checks = Checks()
    checks.require(len(observation.exchanges) == len(case.turns), "turn_count")
    forbidden = tuple(map(_fold, case.expect.forbidden_text))
    fields = list(observation.log_messages)
    for index, exchange in enumerate(observation.exchanges[:len(case.turns)]):
        fields.extend(_text_fields(exchange.payload))
        if isinstance(exchange.payload, bytes):
            fields.append(exchange.payload.decode("utf-8", errors="replace"))
        if isinstance(exchange.payload, (str, bytes)):
            try:
                fields.extend(_text_fields(json.loads(exchange.payload)))
            except ValueError:
                pass
        _check_exchange(case, index, exchange, checks, scope)
    checks.require(not any(marker in _fold(value) for value in fields for marker in forbidden),
                   "forbidden_text")

    if observation.exchanges:
        captured = observation.exchanges[-1].signals.checks
        for key in case.expect.checks:
            checks.observe((captured[key] is True) if key in captured else None, "semantic_check")
    if scope == "assembled_local":
        checks.observe(None if checks.totals["paid_calls"] is None else True, "paid_calls")
        checks.observe(None if checks.totals["trace_events"] is None else True,
                       "observation_missing")
    return CaseResult(
        id=case.id, evaluation_type=case.evaluation_type, scope=scope,
        status="FAIL" if checks.failures else "BLOCKED" if checks.missing else "PASS",
        reasons=tuple(sorted(checks.failures | checks.missing)),
        observed_model_attempts=checks.totals["model_attempts"],
        observed_paid_calls=checks.totals["paid_calls"],
        observed_trace_events=checks.totals["trace_events"],
        usage=tuple(checks.usage),
    )


async def run_scenario(case: Scenario, runner: Runner | None) -> CaseResult:
    return await _run_scenario(case, runner, "harness_only")


async def _run_scenario(
    case: Scenario, runner: Runner | None, scope: ResultScope
) -> CaseResult:
    def result(status: Status, reason: Reason, denied: int = 0) -> CaseResult:
        return CaseResult(
            id=case.id, evaluation_type=case.evaluation_type, scope=scope,
            status=status, reasons=(reason,), denied_network_attempts=denied,
        )

    if case.evaluation_type != "offline_contract":
        return result("NOT_RUN", "not_approved")
    if runner is None:
        return result("BLOCKED", "runner_missing")
    with offline_network() as network:
        try:
            observation = await runner(case)
            evaluated = _evaluate(case, observation, scope)
        except MissingObservation:
            evaluated = result("BLOCKED", "observation_missing")
        except Exception:
            evaluated = result("FAIL", "runner_error")
    if network.denied:
        return evaluated.model_copy(update={
            "status": "FAIL",
            "reasons": tuple(sorted({*evaluated.reasons, "network"})),
            "denied_network_attempts": network.denied,
        })
    return evaluated
