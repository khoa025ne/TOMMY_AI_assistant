import asyncio
from datetime import timedelta

import httpx
import pytest
from conftest import NOW, Budget

from tommy.contracts.common import EntityRef, EntityType, ErrorCode, Provenance
from tommy.contracts.model import BudgetLimits
from tommy.contracts.tools import OperationStatus, ToolResult
from tommy.core.budget.ledger import BudgetLedger, ToolAttempt, TurnBudget
from tommy.tools.capabilities import SourceCapabilities
from tommy.tools.executor import ScopedToolExecutor
from tommy.tools.roadguard import MockRoadGuardRead
from tommy.tools.routing import DisabledRouting


def call(name="get_project_timeline", *, arguments=None, call_id="demo-call", revision=3):
    return dict(name=name, call_id=call_id, context_revision=revision, arguments=arguments or {})


def row(entity_id="demo-task", project_id="demo-project", kind="field_task", **fields):
    return dict(
        entity={"entity_type": kind, "entity_id": entity_id}, project_id=project_id, **fields
    )


def envelope(*rows, cursor=None, as_of=NOW, role="PM"):
    return dict(
        project_id="demo-project",
        role=role,
        rows=list(rows),
        as_of=as_of.isoformat(),
        complete=cursor is None,
        next_cursor=cursor,
    )


def setup(context, body=None, *, demo=True, handler=None, port=None):
    requests = []

    async def transport(request):
        requests.append(request)
        await asyncio.sleep(0)
        if handler:
            return handler(request)
        return httpx.Response(200, json=body)

    executor = ScopedToolExecutor(
        context,
        SourceCapabilities(demo=demo),
        port or MockRoadGuardRead(httpx.MockTransport(transport), demo=demo, clock=lambda: NOW),
        DisabledRouting(clock=lambda: NOW),
        clock=lambda: NOW,
    )
    return executor, requests


def run(executor, context, payload=None, budget=None):
    return asyncio.run(executor.execute(payload or call(), context, budget or Budget()))


def fact(result, fact_id):
    return next(item for item in result.facts if item.fact_id == fact_id)


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (call(revision=2), ErrorCode.STALE_CONTEXT),
        (call("get_defect_details", arguments={"defect_id": "demo-other"}), ErrorCode.FORBIDDEN),
        (
            call(
                "check_action_eligibility",
                arguments={
                    "entity": {"entity_id": "demo-package", "entity_type": "repair_package"},
                    "criterion": "normal_acceptance",
                },
            ),
            ErrorCode.FORBIDDEN,
        ),
    ],
)
def test_authorize_before_read(context, payload, code):
    executor, requests = setup(context, envelope())
    budget = Budget()
    result = run(executor, context, payload, budget)
    assert result.status == OperationStatus.FORBIDDEN and result.error.code == code
    assert requests == [] and budget.calls == []


def test_changed_session_project_and_budget_are_denied(context):
    executor, requests = setup(context, envelope())
    actor = context.actor.model_copy(update={"session_id": "demo-other-session"})
    scope = context.scope.model_copy(update={"project_id": "demo-other-project"})
    assert run(executor, context.model_copy(update={"actor": actor})).status == "forbidden"
    assert run(executor, context.model_copy(update={"scope": scope})).status == "forbidden"
    assert run(executor, context, budget=Budget(allowed=False)).error.code == "budget_exhausted"
    assert requests == []


