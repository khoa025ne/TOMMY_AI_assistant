import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

RFC3339_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})"
)


def validate_date_input(value: object) -> object:
    if isinstance(value, datetime) or (
        isinstance(value, str) and RFC3339_TIMESTAMP.fullmatch(value)
    ):
        return value
    raise ValueError("expected RFC 3339 timestamp with offset")


def normalize_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("timestamp outside UTC range") from exc


def validate_true(value: object) -> Literal[True]:
    if value is not True:
        raise ValueError("expected true")
    return value


UTCDateTime = Annotated[
    AwareDatetime, BeforeValidator(validate_date_input), AfterValidator(normalize_utc)
]
TrueFlag = Annotated[Literal[True], BeforeValidator(validate_true)]
Identifier = Annotated[str, Field(strict=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
SourceIdentifier = Annotated[str, Field(strict=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:()\-]{0,127}$")]
Label = Annotated[str, Field(strict=True, min_length=1, max_length=160)]
Text = Annotated[str, Field(strict=True, min_length=1, max_length=4000)]
Count = Annotated[int, Field(strict=True, ge=0, le=10**12)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=100)]
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Cursor = Annotated[str, Field(strict=True, pattern=r"^[A-Za-z0-9_-]{1,512}$")]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


class Mode(StrEnum):
    GUIDE = "guide"
    ASSISTANT = "assistant"


class Role(StrEnum):
    PM = "PM"
    SUP = "SUP"


class Provenance(StrEnum):
    DEMO = "DEMO"
    VERIFIED = "VERIFIED"


class Applicability(StrEnum):
    CURRENT = "CURRENT"
    PROPOSED = "PROPOSED"
    UNKNOWN = "UNKNOWN"


class ErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    STALE_CONTEXT = "stale_context"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNSUPPORTED = "unsupported"
    BUDGET_EXHAUSTED = "budget_exhausted"
    RATE_LIMITED = "rate_limited"
    CANCELLED = "cancelled"
    UNCONFIGURED = "unconfigured"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class SafeError(WireModel):
    code: ErrorCode
    safe_message: Label
    retryable: bool = Field(strict=True)


class ErrorEnvelope(WireModel):
    error: SafeError
    trace_id: Identifier | None = None


class ActorContext(WireModel):
    actor_id: Identifier
    display_name: Label
    role: Role
    permitted_project_ids: tuple[Identifier, ...] = Field(max_length=1000)
    session_id: Identifier
    demo: bool = Field(strict=True)
    developer: bool = Field(default=False, strict=True)


class Scope(WireModel):
    conversation_id: Identifier
    project_id: Identifier | None = None
    revision: Count


class EntityType(StrEnum):
    PROJECT = "project"
    INCIDENT = "incident"
    DEFECT = "defect"
    SURVEY = "survey"
    REPAIR_PACKAGE = "repair_package"
    FIELD_TASK = "field_task"


class FilterSelection(WireModel):
    status_code: Identifier | None = None
    assigned_to_me: bool | None = Field(default=None, strict=True)


class EntityRef(WireModel):
    entity_type: EntityType
    entity_id: Identifier


class ScreenId(StrEnum):
    OVERVIEW = "overview"
    PROJECTS = "projects"
    TIMELINE = "timeline"
    ALIGNMENT = "alignment"
    INCIDENTS = "incidents"
    AI_REVIEW = "ai_review"
    SURVEYS = "surveys"
    FAST_TRACK = "fast_track"
    REPAIR_PROPOSALS = "repair_proposals"
    FIELD_TASKS = "field_tasks"
    ACCEPTANCE = "acceptance"
    MAP = "map"
    REPORTS = "reports"


class ElementId(StrEnum):
    WORK_QUEUE = "work_queue"
    PROJECT_FILTER = "project_filter"
    COVERAGE_PANEL = "coverage_panel"
    EVIDENCE_PANEL = "evidence_panel"
    STATUS_FILTER = "status_filter"


class ContextInput(WireModel):
    project_id: Identifier | None = None
    screen_id: ScreenId | None = None
    entity_type: EntityType | None = None
    entity_id: Identifier | None = None
    filter: FilterSelection | None = None
    revision: Count | None = None

    @model_validator(mode="after")
    def validate_entity_reference(self) -> Self:
        if (self.entity_type is None) != (self.entity_id is None):
            raise ValueError("entity_type and entity_id must be supplied together")
        return self


class VerifiedContext(WireModel):
    actor: ActorContext
    scope: Scope
    screen_id: ScreenId | None = None
    entity: EntityRef | None = None
    filter: FilterSelection | None = None
    verified_at: UTCDateTime

    @model_validator(mode="after")
    def validate_project_scope(self) -> Self:
        project_id = self.scope.project_id
        if project_id is not None and project_id not in self.actor.permitted_project_ids:
            raise ValueError("project is outside actor scope")
        return self


class SourceKind(StrEnum):
    DOCUMENT = "document"
    API = "api"
    ROUTING = "routing"
    FIXTURE = "fixture"


class SourceCitation(WireModel):
    source_id: SourceIdentifier
    version: Label
    locator: Label
    kind: SourceKind
    timestamp: UTCDateTime
    applicability: Applicability
    project_id: Identifier | None = None
    entity: EntityRef | None = None


class Fact(WireModel):
    fact_id: Identifier
    label: Label
    value: Text | bool | Count | FiniteNumber | None
    unit: Literal["count", "m", "km", "s", "min", "percent", "ratio", "status", "text", "bool"]
    state: Literal["known", "partial", "stale", "missing", "unsupported"]
    evidence_id: Identifier

    @model_validator(mode="after")
    def validate_value(self) -> Self:
        if self.state in {"missing", "unsupported"} and self.value is not None:
            raise ValueError("fact state does not allow a value")
        if self.state == "known" and self.value is None:
            raise ValueError("known fact requires a value")
        return self


class Coordinate(WireModel):
    latitude: Annotated[float, Field(strict=True, ge=-90, le=90)]
    longitude: Annotated[float, Field(strict=True, ge=-180, le=180)]
