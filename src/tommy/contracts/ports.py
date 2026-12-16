from collections.abc import AsyncIterator, Sequence
from typing import Protocol, runtime_checkable

from .actions import Action, ActionDecision
from .common import (
    ActorContext,
    Count,
    Cursor,
    Identifier,
    Mode,
    PageSize,
    Scope,
    VerifiedContext,
)
from .model import (
    EmbeddingBatch,
    EvidenceChunk,
    ModelRequest,
    ModelResult,
    RequestBudget,
    RetrievalQuery,
    RetrievalResult,
    SkillPlan,
)
from .storage import (
    CancelResult,
    ConversationDetail,
    ConversationPage,
    TraceEvent,
    TraceReport,
    TurnClaim,
)
from .tools import (
    Capability,
    CapabilityId,
    RoadGuardRead,
    RoutingQuery,
    RoutingResult,
    ToolCall,
    ToolName,
    ToolResult,
)
from .turns import (
    GuideEvidence,
    GuideProgress,
    GuideStep,
    StreamEvent,
    TurnRequest,
    TurnResponse,
    Usage,
)


class ContextPort(Protocol):
    async def verify(self, request: TurnRequest, actor: ActorContext) -> VerifiedContext: ...


class ModelPort(Protocol):
    async def complete(self, request: ModelRequest, budget: RequestBudget) -> ModelResult: ...


class EmbeddingPort(Protocol):
    async def embed(self, texts: Sequence[str]) -> EmbeddingBatch: ...


class RetrievalPort(Protocol):
    async def retrieve(self, query: RetrievalQuery) -> list[EvidenceChunk]: ...


@runtime_checkable
class ScopedRetrievalPort(Protocol):
    async def retrieve_result(self, query: RetrievalQuery) -> RetrievalResult: ...


class OperationStore(Protocol):
    async def in_flight(self, context: VerifiedContext, turn_id: str) -> bool: ...
    async def reserve_operation(
        self, context: VerifiedContext, turn_id: str, kind: str, operation_key: str, limit: int,
    ) -> bool: ...


class IntelligencePort(Protocol):
    def plan(self, verified: VerifiedContext, message: str, mode: Mode) -> SkillPlan: ...


class GuidePort(Protocol):
    def select_step(
        self, context: VerifiedContext, progress: GuideProgress
    ) -> GuideStep | None: ...
    def completed_step_ids(
        self, context: VerifiedContext, progress: GuideProgress
    ) -> tuple[Identifier, ...]: ...
    def apply_evidence(
        self, context: VerifiedContext, progress: GuideProgress, evidence: GuideEvidence
    ) -> GuideProgress: ...


class ToolPort(Protocol):
    async def execute(
        self, call: ToolCall, context: VerifiedContext, budget: RequestBudget
    ) -> ToolResult: ...


class CapabilityPort(Protocol):
    def get(
        self, capability_id: CapabilityId | ToolName, actor: ActorContext | None
    ) -> Capability: ...


class NavigationPort(Protocol):
    def validate(self, action: Action, context: VerifiedContext) -> ActionDecision: ...


class RoadGuardPort(Protocol):
    async def read(self, operation: RoadGuardRead, context: VerifiedContext) -> ToolResult: ...


class RoutingPort(Protocol):
    async def route(self, query: RoutingQuery, context: VerifiedContext) -> RoutingResult: ...


class SessionStore(Protocol):
    async def resolve(self, session_token: str) -> ActorContext | None: ...
    async def revoke(self, session_id: Identifier) -> None: ...


class ConversationStore(Protocol):
    async def list(
        self, actor: ActorContext, cursor: Cursor | None, limit: PageSize
    ) -> ConversationPage: ...
    async def get(
        self,
        actor: ActorContext,
        conversation_id: Identifier,
        cursor: Cursor | None,
        limit: PageSize,
    ) -> ConversationDetail | None: ...
    async def claim(self, context: VerifiedContext, request: TurnRequest) -> TurnClaim: ...
    async def finalize(
        self, context: VerifiedContext, request: TurnRequest, response: TurnResponse
    ) -> bool: ...
    async def cancel(self, actor: ActorContext, turn_id: Identifier) -> CancelResult | None: ...


class UsageStore(Protocol):
    async def record(
        self, actor: ActorContext, scope: Scope, turn_id: Identifier, usage: Usage
    ) -> None: ...
    async def record_trace(self, actor: ActorContext, scope: Scope, event: TraceEvent) -> None: ...
    async def read_trace(self, actor: ActorContext, trace_id: Identifier) -> TraceReport | None: ...


class GuideProgressStore(Protocol):
    async def get(
        self, actor: ActorContext, course_id: Identifier, version: Identifier
    ) -> GuideProgress | None: ...
    async def save(
        self, actor: ActorContext, progress: GuideProgress, expected_revision: Count
    ) -> bool: ...


class TurnOrchestrator(Protocol):
    async def run(self, request: TurnRequest, actor: ActorContext) -> TurnResponse: ...
    def stream(self, request: TurnRequest, actor: ActorContext) -> AsyncIterator[StreamEvent]: ...