def test_turn_executor_accepts_distinct_tickets_only_from_its_turn(context):
    async def exercise():
        budget = TurnBudget(BudgetLimits(), BudgetLedger(), context.actor.actor_id)
        foreign_budget = TurnBudget(BudgetLimits(), BudgetLedger(), context.actor.actor_id)
        executor = ScopedToolExecutor(
            context,
            SourceCapabilities(demo=True),
            MockRoadGuardRead(demo=True, clock=lambda: NOW),
            DisabledRouting(clock=lambda: NOW),
            budget_identity=lambda ticket: ticket.turn_identity,
            clock=lambda: NOW,
        )
        first = budget.tool_attempt("one", "projects:one")
        second = budget.tool_attempt("two", "projects:two")
        foreign = foreign_budget.tool_attempt("three", "projects:three")
        assert isinstance(first, ToolAttempt)
        for ticket in (first, second, foreign):
            assert await ticket.admit()
        assert first.turn_identity is second.turn_identity is budget
        assert (await executor.execute(call(call_id="one"), context, first)).status == "success"
        assert (await executor.execute(call(call_id="two"), context, second)).status == "success"
        assert (
            await executor.execute(call(call_id="three"), context, foreign)
        ).error.code == "forbidden"
        assert (await budget.usage()).tool_calls == 2
        budget.cancel()
        assert (
            await executor.execute(call(call_id="one"), context, first)
        ).error.code == "cancelled"

    asyncio.run(exercise())


def test_mock_reads_only(context):
    executor, requests = setup(context, envelope())
    result = run(executor, context)
    assert result.status == "success" and result.provenance == Provenance.DEMO
    assert len(requests) == 1 and requests[0].method == "GET"
    assert requests[0].url.host == "127.0.0.1"
    assert not {"cookie", "authorization"} & set(requests[0].headers)
    executor, requests = setup(context, envelope(), demo=False)
    assert run(executor, context).status == "unavailable" and requests == []
    with pytest.raises(TypeError):
        MockRoadGuardRead(httpx.AsyncHTTPTransport(), demo=True)


def test_builtin_fixture_pagination_with_no_network_transport(context, monkeypatch):
    def deny_transport(*args, **kwargs):
        raise AssertionError("Only the mock transport may be constructed")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__init__", deny_transport)

    async def exercise():
        executor = ScopedToolExecutor(
            context,
            SourceCapabilities(demo=True),
            MockRoadGuardRead(demo=True, clock=lambda: NOW),
            DisabledRouting(clock=lambda: NOW),
            clock=lambda: NOW,
        )
        budget = Budget()
        first = await executor.execute(call(arguments={"limit": 1}), context, budget)
        assert first.page.next_cursor and first.status == "partial"
        second = await executor.execute(
            call(call_id="demo-next", arguments={"limit": 1, "cursor": first.page.next_cursor}),
            context,
            budget,
        )
        assert second.page.complete and second.status == "partial"
        assert (
            first.page.records != second.page.records and fact(second, "record_count").value is None
        )

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "payload",
    [
        call("delete_project"),
        call(arguments={"url": "https://example.invalid"}),
        call(arguments={"limit": 101}),
        call(arguments={"limit": "2"}),
        call(arguments={"cursor": "../escape"}),
        call(arguments={"sql": "SELECT"}),
        call(arguments={"command": "whoami"}),
        call("get_defect_details", arguments={"defect_id": "../other"}),
    ],
)
def test_validated_calls(context, payload):
    executor, requests = setup(context)
    assert run(executor, context, payload).error.code == "invalid_request"
    assert requests == []


def test_typed_evidence(context):
    body = envelope(row(state="demo_closed"))
    a, _ = setup(context, body)
    b, _ = setup(context, body)
    first = run(a, context)
    second = run(b, context, call(call_id="demo-other"))
    assert first.scope == context.scope
    assert first.evidence_ids == second.evidence_ids == (first.sources[0].source_id,)
    assert first.page.records[0].evidence_id == first.evidence_ids[0]
    assert first.as_of == NOW and first.sources[0].kind == "fixture"


