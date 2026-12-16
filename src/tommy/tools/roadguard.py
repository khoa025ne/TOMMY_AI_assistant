"""GET-only synthetic transport. No HTTP client for future production hosts."""

import asyncio
from datetime import timedelta

import httpx
from pydantic import ValidationError

from tommy.contracts.common import ErrorCode, Role, VerifiedContext
from tommy.contracts.tools import (
    DirectionsCall,
    HandoffCall,
    ReportCall,
    RoadGuardRead,
    TaskDraftCall,
    ToolName,
    ToolResult,
)

from .authorization import authorize_call, demo_scope, parse_tool_call
from .capabilities import DEMO_PROJECT
from .projections import FixturePage, explicit_entity, project_page
from .results import Clock, failure, utc_now

_MOCK_ENDPOINT = "http://127.0.0.1/_tommy_demo/read"
_STATUS_ERRORS = {
    401: ErrorCode.FORBIDDEN,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    429: ErrorCode.RATE_LIMITED,
}


class MockRoadGuardRead:
    def __init__(
        self,
        transport: httpx.MockTransport | None = None,
        *,
        demo: bool = False,
        clock: Clock = utc_now,
        max_age: timedelta = timedelta(minutes=15),
        timeout_s: float = 2.0,
    ) -> None:
        if transport is not None and type(transport) is not httpx.MockTransport:
            raise TypeError("RoadGuard requires an HTTPX MockTransport")
        self._transport = transport if transport is not None else httpx.MockTransport(self._fixture)
        self._demo = demo
        self._clock = clock
        self._max_age = max_age
        self._timeout_s = timeout_s

    async def read(self, operation: RoadGuardRead, context: VerifiedContext) -> ToolResult:
        name = ToolName(operation.name)

        def reject(code: ErrorCode) -> ToolResult:
            return failure(operation.call_id, name, context.scope, self._clock(), code)

        try:
            validated = parse_tool_call(operation)
        except (ValidationError, ValueError):
            return reject(ErrorCode.INVALID_REQUEST)
        if isinstance(validated, (DirectionsCall, HandoffCall, ReportCall, TaskDraftCall)):
            return reject(ErrorCode.UNSUPPORTED)
        denied = authorize_call(validated, context)
        if denied is not None:
            return reject(denied)
        if not self._demo or not demo_scope(
            context, project_required=name != ToolName.LIST_PROJECTS
        ):
            return reject(ErrorCode.UNCONFIGURED)
        if name == ToolName.CHECK_ACTION_ELIGIBILITY:
            return reject(ErrorCode.UNSUPPORTED)

        arguments = validated.arguments
        params = {
            "operation": name.value,
            "role": context.actor.role.value,
            "limit": str(getattr(arguments, "limit", 1)),
        }
        cursor = getattr(arguments, "cursor", None)
        if cursor is not None:
            params["cursor"] = cursor
        entity = explicit_entity(validated)
        if entity is not None:
            params["entity"] = entity.entity_id
        selection = getattr(arguments, "filter", None)
        if selection is not None:
            if selection.status_code not in {"demo_open", None}:
                return reject(ErrorCode.UNSUPPORTED)
            if selection.status_code is not None:
                params["status"] = selection.status_code
            if selection.assigned_to_me is True:
                params["assigned"] = context.actor.actor_id

        try:
            async with (
                asyncio.timeout(self._timeout_s),
                httpx.AsyncClient(
                    transport=self._transport, follow_redirects=False, trust_env=False
                ) as client,
            ):
                response = await client.get(_MOCK_ENDPOINT, params=params)
            if response.status_code != 200:
                return reject(
                    _STATUS_ERRORS.get(response.status_code, ErrorCode.UPSTREAM_UNAVAILABLE)
                )
            if len(response.content) > 256_000:
                return reject(ErrorCode.UPSTREAM_UNAVAILABLE)
            page = FixturePage.model_validate_json(response.content)
            return project_page(page, validated, context, self._clock(), self._max_age)
        except (TimeoutError, httpx.TimeoutException):
            return reject(ErrorCode.TIMEOUT)
        except (httpx.HTTPError, ValueError):
            return reject(ErrorCode.UPSTREAM_UNAVAILABLE)

    def _fixture(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        role = Role(params["role"])

        def row(
            kind: str, entity_id: str, state: str = "demo_open", **fields: object
        ) -> dict[str, object]:
            return {
                "project_id": DEMO_PROJECT,
                "entity": {"entity_type": kind, "entity_id": entity_id},
                "state": state,
                **fields,
            }

        task = row("field_task", "demo-task", assigned_to_actor="demo-pm", field_submission_count=1)
        package = row("repair_package", "demo-package", "demo_closed", acceptance_recorded=True)
        review = row(
            "repair_package",
            "demo-package-review",
            assigned_to_actor="demo-sup",
            acceptance_recorded=False,
        )
        survey = row(
            "survey",
            "demo-survey",
            planned_chunks=["demo-a", "demo-b", "demo-c"],
            uploaded_chunks=["demo-a", "demo-c"],
        )
        timeline = [dict(package, depends_on=[]), dict(task, depends_on=[package["entity"]])]
        rows = {
            ToolName.LIST_PROJECTS: [row("project", DEMO_PROJECT)],
            ToolName.GET_PROJECT_TIMELINE: timeline,
            ToolName.GET_PENDING_TASKS: [task] if role == Role.PM else [review],
            ToolName.GET_DRONE_MISSIONS: [survey],
            ToolName.GET_REPAIR_STATUS: [package, review],
            ToolName.GET_DEFECT_DETAILS: [row("defect", "demo-defect", defect_evidence_count=1)],
            ToolName.GET_FIELD_RESULTS: [task],
        }[ToolName(params["operation"])]

        if "entity" in params:
            key = params["entity"]
            rows = [
                item
                for item in rows
                if item["entity"]
                == {
                    "entity_type": {
                        ToolName.GET_REPAIR_STATUS: "repair_package",
                        ToolName.GET_DEFECT_DETAILS: "defect",
                        ToolName.GET_FIELD_RESULTS: "field_task",
                    }[ToolName(params["operation"])],
                    "entity_id": key,
                }
            ]
            if not rows:
                return httpx.Response(404)
        if "status" in params:
            rows = [item for item in rows if item["state"] == params["status"]]
        if "assigned" in params:
            rows = [item for item in rows if item.get("assigned_to_actor") == params["assigned"]]
        offset = 0
        if "cursor" in params:
            if params["cursor"] != f"demo_{params['operation']}_{role.value}_1" or len(rows) < 2:
                return httpx.Response(404)
            offset = 1
        end = offset + int(params["limit"])
        complete = end >= len(rows)
        return httpx.Response(
            200,
            json={
                "project_id": DEMO_PROJECT,
                "role": role,
                "as_of": self._clock().isoformat(),
                "complete": complete,
                "next_cursor": None if complete else f"demo_{params['operation']}_{role.value}_1",
                "rows": rows[offset:end],
            },
        )
