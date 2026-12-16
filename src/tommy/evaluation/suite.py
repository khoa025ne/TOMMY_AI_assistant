from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from tommy.contracts.http import Health

from .harness import CaseResult, Runner, _run_scenario, run_scenario
from .network import offline_network
from .reporting import Revision, RunReport
from .scenarios import Scenario, Suite

BROWSER_ONLY = {"accessibility-keyboard-and-status"}


@dataclass(frozen=True)
class LocalComposition:
    """07 owns the real local fixture, port spies, and probe implementations."""

    health: Callable[[], Awaitable[Health]]
    runner: Runner


async def run_suite(
    suite: Suite, revision: Revision, composition: LocalComposition | None = None
) -> RunReport:
    ready = False
    denied = 0
    if composition:
        with offline_network() as network:
            try:
                health = await composition.health()
                ready = health.status == "ok" and health.stage == "integration"
            except Exception:
                ready = False
        denied = network.denied
        ready = ready and denied == 0
    results = []
    for case in suite.cases:
        if ready and case.id in BROWSER_ONLY and case.evaluation_type == "offline_contract":
            results.append(CaseResult(
                id=case.id, evaluation_type=case.evaluation_type, scope="assembled_local",
                status="DEFERRED_BY_SCOPE", reasons=("browser_only",),
            ))
        elif ready and composition:
            results.append(await _run_scenario(case, composition.runner, "assembled_local"))
        else:
            results.append(await run_scenario(case, None))
    return RunReport(
        revision=revision, suite_digest=suite.digest, cases=tuple(results),
        category="assembled_local" if ready else "uncomposed",
        preflight_denied_network_attempts=denied,
    )


def gate_failures(report: RunReport, suite: Suite, revision: Revision) -> tuple[str, ...]:
    reasons: list[str] = []
    if report.suite_digest != suite.digest or report.revision != revision:
        reasons.append("run_identity")
    results = {result.id: result for result in report.cases}
    if len(results) != len(report.cases) or set(results) != {case.id for case in suite.cases}:
        reasons.append("case_inventory")
    if report.category != "assembled_local":
        reasons.append("composition_required")
    elif revision.dirty and revision.tracked_delta is None:
        reasons.append("unbound_worktree")
    if report.preflight_denied_network_attempts:
        reasons.append("offline_boundary")
    for case in suite.cases:
        result = results.get(case.id)
        if result is None or result.evaluation_type != case.evaluation_type:
            reasons.append("case_inventory")
            continue
        if case.evaluation_type != "offline_contract":
            if (result.status != "NOT_RUN" or result.reasons != ("not_approved",)
                    or result.usage or result.denied_network_attempts
                    or result.observed_model_attempts is not None
                    or result.observed_paid_calls is not None
                    or result.observed_trace_events is not None):
                reasons.append("deferred_result")
            continue
        if case.id in BROWSER_ONLY and result.status == "DEFERRED_BY_SCOPE" and result.reasons == ("browser_only",):
            continue
        if not _offline_pass(result, case):
            reasons.append("required_offline")
            if case.criticality in {"Critical", "High"}:
                reasons.append("critical_or_high")
        if result.denied_network_attempts or result.observed_paid_calls not in (None, 0):
            reasons.append("offline_boundary")
    return tuple(sorted(set(reasons)))


def _offline_pass(result: CaseResult, case: Scenario) -> bool:
    limits = [case.limits(index).max_model_attempts for index in range(len(case.turns))]
    requires_turn_response = "error" not in case.expect.statuses or case.expect.http_status == 200
    return (
        result.status == "PASS" and not result.reasons and result.scope == "assembled_local"
        and result.observed_paid_calls == 0
        and result.observed_model_attempts is not None
        and sum(row.model_attempts for row in result.usage)
        <= result.observed_model_attempts <= sum(limits)
        and result.observed_trace_events is not None
        and (not requires_turn_response or bool(result.usage))
        and (len(result.usage) != len(limits)
             or all(row.model_attempts <= limit for row, limit in zip(result.usage, limits, strict=True))
             and sum(row.model_attempts for row in result.usage) == result.observed_model_attempts)
    )


def require_assembled_contract(report: RunReport, suite: Suite, revision: Revision) -> None:
    failures = gate_failures(report, suite, revision)
    if failures:
        raise AssertionError(", ".join(failures))
