from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from .common import (
    Coordinate,
    Count,
    Cursor,
    EntityRef,
    Fact,
    FilterSelection,
    Identifier,
    Label,
    PageSize,
    Provenance,
    SafeError,
    Scope,
    SourceCitation,
    Text,
    UTCDateTime,
    WireModel,
)


class ToolName(StrEnum):
    LIST_PROJECTS = "list_projects"
    GET_PROJECT_TIMELINE = "get_project_timeline"
    GET_PENDING_TASKS = "get_pending_tasks"
    GET_DRONE_MISSIONS = "get_drone_missions"
    GET_REPAIR_STATUS = "get_repair_status"
    CHECK_ACTION_ELIGIBILITY = "check_action_eligibility"
    GET_DEFECT_DETAILS = "get_defect_details"
    GET_FIELD_RESULTS = "get_field_results"
    GET_DIRECTIONS = "get_directions"
    PREPARE_HANDOFF = "prepare_handoff"
    PREPARE_TASK_DRAFT = "prepare_task_draft"
    GENERATE_REPORT = "generate_report"


class TravelMode(StrEnum):
    WALK = "walk"
    CAR = "car"
    MOTORCYCLE = "motorcycle"


class RoutingQuery(WireModel):
    origin: Coordinate
    destination: Coordinate
    travel_mode: TravelMode
    preference: Literal["shortest", "fastest"]


class OperationStatus(StrEnum):
    SUCCESS = "success"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    FORBIDDEN = "forbidden"
    ERROR = "error"


class RoutingResult(WireModel):
    status: OperationStatus
    travel_mode: TravelMode
    distance_m: Count | None = None
    eta_s: Count | None = None
    geometry: tuple[Coordinate, ...] = Field(default=(), max_length=2000)
    source: SourceCitation | None = None
    as_of: UTCDateTime
    provenance: Provenance | None = None
    error: SafeError | None = None


class ListArgs(WireModel):
    limit: PageSize = 20
    cursor: Cursor | None = None


class QueueArgs(ListArgs):
    filter: FilterSelection | None = None


class RepairArgs(ListArgs):
    package_id: Identifier | None = None


class EligibilityArgs(WireModel):
    entity: EntityRef
    criterion: Literal["fast_track", "normal_approval", "normal_acceptance"]


class DefectArgs(WireModel):
    defect_id: Identifier


class FieldArgs(ListArgs):
    task_id: Identifier


class HandoffArgs(WireModel):
    entity: EntityRef
    recipient_label: Label | None = None
    route_evidence_id: Identifier | None = None


class TaskDraftArgs(WireModel):
    title: Label
    notes: Text | None = None
    entity: EntityRef | None = None


class ReportArgs(ListArgs):
    report_kind: Literal["progress", "queue", "coverage", "acceptance"]


class ToolCallBase(WireModel):
    call_id: Identifier
    context_revision: Count


class ListProjectsCall(ToolCallBase):
    name: Literal["list_projects"]
    arguments: ListArgs


class ProjectTimelineCall(ToolCallBase):
    name: Literal["get_project_timeline"]
    arguments: ListArgs


class PendingTasksCall(ToolCallBase):
    name: Literal["get_pending_tasks"]
    arguments: QueueArgs


class DroneMissionsCall(ToolCallBase):
    name: Literal["get_drone_missions"]
    arguments: ListArgs


class RepairStatusCall(ToolCallBase):
    name: Literal["get_repair_status"]
    arguments: RepairArgs


class ActionEligibilityCall(ToolCallBase):
    name: Literal["check_action_eligibility"]
    arguments: EligibilityArgs


class DefectDetailsCall(ToolCallBase):
    name: Literal["get_defect_details"]
    arguments: DefectArgs


class FieldResultsCall(ToolCallBase):
    name: Literal["get_field_results"]
    arguments: FieldArgs


class DirectionsCall(ToolCallBase):
    name: Literal["get_directions"]
    arguments: RoutingQuery


class HandoffCall(ToolCallBase):
    name: Literal["prepare_handoff"]
    arguments: HandoffArgs


class TaskDraftCall(ToolCallBase):
    name: Literal["prepare_task_draft"]
    arguments: TaskDraftArgs


class ReportCall(ToolCallBase):
    name: Literal["generate_report"]
    arguments: ReportArgs


ToolCall = Annotated[
    ListProjectsCall
    | ProjectTimelineCall
    | PendingTasksCall
    | DroneMissionsCall
    | RepairStatusCall
    | ActionEligibilityCall
    | DefectDetailsCall
    | FieldResultsCall
    | DirectionsCall
    | HandoffCall
    | TaskDraftCall
    | ReportCall,
    Field(discriminator="name"),
]

RoadGuardRead = (
    ListProjectsCall
    | ProjectTimelineCall
    | PendingTasksCall
    | DroneMissionsCall
    | RepairStatusCall
    | ActionEligibilityCall
    | DefectDetailsCall
    | FieldResultsCall
)


class ReadRecord(WireModel):
    entity: EntityRef
    label: Label
    status_code: Identifier | None = None
    evidence_id: Identifier
    project_id: Identifier | None = None


class ReadPage(WireModel):
    records: tuple[ReadRecord, ...] = Field(default=(), max_length=100)
    next_cursor: Cursor | None = None
    complete: bool = Field(strict=True)


class ToolResult(WireModel):
    call_id: Identifier
    name: ToolName
    status: OperationStatus
    scope: Scope
    provenance: Provenance | None = None
    as_of: UTCDateTime
    evidence_ids: tuple[Identifier, ...] = Field(default=(), max_length=50)
    sources: tuple[SourceCitation, ...] = Field(default=(), max_length=30)
    facts: tuple[Fact, ...] = Field(default=(), max_length=50)
    page: ReadPage | None = None
    route: RoutingResult | None = None
    draft_text: Text | None = None
    error: SafeError | None = None


class CapabilityId(StrEnum):
    MODEL = "model"
    EMBEDDING = "embedding"
    RETRIEVAL = "retrieval"
    GUIDE = "guide"
    ROADGUARD = "roadguard"
    ROUTING = "routing"
    NAVIGATION = "navigation"
    TURN = "turn"
    STREAM = "stream"
    LAB = "lab"


class Capability(WireModel):
    capability_id: CapabilityId | ToolName
    configured: bool = Field(strict=True)
    verified: bool = Field(strict=True)
    available: bool = Field(strict=True)
    provenance: Provenance | None = None
    reason: Identifier