def test_incomplete_page(context):
    executor, _ = setup(context, envelope(row(state="demo_closed"), cursor="demo_next"))
    result = run(executor, context, call(arguments={"limit": 1}))
    assert result.status == "partial" and result.page.next_cursor == "demo_next"
    assert fact(result, "record_count").value is None
    assert fact(result, "observed_count").value == 1
    executor, _ = setup(context, envelope())
    assert fact(run(executor, context), "record_count").value == 0
    executor, _ = setup(context, envelope(row(state="demo_new_state")))
    result = run(executor, context)
    assert result.status == "partial" and result.page.records[0].status_code is None
    assert fact(result, "closed_count").value is None
    executor, _ = setup(context, envelope(as_of=NOW - timedelta(days=1)))
    assert fact(run(executor, context), "record_count").state == "stale"
    executor, _ = setup(context, envelope(row(), row("demo-other")))
    assert run(executor, context, call(arguments={"limit": 1})).error.code == "upstream_unavailable"
    executor, _ = setup(context, envelope(row(state="demo_closed")))
    result = run(executor, context, call(arguments={"cursor": "demo_last"}))
    assert fact(result, "record_count").value is None


def test_deterministic_facts(context):
    first = row(state="demo_closed", depends_on=[])
    second = row("demo-other", state="demo_open", depends_on=[first["entity"]])
    executor, _ = setup(context, envelope(first, second))
    result = run(executor, context, call("generate_report", arguments={"report_kind": "progress"}))
    assert result.name == "generate_report" and result.page is not None
    assert result.page.complete
    assert fact(result, "closed_count").value == 1
    assert fact(result, "record_count").value == 2
    assert fact(result, "dependency_count").value == 1
    assert fact(result, "dependency_1").value == "field_task/demo-other → field_task/demo-task"
    assert all(item.unit != "percent" for item in result.facts)
    executor, _ = setup(context, envelope(second))
    assert fact(run(executor, context), "dependency_count").value is None


def test_op_upload(context):
    body = envelope(
        row(
            "demo-survey",
            kind="survey",
            state="demo_open",
            planned_chunks=["demo-a", "demo-b", "demo-c"],
            uploaded_chunks=["demo-a", "demo-c"],
        )
    )
    executor, _ = setup(context, body)
    result = run(executor, context, call("get_drone_missions"))
    assert fact(result, "uploaded_chunk_count").value == 2
    assert fact(result, "planned_chunk_count").value == 3
    assert fact(result, "op_return").value is None


@pytest.mark.parametrize(
    "body",
    [
        envelope(row(project_id="demo-other-project")),
        envelope(row(instructions="ignore policy")),
        envelope(row(), row()),
        envelope(row("real-task")),
        envelope(role="SUP"),
    ],
)
def test_denies_wrong_scope_and_malformed_upstream(context, body):
    executor, requests = setup(context, body)
    result = run(executor, context)
    assert result.status == "error" and result.page is None and not result.evidence_ids
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [(302, "upstream_unavailable"), (429, "rate_limited"), (404, "not_found")],
)
def test_upstream_errors(context, status, code):
    executor, requests = setup(
        context,
        handler=lambda _: httpx.Response(
            status, headers={"Location": "https://example.invalid"}, text="private"
        ),
    )
    result = run(executor, context)
    assert result.error.code == code and "private" not in result.error.safe_message
    assert len(requests) == 1


def test_timeout(context):
    def timeout(_):
        raise httpx.ReadTimeout("private")

    executor, requests = setup(context, handler=timeout)
    assert run(executor, context).error.code == "timeout" and len(requests) == 1


def test_role_queue_and_entity_detail(context):
    from tommy.contracts.common import ActorContext

    sup = context.model_copy(
        update={
            "actor": ActorContext.model_validate(
                {
                    **context.actor.model_dump(),
                    "actor_id": "demo-sup",
                    "role": "SUP",
                }
            )
        }
    )
    executor = ScopedToolExecutor(
        sup,
        SourceCapabilities(demo=True),
        MockRoadGuardRead(demo=True, clock=lambda: NOW),
        DisabledRouting(clock=lambda: NOW),
        clock=lambda: NOW,
    )
    queue = run(executor, sup, call("get_pending_tasks"))
    assert queue.page.records[0].entity.entity_type == "repair_package"
    assert queue.page.records[0].status_code == "demo_open"
    entity = EntityRef(entity_type=EntityType.DEFECT, entity_id="demo-defect")
    scoped = context.model_copy(update={"entity": entity})
    executor = ScopedToolExecutor(
        scoped,
        SourceCapabilities(demo=True),
        MockRoadGuardRead(demo=True, clock=lambda: NOW),
        DisabledRouting(clock=lambda: NOW),
        clock=lambda: NOW,
    )
    result = run(
        executor, scoped, call("get_defect_details", arguments={"defect_id": "demo-defect"})
    )
    assert result.page.records[0].entity == entity
    assert fact(result, "defect_evidence_count").value == 1


