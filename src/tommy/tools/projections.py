"""Projection of the synthetic read envelope to the frozen public types."""

from datetime import datetime, timedelta
from hashlib import sha256
from typing import Literal

from pydantic import Field

from tommy.contracts.common import (
    Applicability,
    Count,
    Cursor,
    EntityRef,
    EntityType,
    Fact,
    Identifier,
    Provenance,
    Role,
    SourceCitation,
    SourceKind,
    UTCDateTime,
    VerifiedContext,
    WireModel,
)
from tommy.contracts.tools import (
    DefectDetailsCall,
    FieldResultsCall,
    ListProjectsCall,
    OperationStatus,
    PendingTasksCall,
    ReadPage,
    ReadRecord,
    RepairStatusCall,
    RoadGuardRead,
    ToolName,
    ToolResult,
)

DEMO_STATES = frozenset({"demo_open", "demo_closed"})
_ENTITY_TYPES = {
    ToolName.LIST_PROJECTS: {EntityType.PROJECT},
    ToolName.GET_PROJECT_TIMELINE: {
        EntityType.PROJECT,
        EntityType.FIELD_TASK,
        EntityType.SURVEY,
        EntityType.REPAIR_PACKAGE,
    },
    ToolName.GET_PENDING_TASKS: {EntityType.FIELD_TASK, EntityType.REPAIR_PACKAGE},
    ToolName.GET_DRONE_MISSIONS: {EntityType.SURVEY},
    ToolName.GET_REPAIR_STATUS: {EntityType.REPAIR_PACKAGE},
    ToolName.GET_DEFECT_DETAILS: {EntityType.DEFECT},
    ToolName.GET_FIELD_RESULTS: {EntityType.FIELD_TASK},
}
_LABELS = {
    EntityType.PROJECT: "Dự án DEMO",
    EntityType.FIELD_TASK: "Công việc hiện trường DEMO",
    EntityType.SURVEY: "Khảo sát DEMO",
    EntityType.REPAIR_PACKAGE: "Gói sửa chữa DEMO",
    EntityType.DEFECT: "Hư hỏng DEMO",
}


class FixtureRow(WireModel):
    entity: EntityRef
    project_id: Identifier
    state: Identifier | None = None
    depends_on: tuple[EntityRef, ...] | None = Field(default=None, max_length=20)
    planned_chunks: tuple[Identifier, ...] | None = Field(default=None, max_length=100)
    uploaded_chunks: tuple[Identifier, ...] | None = Field(default=None, max_length=100)
    assigned_to_actor: Identifier | None = None
    acceptance_recorded: bool | None = Field(default=None, strict=True)
    defect_evidence_count: Count | None = None
    field_submission_count: Count | None = None


class FixturePage(WireModel):
    project_id: Identifier
    role: Role
    as_of: UTCDateTime
    rows: tuple[FixtureRow, ...] = Field(max_length=100)
    next_cursor: Cursor | None = None
    complete: bool = Field(strict=True)


def explicit_entity(operation: RoadGuardRead) -> EntityRef | None:
    if isinstance(operation, DefectDetailsCall):
        return EntityRef(entity_type=EntityType.DEFECT, entity_id=operation.arguments.defect_id)
    if isinstance(operation, FieldResultsCall):
        return EntityRef(entity_type=EntityType.FIELD_TASK, entity_id=operation.arguments.task_id)
    if isinstance(operation, RepairStatusCall) and operation.arguments.package_id:
        return EntityRef(
            entity_type=EntityType.REPAIR_PACKAGE, entity_id=operation.arguments.package_id
        )
    return None


def check_page_scope(
    records: tuple[EntityRef, ...], operation: RoadGuardRead, context: VerifiedContext
) -> bool:
    expected = explicit_entity(operation)
    allowed_types = _ENTITY_TYPES.get(ToolName(operation.name), set())
    if isinstance(operation, PendingTasksCall):
        allowed_types = {
            EntityType.FIELD_TASK if context.actor.role == Role.PM else EntityType.REPAIR_PACKAGE
        }
    if expected is not None and any(entity != expected for entity in records):
        return False
    return len(set(records)) == len(records) and all(
        entity.entity_type in allowed_types
        and entity.entity_id.startswith("demo-")
        and (
            entity.entity_type != EntityType.PROJECT
            or (
                entity.entity_id in context.actor.permitted_project_ids
                and context.scope.project_id in {None, entity.entity_id}
            )
        )
        for entity in records
    )


