from enum import StrEnum
from typing import Literal

from pydantic import Field

from .common import (
    Count,
    Cursor,
    Identifier,
    Label,
    Scope,
    UTCDateTime,
    WireModel,
)
from .turns import TurnRequest, TurnResponse, Vnd


class ConversationSummary(WireModel):
    scope: Scope
    title: Label
    updated_at: UTCDateTime


class ConversationPage(WireModel):
    items: tuple[ConversationSummary, ...] = Field(max_length=100)
    next_cursor: Cursor | None = None


class StoredTurn(WireModel):
    request: TurnRequest
    response: TurnResponse


class ConversationDetail(WireModel):
    conversation: ConversationSummary
    turns: tuple[StoredTurn, ...] = Field(max_length=100)
    next_cursor: Cursor | None = None


class ClaimStatus(StrEnum):
    NEW = "new"
    IN_FLIGHT = "in_flight"
    REPLAY = "replay"
    CONFLICT = "conflict"
    FORBIDDEN = "forbidden"


class TurnClaim(WireModel):
    status: ClaimStatus
    turn_id: Identifier | None = None
    response: TurnResponse | None = None


class CancelResult(WireModel):
    turn_id: Identifier
    status: Literal["cancelled", "already_final"]


class TraceEventKind(StrEnum):
    CONTEXT = "context"
    ROUTER = "router"
    RETRIEVAL = "retrieval"
    MODEL = "model"
    TOOL = "tool"
    VALIDATOR = "validator"
    BUDGET = "budget"
    TURN = "turn"


class TraceMetadata(WireModel):
    reason_code: Identifier | None = None
    capability_id: Identifier | None = None
    item_count: Count | None = None
    attempt: Count | None = None


class TraceEvent(WireModel):
    trace_id: Identifier
    kind: TraceEventKind
    timestamp: UTCDateTime
    duration_ms: Count
    status: Literal["ok", "partial", "denied", "unavailable", "error", "cancelled"]
    metadata: TraceMetadata = Field(default_factory=TraceMetadata)


class TraceReport(WireModel):
    trace_id: Identifier
    events: tuple[TraceEvent, ...] = Field(max_length=100)


class KnowledgeStatus(WireModel):
    status: Literal["ready", "unavailable", "stale"]
    generation: Identifier | None = None
    approved_sources: Count
    indexed_chunks: Count
    as_of: UTCDateTime


class EvalReport(WireModel):
    report_id: Identifier
    executed_at: UTCDateTime
    passed: Count
    failed: Count
    blocked: Count
    not_run: Count
    evaluation_type: Literal["offline_contract", "live_model", "live_integration"]


class AggregateUsage(WireModel):
    model_attempts: Count = 0
    model_successes: Count = 0
    model_failures: Count = 0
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
    latency_ms: Count = 0


class UsageReport(WireModel):
    from_time: UTCDateTime
    to_time: UTCDateTime
    usage: AggregateUsage