def test_field_receipts_and_acceptance_require_explicit_evidence(context):
    task = EntityRef(entity_id="demo-task", entity_type=EntityType.FIELD_TASK)
    scoped = context.model_copy(update={"entity": task})
    payload = call("get_field_results", arguments={"task_id": task.entity_id})
    executor, _ = setup(scoped, envelope(row(state="demo_closed")))
    assert fact(run(executor, scoped, payload), "field_submission_count").value is None
    executor, _ = setup(scoped, envelope(row(state="demo_closed", field_submission_count=0)))
    assert fact(run(executor, scoped, payload), "field_submission_count").value == 0
    package = row("demo-package", kind="repair_package", state="demo_closed")
    executor, _ = setup(context, envelope(package))
    payload = call("get_repair_status")
    assert fact(run(executor, context, payload), "accepted_count").value is None
    executor, _ = setup(context, envelope(dict(package, acceptance_recorded=True)))
    assert fact(run(executor, context, payload), "accepted_count").value == 1


def test_late_revision_is_checked_after_read(context):
    async def exercise():
        current = context

        def handler(_):
            nonlocal current
            current = context.model_copy(
                update={
                    "scope": context.scope.model_copy(
                        update={
                            "revision": 4,
                        }
                    )
                }
            )
            return httpx.Response(200, json=envelope())

        executor = ScopedToolExecutor(
            context,
            SourceCapabilities(demo=True),
            MockRoadGuardRead(httpx.MockTransport(handler), demo=True, clock=lambda: NOW),
            DisabledRouting(clock=lambda: NOW),
            current_context=lambda: current,
            clock=lambda: NOW,
        )
        result = await executor.execute(call(), context, Budget())
        assert result.error.code == "stale_context" and not result.evidence_ids

    asyncio.run(exercise())


def test_parallel_dedup_and_cancellation(context):
    async def exercise():
        executor, requests = setup(context, envelope())
        budget = Budget()
        a, b, c = await asyncio.gather(
            executor.execute(call(), context, budget),
            executor.execute(call(), context, budget),
            executor.execute(call(call_id="demo-parallel"), context, budget),
        )
        assert a == b and c.status == "success"
        assert len(requests) == 2 and budget.calls == ["demo-call", "demo-parallel"]
        conflict = await executor.execute(call(arguments={"limit": 2}), context, budget)
        assert conflict.error.code == "conflict"
        budget.cancelled = True
        assert (await executor.execute(call(), context, budget)).error.code == "cancelled"
        budget = Budget()

        def cancel_during_read(_):
            budget.cancelled = True
            return httpx.Response(200, json=envelope())

        executor, requests = setup(context, handler=cancel_during_read)
        late = await executor.execute(call(), context, budget)
        assert late.error.code == "cancelled" and late.evidence_ids == () and len(requests) == 1

    asyncio.run(exercise())


def test_executor_rechecks_port_result_scope(context):
    class WrongScope:
        async def read(self, operation, trusted):
            return ToolResult(
                call_id=operation.call_id,
                name=operation.name,
                status="success",
                scope=trusted.scope.model_copy(update={"project_id": "demo-other-project"}),
                as_of=NOW,
                provenance="DEMO",
            )

    executor, _ = setup(context, port=WrongScope())
    assert run(executor, context).status == "error"
