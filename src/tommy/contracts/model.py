from enum import StrEnum
from typing import Annotated, Literal, Protocol

from pydantic import Field

from .common import (
    Applicability,
    Count,
    EntityRef,
    FiniteNumber,
    Identifier,
    Label,
    Provenance,
    SafeError,
    Scope,
    SourceCitation,
    SourceIdentifier,
    Text,
    TrueFlag,
    VerifiedContext,
    WireModel,
)
from .tools import ToolCall, ToolName
from .turns import ModelAttempts, Usage, Vnd


class BudgetLimits(WireModel):
    max_model_attempts: ModelAttempts = 3
    max_tool_calls: Count = 8
    max_tool_rounds: Count = 2
    max_input_bytes: Count = 24000
    max_output_tokens: Count = 1200
    timeout_ms: Count = 20000
    max_vnd: Vnd | None = None
    user_daily_vnd: Vnd | None = None
    user_monthly_vnd: Vnd | None = None
    total_monthly_vnd: Vnd | None = None


class BudgetDecision(WireModel):
    allowed: bool = Field(strict=True)
    reason: Identifier


class RequestBudget(Protocol):
    @property
    def limits(self) -> BudgetLimits: ...
    @property
    def cancelled(self) -> bool: ...
    async def reserve_model(self, estimated_vnd: Vnd | None) -> BudgetDecision: ...
    async def reserve_tool(self, call_id: Identifier) -> BudgetDecision: ...
    async def reserve_round(self) -> BudgetDecision: ...
    async def usage(self) -> Usage: ...


class EvidenceChunk(WireModel):
    chunk_id: Identifier
    source: SourceCitation
    text: Text
    score: FiniteNumber
    untrusted: TrueFlag = True
    scope: Scope | None = None
    entity: EntityRef | None = None


class RetrievalQuery(WireModel):
    text: Text
    context: VerifiedContext
    versions: tuple[Identifier, ...] = Field(default=(), max_length=30)
    source_ids: tuple[SourceIdentifier, ...] = Field(default=(), max_length=30)
    applicability: Literal[Applicability.CURRENT, Applicability.PROPOSED] = Applicability.CURRENT
    limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 5
    max_evidence_chars: Annotated[int, Field(strict=True, ge=1, le=20000)] = 6000


class RetrievalResult(WireModel):
    status: Literal["found", "no_evidence", "conflict", "unavailable"]
    evidence: tuple[EvidenceChunk, ...] = Field(default=(), max_length=20)


class ModelMessage(WireModel):
    role: Literal["user", "assistant"]
    text: Text


class ModelRequest(WireModel):
    scope: Scope
    provenance: Provenance | None = None
    policy_version: Identifier
    policy_instructions: Text
    skill_instructions: tuple[Text, ...] = Field(default=(), max_length=6)
    visible_context: Text | None = None
    evidence: tuple[EvidenceChunk, ...] = Field(default=(), max_length=20)
    messages: tuple[ModelMessage, ...] = Field(min_length=1, max_length=12)
    allowed_tools: tuple[ToolName, ...] = Field(default=(), max_length=12)
    output_mode: Literal["text", "json", "tool_calls"]
    limits: BudgetLimits


class FinishReason(StrEnum):
    COMPLETE = "complete"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    UNAVAILABLE = "unavailable"
    ERROR = "error"
    CANCELLED = "cancelled"


class ModelResult(WireModel):
    finish: FinishReason
    text: Text | None = None
    tool_calls: tuple[ToolCall, ...] = Field(default=(), max_length=8)
    usage: Usage
    error: SafeError | None = None


class EmbeddingBatch(WireModel):
    status: Literal["ok", "unavailable", "error"]
    model_id: Label | None = None
    version: Identifier | None = None
    dimension: Annotated[int, Field(strict=True, ge=1, le=4096)] | None = None
    vectors: tuple[tuple[FiniteNumber, ...], ...] = Field(default=(), max_length=64)
    provenance: Literal["DEMO", "VERIFIED"] | None = None
    error: SafeError | None = None


class SkillPlan(WireModel):
    policy_version: Identifier
    intent_candidates: tuple[Identifier, ...] = Field(max_length=5)
    skill_ids: tuple[Identifier, ...] = Field(max_length=6)
    instructions: tuple[Text, ...] = Field(max_length=6)
    needs_retrieval: bool = Field(strict=True)
    source_ids: tuple[SourceIdentifier, ...] = Field(default=(), max_length=20)
    allowed_tools: tuple[ToolName, ...] = Field(default=(), max_length=12)
    guide_course_id: Identifier | None = None
    exact_action: Identifier | None = None
    clarification: Label | None = None