def project_page(
    page: FixturePage,
    operation: RoadGuardRead,
    context: VerifiedContext,
    now: datetime,
    max_age: timedelta,
) -> ToolResult:
    name = ToolName(operation.name)
    row_entities = tuple(row.entity for row in page.rows)
    arguments = operation.arguments
    limit = getattr(arguments, "limit", 1)
    cursor = getattr(arguments, "cursor", None)
    if (
        page.project_id not in context.actor.permitted_project_ids
        or (
            not isinstance(operation, ListProjectsCall)
            and page.project_id != context.scope.project_id
        )
        or (context.scope.project_id is not None and page.project_id != context.scope.project_id)
        or page.role != context.actor.role
        or len(page.rows) > limit
        or (page.complete and page.next_cursor is not None)
        or (page.next_cursor is not None and page.next_cursor == cursor)
        or page.as_of > now
        or not check_page_scope(row_entities, operation, context)
        or any(row.project_id != page.project_id for row in page.rows)
        or any(
            row.entity.entity_type == EntityType.PROJECT and row.entity.entity_id != page.project_id
            for row in page.rows
        )
    ):
        raise ValueError("invalid fixture page scope")

    if isinstance(operation, PendingTasksCall):
        selection = operation.arguments.filter
        assigned = selection is not None and selection.assigned_to_me is True
        if any(
            row.state != "demo_open"
            or (assigned and row.assigned_to_actor != context.actor.actor_id)
            for row in page.rows
        ):
            raise ValueError("invalid fixture queue projection")

    # Call IDs are deliberately absent so replay of the same source page retains its citation.
    namespace = (
        context.actor.actor_id,
        context.actor.session_id,
        context.scope.model_dump_json(),
        name.value,
        arguments.model_dump_json(),
        page.model_dump_json(),
    )
    evidence_id = "demo-read-" + sha256("\x00".join(namespace).encode()).hexdigest()[:32]
    stale = now - page.as_of > max_age
    complete = page.complete and cursor is None
    unknown_states = any(row.state not in DEMO_STATES for row in page.rows)
    facts: list[Fact] = []

    def count(fact_id: str, label: str, value: int | None, *, observed: bool = False) -> None:
        state: Literal["known", "missing", "partial", "stale"] = "known"
        if stale:
            value, state = None, "stale"
        elif not complete and not observed:
            value, state = None, "partial"
        elif value is None:
            state = "missing"
        facts.append(
            Fact(
                fact_id=fact_id,
                label=label,
                value=value,
                unit="count",
                state=state,
                evidence_id=evidence_id,
            )
        )

    count("observed_count", "Số hồ sơ quan sát trong trang", len(page.rows), observed=True)
    count("record_count", "Số hồ sơ trong tập đọc", len(page.rows))
    if name in {ToolName.GET_PROJECT_TIMELINE, ToolName.GET_REPAIR_STATUS}:
        closed = None if unknown_states else sum(row.state == "demo_closed" for row in page.rows)
        count("closed_count", "Số hồ sơ DEMO đã đóng trong tập đọc", closed)
    if name == ToolName.GET_REPAIR_STATUS:
        accepted = (
            sum(row.acceptance_recorded is True for row in page.rows)
            if all(row.acceptance_recorded is not None for row in page.rows)
            else None
        )
        count("accepted_count", "Số gói có xác nhận nghiệm thu DEMO", accepted)
    dependencies_truncated = False
    if name == ToolName.GET_PROJECT_TIMELINE:
        known = set(row_entities)
        edges = {
            (row.entity, dependency) for row in page.rows for dependency in row.depends_on or ()
        }
        if any(dependent == dependency for dependent, dependency in edges):
            raise ValueError("self dependency")
        dependencies_complete = all(row.depends_on is not None for row in page.rows) and all(
            dependency in known for _, dependency in edges
        )
        count(
            "dependency_count",
            "Số quan hệ phụ thuộc có chứng cứ",
            len(edges) if dependencies_complete else None,
        )
        visible_edges = sorted(
            f"{dependent.entity_type.value}/{dependent.entity_id} → "
            f"{dependency.entity_type.value}/{dependency.entity_id}"
            for dependent, dependency in edges
            if dependency in known
        )
        if not stale:
            dependencies_truncated = len(visible_edges) > 40
            facts.extend(
                Fact(
                    fact_id=f"dependency_{index}",
                    label="Hồ sơ phụ thuộc vào",
                    value=edge,
                    unit="text",
                    state="known",
                    evidence_id=evidence_id,
                )
                for index, edge in enumerate(visible_edges[:40], start=1)
            )
    if name == ToolName.GET_DRONE_MISSIONS:
        planned, uploaded = _chunk_counts(page.rows)
        count("uploaded_chunk_count", "Số phần dữ liệu đã tải lên", uploaded)
        count("planned_chunk_count", "Số phần dữ liệu theo kế hoạch", planned)
        facts.append(
            Fact(
                fact_id="op_return",
                label="Operator đã trở về",
                unit="bool",
                state="unsupported",
                value=None,
                evidence_id=evidence_id,
            )
        )
    if name in {ToolName.GET_DEFECT_DETAILS, ToolName.GET_FIELD_RESULTS}:
        facts.append(
            Fact(
                fact_id="record_status",
                label="Trạng thái hồ sơ DEMO",
                unit="status",
                value=page.rows[0].state
                if page.rows and not unknown_states and not stale
                else None,
                state="stale"
                if stale
                else "missing"
                if unknown_states or not page.rows
                else "known",
                evidence_id=evidence_id,
            )
        )
        detail = page.rows[0] if page.rows else None
        if name == ToolName.GET_DEFECT_DETAILS:
            count(
                "defect_evidence_count",
                "Số chứng cứ hư hỏng DEMO",
                detail.defect_evidence_count if detail else None,
            )
        else:
            count(
                "field_submission_count",
                "Số lần nộp có biên nhận DEMO",
                detail.field_submission_count if detail else None,
            )

    partial = (
        not complete
        or unknown_states
        or dependencies_truncated
        or any(fact.state in {"partial", "stale", "missing"} for fact in facts)
    )
    return ToolResult(
        call_id=operation.call_id,
        name=name,
        status=OperationStatus.PARTIAL if partial else OperationStatus.SUCCESS,
        scope=context.scope,
        provenance=Provenance.DEMO,
        as_of=page.as_of,
        evidence_ids=(evidence_id,),
        sources=(
            SourceCitation(
                source_id=evidence_id,
                version="04-demo-v1",
                locator=f"fixture:{name.value}",
                kind=SourceKind.FIXTURE,
                timestamp=page.as_of,
                applicability=Applicability.UNKNOWN,
                project_id=page.project_id,
                entity=explicit_entity(operation),
            ),
        ),
        facts=tuple(facts),
        page=ReadPage(
            records=tuple(
                ReadRecord(
                    entity=row.entity,
                    label=_LABELS[row.entity.entity_type],
                    status_code=row.state if row.state in DEMO_STATES and not stale else None,
                    evidence_id=evidence_id,
                    project_id=row.project_id,
                )
                for row in page.rows
            ),
            next_cursor=page.next_cursor,
            complete=page.complete,
        ),
    )


def _chunk_counts(rows: tuple[FixtureRow, ...]) -> tuple[int | None, int | None]:
    planned_count = 0
    uploaded_count = 0
    uploaded_known = True
    for row in rows:
        if row.planned_chunks is None:
            return None, None
        planned = set(row.planned_chunks)
        if len(planned) != len(row.planned_chunks) or any(
            not item.startswith("demo-") for item in planned
        ):
            raise ValueError("invalid planned chunks")
        planned_count += len(planned)
        if row.uploaded_chunks is None:
            uploaded_known = False
            continue
        uploaded = set(row.uploaded_chunks)
        if len(uploaded) != len(row.uploaded_chunks) or not uploaded <= planned:
            raise ValueError("invalid uploaded chunks")
        uploaded_count += len(uploaded)
    return planned_count, uploaded_count if uploaded_known else None
