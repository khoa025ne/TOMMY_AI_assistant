"""Validate and coordinate tools within a single trusted turn."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from tommy.contracts.common import ErrorCode, Fact, Provenance, SourceKind, VerifiedContext
from tommy.contracts.model import RequestBudget
from tommy.contracts.ports import CapabilityPort, RoadGuardPort, RoutingPort
from tommy.contracts.tools import (
    DirectionsCall,
    DroneMissionsCall,
    HandoffCall,
    ListProjectsCall,
    OperationStatus,
    PendingTasksCall,
    ProjectTimelineCall,
    RepairStatusCall,
    ReportCall,
    RoadGuardRead,
    RoutingResult,
    TaskDraftCall,
    ToolCall,
    ToolName,
    ToolResult,
)

from .authorization import authorize_call, demo_scope, parse_tool_call, plain_text, same_context
from .drafts import ROUTE_MAX_AGE, RouteEvidence, local_draft
from .projections import DEMO_STATES, check_page_scope
from .results import Clock, failure, utc_now
from .routing import VerifiedRouteInput

_HAS_DATA = {OperationStatus.SUCCESS, OperationStatus.PARTIAL}


@dataclass(frozen=True)
class _Execution:
    call: ToolCall
    task: asyncio.Task[ToolResult]


class ScopedToolExecutor:
    def __init__(
        self,
        context: VerifiedContext,
        capabilities: CapabilityPort,
        roadguard: RoadGuardPort,
        routing: RoutingPort,
        *,
        route_grant: VerifiedRouteInput | None = None,
        current_context: Callable[[], VerifiedContext | None] | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._context = context
        self._capabilities = capabilities
        self._roadguard = roadguard
        self._routing = routing
        self._route_grant = route_grant
        self._current_context = current_context or (lambda: context)
        self._clock = clock
        self._budget: RequestBudget | None = None
        self._executions: dict[str, _Execution] = {}
        self._routes: dict[str, RouteEvidence] = {}

    async def execute(
        self, call: object, context: VerifiedContext, budget: RequestBudget
    ) -> ToolResult:
        try:
            validated = parse_tool_call(call)
        except ValidationError:
            return failure(
                "invalid-call",
                ToolName.LIST_PROJECTS,
                self._context.scope,
                self._clock(),
                ErrorCode.INVALID_REQUEST,
            )
        if not same_context(self._context, context):
            return self._failure(validated, ErrorCode.FORBIDDEN)
        denied = self._turn_denial(context, budget) or authorize_call(validated, context)
        if denied is not None:
            return self._failure(validated, denied)
        if not demo_scope(context, project_required=not isinstance(validated, ListProjectsCall)):
            return self._failure(validated, ErrorCode.UNCONFIGURED)
        if not self._demo_capability(ToolName(validated.name), context):
            return self._failure(validated, ErrorCode.UNCONFIGURED)
        if isinstance(validated, DirectionsCall) and (
            self._route_grant is None or not self._route_grant.permits(validated.arguments, context)
        ):
            return self._failure(validated, ErrorCode.FORBIDDEN)
        if self._budget is not None and self._budget is not budget:
            return self._failure(validated, ErrorCode.FORBIDDEN)

        # No await between lookup and insert. A turn is serviced by one asyncio event loop.
        previous = self._executions.get(validated.call_id)
        if previous is not None and previous.call != validated:
            return self._failure(validated, ErrorCode.CONFLICT)
        if previous is None:
            if len(self._executions) >= budget.limits.max_tool_calls:
                return self._failure(validated, ErrorCode.BUDGET_EXHAUSTED)
            self._budget = budget
            task = asyncio.create_task(self._reserved(validated, context, budget))
            previous = _Execution(validated, task)
            self._executions[validated.call_id] = previous
        result = await asyncio.shield(previous.task)
        denied = self._turn_denial(context, budget)
        return self._failure(validated, denied) if denied is not None else result

    def _turn_denial(self, context: VerifiedContext, budget: RequestBudget) -> ErrorCode | None:
        if budget.cancelled:
            return ErrorCode.CANCELLED
        current = self._current_context()
        if current is None or not same_context(context, current):
            return ErrorCode.STALE_CONTEXT
        return None

    def _demo_capability(self, name: ToolName, context: VerifiedContext) -> bool:
        capability = self._capabilities.get(name, context.actor)
        return (
            capability.capability_id == name
            and capability.available
            and (capability.provenance == Provenance.DEMO)
        )

    def _failure(self, call: ToolCall, code: ErrorCode) -> ToolResult:
        return failure(call.call_id, ToolName(call.name), self._context.scope, self._clock(), code)

    async def _reserved(
        self, call: ToolCall, context: VerifiedContext, budget: RequestBudget
    ) -> ToolResult:
        try:
            decision = await budget.reserve_tool(call.call_id)
            denied = self._turn_denial(context, budget)
            if denied is not None:
                return self._failure(call, denied)
            if not decision.allowed:
                return self._failure(call, ErrorCode.BUDGET_EXHAUSTED)
            if budget.limits.timeout_ms == 0:
                return self._failure(call, ErrorCode.TIMEOUT)
            async with asyncio.timeout(budget.limits.timeout_ms / 1000):
                result = await self._dispatch(call, context)
            denied = self._turn_denial(context, budget)
            if denied is not None:
                return self._failure(call, denied)
            if (
                isinstance(call, DirectionsCall)
                and result.route is not None
                and result.route.source
            ):
                self._routes[result.route.source.source_id] = RouteEvidence(
                    call.arguments,
                    result.route,
                )
            return result
        except TimeoutError:
            return self._failure(call, ErrorCode.TIMEOUT)
        except Exception:
            return self._failure(call, ErrorCode.INTERNAL)

    async def _dispatch(self, call: ToolCall, context: VerifiedContext) -> ToolResult:
        if isinstance(call, DirectionsCall):
            return await self._route(call, context)
        if isinstance(call, (HandoffCall, TaskDraftCall)):
            route = (
                self._routes.get(call.arguments.route_evidence_id)
                if isinstance(call, HandoffCall) and call.arguments.route_evidence_id is not None
                else None
            )
            return local_draft(call, context, self._clock(), route)
        if isinstance(call, ReportCall):
            return await self._report(call, context)
        return await self._read(call, context)

    async def _read(self, call: RoadGuardRead, context: VerifiedContext) -> ToolResult:
        name = ToolName(call.name)
        if not self._demo_capability(name, context):
            return self._failure(call, ErrorCode.UNCONFIGURED)
        upstream = await self._roadguard.read(call, context)
        try:
            result = ToolResult.model_validate_json(upstream.model_dump_json())
        except (AttributeError, ValidationError):
            return self._failure(call, ErrorCode.UPSTREAM_UNAVAILABLE)
        if result.call_id != call.call_id or result.name != name or result.scope != context.scope:
            return self._failure(call, ErrorCode.UPSTREAM_UNAVAILABLE)
        if result.status not in _HAS_DATA:
            return self._failure(
                call,
                result.error.code if result.error else ErrorCode.UPSTREAM_UNAVAILABLE,
            )
        if not _valid_read(result, call, context) or result.as_of > self._clock():
            return self._failure(call, ErrorCode.UPSTREAM_UNAVAILABLE)
        return result

    async def _report(self, call: ReportCall, context: VerifiedContext) -> ToolResult:
        args = call.arguments
        common = {"call_id": call.call_id, "context_revision": call.context_revision}
        page = {"limit": args.limit, "cursor": args.cursor}
        operation: RoadGuardRead
        if args.report_kind == "queue":
            operation = PendingTasksCall.model_validate(
                dict(common, name="get_pending_tasks", arguments=page)
            )
        elif args.report_kind == "coverage":
            operation = DroneMissionsCall.model_validate(
                dict(common, name="get_drone_missions", arguments=page)
            )
        elif args.report_kind == "acceptance":
            operation = RepairStatusCall.model_validate(
                dict(common, name="get_repair_status", arguments=page)
            )
        else:
            operation = ProjectTimelineCall.model_validate(
                dict(common, name="get_project_timeline", arguments=page)
            )
        result = await self._read(operation, context)
        facts = result.facts
        if args.report_kind == "acceptance":
            facts = tuple(
                item
                for item in facts
                if item.fact_id
                in {
                    "observed_count",
                    "record_count",
                    "accepted_count",
                }
            )
        return result.model_copy(
            update={"name": ToolName.GENERATE_REPORT, "page": None, "facts": facts}
        )

    async def _route(self, call: DirectionsCall, context: VerifiedContext) -> ToolResult:
        query = call.arguments
        upstream = await self._routing.route(query, context)
        try:
            route = RoutingResult.model_validate_json(upstream.model_dump_json())
        except (AttributeError, ValidationError):
            return self._failure(call, ErrorCode.UPSTREAM_UNAVAILABLE)
        if route.status not in _HAS_DATA:
            return self._failure(
                call,
                route.error.code if route.error else ErrorCode.UPSTREAM_UNAVAILABLE,
            )
        source = route.source
        now = self._clock()
        if (
            route.travel_mode != query.travel_mode
            or route.provenance != Provenance.DEMO
            or route.geometry
            or route.error is not None
            or source is None
            or source.kind != SourceKind.FIXTURE
            or source.timestamp != route.as_of
            or source.locator != f"fixture:{query.travel_mode.value}:{query.preference}"
            or source.version != "04-route-fixture-v1"
            or not source.source_id.startswith("demo-route-")
            or not 0 <= (now - route.as_of).total_seconds() <= ROUTE_MAX_AGE.total_seconds()
            or (
                route.status == OperationStatus.SUCCESS
                and (route.distance_m is None or route.eta_s is None)
            )
        ):
            return self._failure(call, ErrorCode.UPSTREAM_UNAVAILABLE)
        return ToolResult(
            call_id=call.call_id,
            name=ToolName.GET_DIRECTIONS,
            status=route.status,
            scope=context.scope,
            provenance=Provenance.DEMO,
            as_of=route.as_of,
            route=route,
            evidence_ids=(source.source_id,),
            sources=(source,),
            facts=(
                Fact(
                    fact_id="route_preference",
                    label="Tiêu chí định tuyến DEMO",
                    unit="text",
                    value=query.preference,
                    state="known",
                    evidence_id=source.source_id,
                ),
                Fact(
                    fact_id="route_distance",
                    label="Quãng đường DEMO",
                    unit="m",
                    value=route.distance_m,
                    state="known" if route.distance_m is not None else "missing",
                    evidence_id=source.source_id,
                ),
                Fact(
                    fact_id="route_eta",
                    label="Thời gian dự kiến DEMO",
                    unit="s",
                    value=route.eta_s,
                    state="known" if route.eta_s is not None else "missing",
                    evidence_id=source.source_id,
                ),
            ),
        )


def _valid_read(result: ToolResult, call: RoadGuardRead, context: VerifiedContext) -> bool:
    page = result.page
    if (
        result.provenance != Provenance.DEMO
        or result.error is not None
        or result.route is not None
        or result.draft_text is not None
        or page is None
        or len(result.sources) != 1
        or result.evidence_ids != (result.sources[0].source_id,)
    ):
        return False
    source = result.sources[0]
    entities = {f"{item.entity.entity_type.value}/{item.entity.entity_id}" for item in page.records}

    def approved_value(fact: Fact) -> bool:
        if not isinstance(fact.value, str) or fact.value in DEMO_STATES:
            return True
        ends = fact.value.split(" → ")
        return (
            isinstance(call, ProjectTimelineCall)
            and fact.fact_id.startswith("dependency_")
            and fact.unit == "text"
            and len(ends) == 2
            and ends[0] != ends[1]
            and set(ends) <= entities
        )

    return (
        source.kind == SourceKind.FIXTURE
        and source.version == "04-demo-v1"
        and source.locator == f"fixture:{call.name}"
        and source.timestamp == result.as_of
        and source.source_id.startswith("demo-read-")
        and len(page.records) <= getattr(call.arguments, "limit", 1)
        and not (page.complete and page.next_cursor is not None)
        and (
            result.status != OperationStatus.SUCCESS
            or (page.complete and getattr(call.arguments, "cursor", None) is None)
        )
        and check_page_scope(tuple(item.entity for item in page.records), call, context)
        and all(
            item.evidence_id == source.source_id
            and plain_text(item.label)
            and item.status_code in DEMO_STATES | {None}
            for item in page.records
        )
        and all(
            fact.evidence_id == source.source_id and plain_text(fact.label) and approved_value(fact)
            for fact in result.facts
        )
    )
