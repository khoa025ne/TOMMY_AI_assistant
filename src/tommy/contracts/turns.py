from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .actions import Action
from .common import (
    ContextInput,
    Count,
    EntityRef,
    Fact,
    Identifier,
    Label,
    Mode,
    Provenance,
    SafeError,
    Scope,
    SourceCitation,
    SourceIdentifier,
    SourceKind,
    Text,
    UTCDateTime,
    WireModel,
)

Vnd = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=4)]
ModelAttempts = Annotated[int, Field(strict=True, ge=0, le=3)]


class TurnStatus(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    CLARIFICATION = "clarification"
    UNSUPPORTED = "unsupported"
    ERROR = "error"
    CANCELLED = "cancelled"


class TurnRequest(WireModel):
    conversation_id: Identifier
    client_turn_id: Identifier
    mode: Mode
    message: Text
    context: ContextInput | None = None


class Usage(WireModel):
    model_attempts: ModelAttempts = 0
    model_successes: ModelAttempts = 0
    model_failures: ModelAttempts = 0
    embedding_calls: Count = 0
    roadguard_calls: Count = 0
    routing_calls: Count = 0
    retrieval_calls: Count = 0
    tool_calls: Count = 0
    cache_hits: Count = 0
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    estimated_vnd: Vnd | None = None
    reported_vnd: Vnd | None = None
    pricing_version: Identifier | None = None
    latency_ms: Count = 0

    @model_validator(mode="after")
    def validate_attempts(self) -> Self:
        if self.model_successes + self.model_failures > self.model_attempts:
            raise ValueError("outcomes exceed reserved attempts")
        return self


class GuideEvidenceKind(StrEnum):
    PROJECT_EVENT = "project_event"
    VERIFIED_STATE = "verified_state"
    DEMO_EVENT = "demo_event"


class GuideEvidence(WireModel):
    evidence_id: Identifier
    step_id: Identifier
    kind: GuideEvidenceKind
    scope: Scope
    observed_at: UTCDateTime
    source_ids: tuple[SourceIdentifier, ...] = Field(min_length=1, max_length=20)
    readback: SourceCitation | None = None
    entity: EntityRef | None = None


class GuideCondition(WireModel):
    kind: GuideEvidenceKind
    predicate_id: Identifier
    description: Label


class GuideStep(WireModel):
    step_id: Identifier
    title: Label
    instruction: Text
    precondition: GuideCondition | None = None
    completion_criterion: GuideCondition
    target_action: Action | None = None
    source_ids: tuple[SourceIdentifier, ...] = Field(min_length=1, max_length=20)


class GuideProgress(WireModel):
    actor_id: Identifier
    course_id: Identifier
    version: Identifier
    provenance: Provenance
    revision: Count
    completed: tuple[GuideEvidence, ...] = Field(default=(), max_length=200)


class GuideView(WireModel):
    course_id: Identifier
    version: Identifier
    step: GuideStep | None = None
    progress_revision: Count
    completed_step_ids: tuple[Identifier, ...] = Field(default=(), max_length=200)
    completed: tuple[GuideEvidence, ...] = Field(default=(), max_length=200)


class TurnResponse(WireModel):
    turn_id: Identifier
    status: TurnStatus
    message: Text
    scope: Scope
    provenance: Provenance
    sources: tuple[SourceCitation, ...] = Field(default=(), max_length=30)
    facts: tuple[Fact, ...] = Field(default=(), max_length=40)
    actions: tuple[Action, ...] = Field(default=(), max_length=8)
    guide: GuideView | None = None
    warnings: tuple[Label, ...] = Field(default=(), max_length=10)
    usage: Usage
    trace_id: Identifier
    as_of: UTCDateTime
    error: SafeError | None = None

    @model_validator(mode="after")
    def validate_response(self) -> Self:
        if self.provenance == Provenance.VERIFIED and any(
            source.kind == SourceKind.FIXTURE for source in self.sources
        ):
            raise ValueError("verified response cannot cite a fixture source")
        actions = self.actions
        if self.guide and self.guide.step and self.guide.step.target_action:
            actions = (*actions, self.guide.step.target_action)
        if any(a.scope != self.scope or a.provenance != self.provenance for a in actions):
            raise ValueError("response action scope or provenance mismatch")
        if actions and self.status not in {TurnStatus.OK, TurnStatus.PARTIAL}:
            raise ValueError("response status cannot expose actions")
        if self.status in {TurnStatus.ERROR, TurnStatus.CANCELLED} and self.error is None:
            raise ValueError("error details required")
        return self


class StreamStart(WireModel):
    event: Literal["start"]
    turn_id: Identifier


class StreamProgress(WireModel):
    event: Literal["progress"]
    stage: Literal["context", "retrieval", "model", "tool", "validation"]


class StreamFinal(WireModel):
    event: Literal["final"]
    response: TurnResponse


class StreamError(WireModel):
    event: Literal["error"]
    error: SafeError


class StreamDone(WireModel):
    event: Literal["done"]
    turn_id: Identifier


StreamEvent = Annotated[
    StreamStart | StreamProgress | StreamFinal | StreamError | StreamDone,
    Field(discriminator="event"),
]
