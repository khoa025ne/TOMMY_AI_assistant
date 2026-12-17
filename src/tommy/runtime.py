import asyncio
import os
import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine

from .config import WORKSPACE, ExecutionMode, Settings
from .contracts.actions import Action, ActionDecision, NavigateAction, NavigateData
from .contracts.common import (
    ActorContext,
    ContextInput,
    EntityRef,
    EntityType,
    Mode,
    Provenance,
    Role,
    Scope,
    ScreenId,
    VerifiedContext,
)
from .contracts.http import DemoSessionRequest, DemoSessionResponse
from .contracts.model import RequestBudget, RetrievalQuery, SkillPlan
from .contracts.tools import (
    Capability,
    CapabilityId,
    OperationStatus,
    RoadGuardRead,
    ToolCall,
    ToolName,
    ToolResult,
)
from .contracts.turns import GuideCondition, GuideEvidence, GuideProgress, TurnRequest
from .core.actor_quota import SQLiteActorQuota
from .core.budget.persistent import SQLiteBudgetLedger
from .core.context_engine import ContextSnapshot, ScopedContextCache
from .core.answer_gate import validate_tool_results_against_subgoals
from .core.egress_gate import ApprovedTaskType, restore_local_project_alias
from .core.live_history import SQLiteLiveHistoryStore
from .core.model.provider import ProviderAdapter
from .core.model.real_ai_executor import (
    AIExecutionOutcome,
    RealAIExecutor,
    extract_approved_aggregates_from_summary,
)
from .core.model.xah import CAP_VND as DEFAULT_CAP_VND
from .core.model.xah import ENDPOINT as XAH_ENDPOINT
from .core.model.xah import MODEL as XAH_MODEL
from .core.orchestrator.engine import CoreOrchestrator
from .core.orchestrator.grounding import safe_tool_result
from .core.storage.migration import database_path, migrate
from .core.storage.repositories import (
    SESSION_TTL,
    SQLiteConversationStore,
    SQLiteGuideProgressStore,
    SQLiteSessionStore,
    SQLiteUsageStore,
    create_sqlite_engine,
    prune_storage,
)
from .intelligence.guide import CourseGuide, GuideCourse, load_guide_courses
from .intelligence.dependency_planner import (
    execute_survey_media_dependency_plan,
)
from .intelligence.goal_engine import (
    CompatibilityVerdict,
    GoalPlan,
    extract_subgoals_deterministic,
    parse_llm_goal_json,
    select_compatible_tools_for_subgoal,
)
from .intelligence.level3_router import (
    build_live_trace,
    detect_realtime_external_query,
    is_background_automation_request,
    is_completion_verification_query,
    is_deictic_entity_query,
    is_executive_priority_query,
    is_general_knowledge_or_writing,
    is_screen_location_query,
    parse_screen_context,
    render_completion_check,
    render_deictic_entity_answer,
    render_executive_priorities,
    render_screen_context_answer,
    solve_deterministic_math,
)
from .intelligence.lowtech_assistant import (
    build_fe_nav_actions,
    detect_personnel_or_flight_question,
    is_casual_off_topic,
    is_feature_or_guide_question,
    render_casual_reply,
    render_lowtech_guide_answer,
    render_members_and_flight_answer,
)
from .intelligence.planner import PolicyPlanner
from .intelligence.registry import PolicyRegistry, normalize
from .intelligence.semantic_metrics import (
    CAPABILITY_GAP_MESSAGES,
    ConversationWorkingContext,
    SemanticIntentClassifier,
    fold_vi,
    plan_vietnamese_query,
    render_focused_summary_answer,
)
from .knowledge.index import SQLiteKnowledgeIndex
from .knowledge.local_cli import DEMO_CATALOG_SHA256, load_demo_catalog
from .knowledge.neural_embedding import (
    E5_MODEL_ID,
    E5_ONNX_FILENAME,
    E5_TOKENIZER_FILENAME,
    LocalNeuralEmbedding,
    NeuralChunkRecord,
    SQLiteNeuralVectorStore,
)
from .knowledge.retrieval import SQLiteRetriever
from .tools.authorization import parse_tool_call
from .tools.capabilities import DEMO_PROJECT, SourceCapabilities, is_demo_actor
from .tools.executor import ScopedToolExecutor
from .tools.live_be_client import LiveBEError, LiveRoadGuardGateway
from .tools.navigation import ActionGrant, ActionRegistry, ActionResolution
from .tools.reporting_adapter import (
    ALLOWED_BASE_PATH,
    ALLOWED_HOST,
    ALLOWED_METRICS,
    ReportingAdapterV1,
)
from .tools.roadguard import MockRoadGuardRead
from .tools.routing import DisabledRouting
from .tools.semantic_tool_catalog import (
    DynamicToolExecutor,
    FullToolCatalog,
    SemanticToolRetriever,
    render_dynamic_get_answer,
)

DEMO_ENTITIES = {
    EntityType.PROJECT: {DEMO_PROJECT},
    EntityType.DEFECT: {"demo-defect"},
    EntityType.SURVEY: {"demo-survey"},
    EntityType.FIELD_TASK: {"demo-task"},
    EntityType.REPAIR_PACKAGE: {"demo-package", "demo-package-review"},
}
GUIDE_READBACKS = {
    "demo.project.read": ToolName.LIST_PROJECTS,
    "demo.survey.checked": ToolName.GET_DRONE_MISSIONS,
    "demo.timeline.read": ToolName.GET_PROJECT_TIMELINE,
    "demo.review.read": ToolName.GET_REPAIR_STATUS,
}


class DemoAuthority:
    def __init__(self, store: SQLiteConversationStore) -> None:
        self.store = store

    @staticmethod
    def selection(actor: ActorContext, hints: ContextInput) -> EntityRef | None:
        if hints.entity_type is None or hints.entity_id is None:
            return None
        if hints.entity_id not in DEMO_ENTITIES.get(hints.entity_type, set()) or (
            hints.entity_type == EntityType.DEFECT and actor.role != Role.PM
        ):
            raise LookupError("fixture entity unavailable")
        return EntityRef(entity_type=hints.entity_type, entity_id=hints.entity_id)

    async def verify(self, request: TurnRequest, actor: ActorContext) -> VerifiedContext:
        if not is_demo_actor(actor):
            raise PermissionError("demo scope required")
        hints = request.context or ContextInput()
        stored = await self.store.verified_scope(actor, request.conversation_id)
        if stored is None:
            project_id = hints.project_id
            if project_id is not None and project_id not in actor.permitted_project_ids:
                raise PermissionError("demo project unavailable")
            scope = Scope(conversation_id=request.conversation_id, project_id=project_id, revision=0)
            entity = self.selection(actor, hints)
        else:
            scope, entity = stored
        if hints.filter is not None and hints.filter.status_code not in {None, "demo_open"}:
            raise PermissionError("filter unavailable")
        return VerifiedContext(
            actor=actor, scope=scope, entity=entity, screen_id=hints.screen_id, filter=hints.filter,
            verified_at=datetime.now(UTC),
        )

    async def existing(self, actor: ActorContext, conversation_id: str) -> VerifiedContext | None:
        stored = await self.store.verified_scope(actor, conversation_id)
        if stored is None:
            return None
        scope, entity = stored
        return VerifiedContext(actor=actor, scope=scope, entity=entity, verified_at=datetime.now(UTC))


class LocalCapabilities(SourceCapabilities):
    def __init__(self, settings: Settings) -> None:
        super().__init__(demo=settings.demo_enabled)
        self.settings = settings

    def get(self, capability_id: CapabilityId | ToolName, actor: ActorContext | None) -> Capability:
        if capability_id in {CapabilityId.TURN, CapabilityId.STREAM, CapabilityId.GUIDE, CapabilityId.RETRIEVAL, CapabilityId.LAB}:
            enabled = self.settings.demo_enabled and is_demo_actor(actor)
            if capability_id == CapabilityId.LAB:
                enabled = enabled and self.settings.developer_enabled and actor is not None and actor.developer
            return Capability(
                capability_id=capability_id, configured=enabled, verified=False, available=enabled,
                provenance=Provenance.DEMO if enabled else None, reason="demo_fixture" if enabled else "unconfigured",
            )
        return super().get(capability_id, actor)


class LocalNavigation:
    def __init__(self, capabilities: LocalCapabilities) -> None:
        self.capabilities = capabilities

    def validate(self, action: Action, context: VerifiedContext) -> ActionDecision:
        # Only actions generated inside Core and stored validated outputs reach this port.
        return self.resolve(action, context).decision

    def resolve(self, action: Action, context: VerifiedContext) -> ActionResolution:
        return ActionRegistry(self.capabilities, (ActionGrant(context, action),)).resolve(action, context)


class LocalPlanner:
    def __init__(self, capabilities: LocalCapabilities) -> None:
        self.policy = PolicyPlanner(PolicyRegistry.load(WORKSPACE), capabilities)

    def plan(self, verified: VerifiedContext, message: str, mode: Mode) -> SkillPlan:
        plan = self.policy.plan(verified, message, mode)
        if not is_demo_actor(verified.actor):
            return plan
        source = None
        if plan.guide_course_id:
            source = f"demo.guide.{verified.actor.role.value.lower()}"
        elif "proposed-policy" in plan.intent_candidates:
            source = "demo.policy.proposed"
        elif mode == Mode.ASSISTANT and not set(plan.intent_candidates) & {
            "deny_untrusted_instruction", "deny_mutation", "deny_sensitive_disclosure", "live_data_unavailable",
            "verify-project", "verify-entity", "negated-command", "role-mismatch",
        } and (
            "do phu la gi" in normalize(message)
            or (
                "knowledge-retrieval" in plan.skill_ids
                and not plan.allowed_tools
                and not plan.needs_retrieval
            )
        ):
            source = "demo.policy.coverage"
        if source is not None:
            return plan.model_copy(update={"source_ids": (source,), "needs_retrieval": True, "clarification": None})
        return plan


def offline_calls(context: VerifiedContext, plan: SkillPlan, message: str) -> tuple[ToolCall, ...]:
    calls = []
    entity = context.entity
    normalized = normalize(message)
    for name in plan.allowed_tools:
        args: dict[str, object] = {}
        if name == ToolName.GET_DEFECT_DETAILS:
            if entity is None or entity.entity_type != EntityType.DEFECT:
                continue
            args["defect_id"] = entity.entity_id
        elif name == ToolName.GET_FIELD_RESULTS:
            if entity is None or entity.entity_type != EntityType.FIELD_TASK:
                continue
            args["task_id"] = entity.entity_id
        elif name == ToolName.GET_REPAIR_STATUS and entity and entity.entity_type == EntityType.REPAIR_PACKAGE:
            args["package_id"] = entity.entity_id
        elif name == ToolName.GET_PENDING_TASKS and context.filter is not None:
            args["filter"] = context.filter.model_dump()
        elif name == ToolName.PREPARE_HANDOFF:
            if entity is None:
                continue
            args["entity"] = entity.model_dump()
        elif name == ToolName.PREPARE_TASK_DRAFT:
            cleaned = " ".join(message.strip().split())
            args["title"] = cleaned[:120] if cleaned else "Công việc mẫu"
            args["entity"] = entity.model_dump() if entity else None
        elif name == ToolName.GENERATE_REPORT:
            args["report_kind"] = (
                "coverage" if "do phu" in normalized else "acceptance" if "nghiem thu" in normalized
                and context.actor.role == Role.SUP else "progress"
            )
        elif name in {ToolName.CHECK_ACTION_ELIGIBILITY, ToolName.GET_DIRECTIONS}:
            continue
        calls.append(parse_tool_call({
            "name": name, "call_id": uuid4().hex, "context_revision": context.scope.revision,
            "arguments": args,
        }))
    return tuple(calls)


class LocalTools:
    def __init__(self, capabilities: LocalCapabilities) -> None:
        self.capabilities = capabilities
        self.roadguard = MockRoadGuardRead(demo=capabilities.settings.demo_enabled)
        self.routing = DisabledRouting()

    async def execute(self, call: ToolCall, context: VerifiedContext, budget: RequestBudget) -> ToolResult:
        return await ScopedToolExecutor(context, self.capabilities, self.roadguard, self.routing).execute(
            call, context, budget,
        )


_SHARED_NEURAL_EMBEDDING: dict[Path, LocalNeuralEmbedding] = {}


def _get_shared_neural_embedding(vector_lab: Path) -> LocalNeuralEmbedding:
    resolved = vector_lab.resolve()
    cached = _SHARED_NEURAL_EMBEDDING.get(resolved)
    if cached is not None:
        return cached
    deps_dir = resolved / "deps"
    emb = LocalNeuralEmbedding(resolved, deps_dir=deps_dir if deps_dir.is_dir() else None)
    _SHARED_NEURAL_EMBEDDING[resolved] = emb
    return emb


class LocalRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        if (settings.storage_dir / ".tommy-restore-journal").exists() or any(settings.storage_dir.glob(".restore_staging_*")):
            raise RuntimeError("Unresolved restore transaction; recover storage before startup")
        self.engine: Engine = create_sqlite_engine(database_path(settings.storage_dir, "tommy.db"))
        self.sessions = SQLiteSessionStore(self.engine)
        self.conversations = SQLiteConversationStore(self.engine)
        self.usage = SQLiteUsageStore(self.engine)
        self.authority = DemoAuthority(self.conversations)
        self.capabilities = LocalCapabilities(settings)
        self.navigation = LocalNavigation(self.capabilities)
        self.knowledge = SQLiteKnowledgeIndex(database_path(settings.storage_dir, "knowledge.db"))
        self.demo_knowledge = SQLiteKnowledgeIndex(database_path(settings.storage_dir, "knowledge-demo.db"))
        raw_vector_lab = os.environ.get("TOMMY_VECTOR_LAB_DIR", "").strip()
        vector_lab = Path(raw_vector_lab) if raw_vector_lab else None
        self.neural_embedding: LocalNeuralEmbedding | None = None
        self.neural_store: SQLiteNeuralVectorStore | None = None
        self.semantic_classifier: SemanticIntentClassifier | None = None
        if vector_lab is not None and (vector_lab / E5_ONNX_FILENAME).is_file() and (vector_lab / E5_TOKENIZER_FILENAME).is_file():
            self.neural_embedding = _get_shared_neural_embedding(vector_lab)
            self.neural_store = SQLiteNeuralVectorStore(database_path(settings.storage_dir, "neural-vectors.db"))
            self.semantic_classifier = SemanticIntentClassifier(self.neural_embedding)
        self.tool_catalog = FullToolCatalog.load()
        self.tool_retriever = SemanticToolRetriever(self.tool_catalog, self.neural_embedding)
        self.context_cache: ScopedContextCache[dict[str, object]] = ScopedContextCache(max_entries=256, ttl_s=60.0)
        self.reporting = ReportingAdapterV1(
            profile=settings.profile,
            live_enabled=settings.be_live_approved,
            base_url=settings.be_base_url,
            transport=None,
        )
        self.live_gateway = LiveRoadGuardGateway(base_url=settings.be_base_url)
        self.dynamic_tools = DynamicToolExecutor(self.tool_catalog, self.live_gateway)
        self.actor_quota = SQLiteActorQuota(database_path(settings.storage_dir, "actor-quota.db"))
        self.live_history = SQLiteLiveHistoryStore(database_path(settings.storage_dir, "live-history.db"))
        self._idempotent_turns: dict[tuple[str, str], dict[str, Any]] = {}
        self.ai_executor = RealAIExecutor(
            live_approved=settings.model_live_approved,
            egress_approved=settings.live_egress_approved,
            price_per_call_vnd=settings.xah_max_call_vnd,
            budget_db_path=database_path(settings.storage_dir, "xah-live-budget.db"),
        )
        if settings.xah_api_key_file is not None:
            self.ai_executor.api_key_file = settings.xah_api_key_file  # type: ignore[attr-defined]
        self.security_events: dict[str, int] = {
            "be_live_blocked": 0,
            "be_mock_checks": 0,
            "cache_invalidations": 0,
            "egress_blocked": 0,
            "quota_blocked": 0,
        }
        self.tools = LocalTools(self.capabilities)
        courses = load_guide_courses(WORKSPACE / "intelligence/workflows")
        if settings.demo_enabled:
            courses += load_guide_courses(WORKSPACE / "intelligence/demo")
        self.guide = CourseGuide(courses, self._verify_guide, self._guide_action)
        self.core = CoreOrchestrator(
            context=self.authority, intelligence=LocalPlanner(self.capabilities),
            retrieval=SQLiteRetriever(self.demo_knowledge, expected_catalog_digest=DEMO_CATALOG_SHA256),
            model=ProviderAdapter(), tools=self.tools, navigation=self.navigation,
            capabilities=self.capabilities, conversations=self.conversations, usage=self.usage,
            limits=settings.budget_limits,
            ledger=SQLiteBudgetLedger(database_path(settings.storage_dir, "model-budget.db")),
            guide=self.guide, guide_progress=self.guide_store,
            guide_versions={course.course_id: course.version for course in courses},
            operations=self.conversations, deterministic_calls=offline_calls,
        )

    async def initialize(self) -> None:
        self.settings.storage_dir.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(migrate, self.engine)
        await prune_storage(self.engine)
        if self.settings.demo_enabled:
            catalog = load_demo_catalog(WORKSPACE)
            await self.demo_knowledge.rebuild(catalog)
            if self.neural_embedding is not None and self.neural_store is not None:
                if self.neural_store.active_generation() is None:
                    records: list[NeuralChunkRecord] = []
                    texts: list[str] = []
                    for asset in catalog.assets:
                        spec = asset.spec
                        text = asset.content.decode("utf-8", errors="ignore").strip()
                        if not text:
                            continue
                        records.append(
                            NeuralChunkRecord(
                                chunk_id=f"{spec.source_id}:0",
                                content_hash=sha256(text.encode("utf-8")).hexdigest(),
                                source_id=spec.source_id,
                                version=spec.version,
                                roles=spec.roles,
                                project_id=spec.project_ids[0] if spec.project_ids else None,
                                applicability=spec.applicability,
                                text=text[:1500],
                            )
                        )
                        texts.append(text[:1500])
                    if records:
                        batch = await self.neural_embedding.embed_passages(texts)
                        if batch.status == "ok":
                            await asyncio.to_thread(self.neural_store.publish_generation, records, batch)

    def guide_store(self, scope: Scope) -> SQLiteGuideProgressStore:
        return SQLiteGuideProgressStore(self.engine, scope)

    def _verify_guide(
        self, context: VerifiedContext, course: GuideCourse, condition: GuideCondition,
        evidence: GuideEvidence | None,
    ) -> bool:
        if not is_demo_actor(context.actor) or context.scope.project_id != DEMO_PROJECT:
            return False
        if evidence is None:
            return condition.predicate_id == "demo.survey.applicable"
        return evidence.readback is not None and self.guide_store(context.scope).has_receipt(
            context, course.course_id, course.version, condition.predicate_id, evidence,
        )

    def _guide_action(self, context: VerifiedContext, screen: ScreenId) -> NavigateAction:
        return NavigateAction(
            type="NAVIGATE", action_id=uuid4().hex, label="Mở màn hướng dẫn",
            scope=context.scope, provenance=Provenance.DEMO, expires_at=datetime.now(UTC) + timedelta(minutes=1),
            evidence_ids=(f"demo.guide.{context.actor.role.value.lower()}",), data=NavigateData(screen_id=screen),
        )

    async def demo_session(self, payload: DemoSessionRequest) -> DemoSessionResponse | None:
        actor = ActorContext(
            actor_id=f"demo-{payload.preset}", display_name=f"{payload.preset.upper()} Demo",
            role=Role(payload.preset.upper()), permitted_project_ids=(DEMO_PROJECT,),
            session_id=uuid4().hex, demo=True, developer=self.settings.developer_enabled,
        )
        token = await self.sessions.issue(actor, max_active=64)
        return DemoSessionResponse(
            actor=actor, session_token=token, expires_at=datetime.now(UTC) + SESSION_TTL,
        ) if token else None

    async def check_guide(
        self, context: VerifiedContext, course_id: str, version: str, step_id: str,
    ) -> GuideProgress | None:
        course = self.guide.course_for(context, course_id)
        if course is None or course.version != version or not is_demo_actor(context.actor):
            return None
        store = self.guide_store(context.scope)
        progress = await store.get(context.actor, course_id, version) or GuideProgress(
            actor_id=context.actor.actor_id, course_id=course_id, version=version,
            revision=0, provenance=Provenance.DEMO,
        )
        if step_id in self.guide.completed_step_ids(context, progress):
            return progress
        lesson = next((lesson for lesson in course.lessons if lesson.step.step_id == step_id), None)
        if lesson is None or not set(lesson.requires) <= set(self.guide.completed_step_ids(context, progress)):
            return None
        condition = lesson.step.completion_criterion
        name = GUIDE_READBACKS.get(condition.predicate_id)
        if name is None:
            return None
        call = parse_tool_call({
            "name": name, "call_id": uuid4().hex, "context_revision": context.scope.revision,
            "arguments": {"package_id": "demo-package-review"} if name == ToolName.GET_REPAIR_STATUS else {},
        })
        # SUP readback targets a server-known fixture only after selection of that exact entity.
        if name == ToolName.GET_REPAIR_STATUS and context.entity != EntityRef(
            entity_type=EntityType.REPAIR_PACKAGE, entity_id="demo-package-review",
        ):
            return None
        assert isinstance(call, RoadGuardRead)
        read = await self.tools.roadguard.read(call, context)
        if (read.status != OperationStatus.SUCCESS or read.scope != context.scope
            or read.page is None or not read.page.records
            or not safe_tool_result(read, call, provenance=Provenance.DEMO, now=datetime.now(UTC))):
            return None
        if name == ToolName.LIST_PROJECTS and not any(
            row.entity == EntityRef(entity_type=EntityType.PROJECT, entity_id=DEMO_PROJECT)
            for row in read.page.records
        ):
            return None
        evidence = GuideEvidence(
            evidence_id=uuid4().hex, step_id=step_id, kind=condition.kind, scope=context.scope,
            observed_at=read.as_of, source_ids=lesson.step.source_ids, readback=read.sources[0], entity=context.entity,
        )
        if not await store.attest(context, course_id, version, condition.predicate_id, evidence):
            return None
        updated = self.guide.apply_evidence(context, progress, evidence)
        if updated == progress:
            return None
        if await store.save(context.actor, updated, progress.revision):
            return updated
        return await store.get(context.actor, course_id, version)

    async def beta_status(self, actor: ActorContext) -> dict[str, object]:
        """Redacted live/offline connection status for Tommy V1 Standalone Beta UI."""
        state = await asyncio.to_thread(self.demo_knowledge.status, DEMO_CATALOG_SHA256)
        ctx = VerifiedContext(
            actor=actor,
            scope=Scope(
                conversation_id="beta-status",
                project_id=actor.permitted_project_ids[0] if actor.permitted_project_ids else None,
                revision=0,
            ),
            verified_at=datetime.now(UTC),
        )
        snapshot = ContextSnapshot.from_verified(ctx)
        return {
            "app": "Tommy V1 Standalone Beta",
            "profile": self.settings.profile.value,
            "profiles": {
                "OFFLINE_DEMO": {
                    "active": self.settings.profile.value == "OFFLINE_DEMO",
                    "status": "ACTIVE" if self.settings.demo_enabled else "DISABLED",
                },
                "BE_QA": {
                    "active": self.settings.profile.value == "BE_QA",
                    "status": "BLOCKED",
                    "reason": "Chưa có tài khoản QA PM/SUP, chưa xác nhận project P/Q, chưa phê duyệt gateway",
                },
                "MODEL_QA": {
                    "active": self.settings.profile.value == "MODEL_QA",
                    "status": "BLOCKED",
                    "reason": "terms_unverified — chưa phê duyệt ngân sách & điều khoản XAH",
                },
            },
            "backend": {
                "status": "MOCK_ONLY_FAIL_CLOSED",
                "base_url": f"https://{ALLOWED_HOST}{ALLOWED_BASE_PATH}",
                "be_sha_reference": "9cfadaa06eb9d9be4b5575a1d91d89b9259f0ea9",
                "live_enabled": self.settings.be_live_approved,
                "allowed_endpoints": [
                    "GET /projects/{projectId}/reports/summary",
                    "GET /projects/{projectId}/reports/items?metric={metric}&pageSize=20",
                    "GET /projects/{projectId}/reports/timeline?aggregateType=Project&aggregateId={projectId}&pageSize=20",
                ],
                "allowed_metrics": sorted(ALLOWED_METRICS),
                "blockers": [
                    "Chưa cấp tài khoản PM/SUP QA riêng",
                    "Chưa xác nhận mã dự án QA P và Q",
                    "Chưa phê duyệt Web-mediated Gateway",
                ],
            },
            "model": {
                "status": (
                    "LIVE_APPROVED_READY"
                    if self.settings.model_live_approved
                    and self.settings.live_egress_approved
                    and self.settings.xah_max_call_vnd is not None
                    and self.ai_executor.has_api_key()
                    else "BLOCKED_TERMS_OR_PRICE_UNVERIFIED"
                ),
                "provider_url": XAH_ENDPOINT,
                "model_id": XAH_MODEL,
                "live_enabled": self.settings.model_live_approved,
                "egress_approved": self.settings.live_egress_approved,
                "unit_price_vnd": str(self.settings.xah_max_call_vnd) if self.settings.xah_max_call_vnd else None,
                "spent_vnd": str(self.ai_executor.spent_vnd()),
                "cap_vnd": str(DEFAULT_CAP_VND),
                "credential_status": list(self.ai_executor.credential_status()),
                "paid_calls": 0,
                "estimated_vnd": None,
                "actual_vnd": float(self.ai_executor.spent_vnd()) if self.ai_executor.spent_vnd() > 0 else None,
                "blockers": [
                    b
                    for b in (
                        None if self.ai_executor.has_api_key() else f"Credential: {self.ai_executor.credential_status()[2]}",
                        None if (self.settings.model_live_approved and self.settings.live_egress_approved) else "Chưa bật TOMMY_MODEL_LIVE_APPROVED=1 và TOMMY_LIVE_EGRESS_APPROVED=1",
                        None if self.settings.xah_max_call_vnd is not None else "Chưa cấu hình đơn giá đã xác minh TOMMY_XAH_MAX_CALL_VND (VNĐ/request)",
                    )
                    if b is not None
                ],
            },
            "knowledge": {
                "status": state.status,
                "backend": "sqlite_fts5+neural_onnx_int8" if self.neural_store is not None else "sqlite_fts5",
                "generation": state.generation,
                "approved_sources": state.approved_sources,
                "indexed_chunks": state.indexed_chunks,
                "vector_status": (
                    f"NEURAL_ONNX_INT8_WIRED (gen={self.neural_store.active_generation()})"
                    if self.neural_store is not None and self.neural_store.active_generation() is not None
                    else "FTS5_ONLY_NEURAL_NOT_INDEXED"
                ),
                "vector_note": f"Model: {E5_MODEL_ID} (ONNX INT8 384-dim, local CPU, 0 egress)",
            },
            "security": {
                "read_only": True,
                "mutation_tools": 0,
                "rate_limit_per_session": self.settings.rate_limit_per_session,
                "rate_limit_global": self.settings.rate_limit_global,
                "max_concurrent_turns": self.settings.max_concurrent_turns,
                "cache_entries": len(self.context_cache),
                "events": dict(self.security_events),
            },
            "context_snapshot": snapshot.model_dump(mode="json"),
        }

    async def run_be_connection_test(
        self, actor: ActorContext, project_id: str | None = None
    ) -> dict[str, object]:
        """Exercise wired ReportingAdapterV1 fail-closed gate + 3-endpoint MockTransport contract test."""
        import httpx

        target_project = project_id or (
            actor.permitted_project_ids[0] if actor.permitted_project_ids else DEMO_PROJECT
        )
        ctx = VerifiedContext(
            actor=actor,
            scope=Scope(conversation_id="be-conn-test", project_id=target_project, revision=0),
            verified_at=datetime.now(UTC),
        )
        live_check = await self.reporting.get_summary(ctx, target_project)
        self.security_events["be_live_blocked"] += 1

        def _mock_handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/reports/summary"):
                return httpx.Response(
                    200,
                    json={
                        "availability": "COMPLETE",
                        "reasonCodes": [],
                        "readAt": "2026-12-16T10:00:00Z",
                        "sourceRefs": [
                            {"sourceId": "be-summary", "locator": path, "definitionVersion": "9cfadaa06"}
                        ],
                        "metrics": [
                            {"metric": "defects_open", "value": 12, "unit": "defects", "availability": "COMPLETE"},
                            {
                                "metric": "coverage_ratio",
                                "value": None,
                                "unit": "ratio",
                                "availability": "UNAVAILABLE",
                                "reasonCodes": ["COVERAGE_PENDING"],
                            },
                        ],
                    },
                )
            if path.endswith("/reports/items"):
                return httpx.Response(
                    200,
                    json={
                        "availability": "PARTIAL",
                        "reasonCodes": ["PAGE_TRUNCATED"],
                        "readAt": "2026-12-16T10:00:00Z",
                        "items": [
                            {"itemId": "demo-item-1", "entityType": "defect", "status": "OPEN", "value": 1, "unit": "count"}
                        ],
                        "totalCount": None,
                        "hasMore": True,
                        "nextCursor": "cur_page_2",
                        "sourceRefs": [
                            {"sourceId": "be-items", "locator": path, "definitionVersion": "9cfadaa06"}
                        ],
                    },
                )
            if path.endswith("/reports/timeline"):
                return httpx.Response(
                    200,
                    json={
                        "availability": "PARTIAL",
                        "reasonCodes": [
                            "CASE_CANDIDATE_HISTORY_NOT_INCLUDED",
                            "REAL_AI_NONTERMINAL_HISTORY_NOT_RECORDED",
                        ],
                        "readAt": "2026-12-16T10:00:00Z",
                        "events": [
                            {
                                "eventId": "ev-1",
                                "eventType": "REPAIR_SUBMITTED",
                                "occurredAt": "2026-12-16T09:00:00Z",
                                "summary": "Gói sửa chữa mẫu đã nộp",
                            }
                        ],
                        "totalCount": None,
                        "hasMore": True,
                        "nextCursor": "tl_cur_2",
                        "sourceRefs": [
                            {"sourceId": "be-timeline", "locator": path, "definitionVersion": "9cfadaa06"}
                        ],
                    },
                )
            return httpx.Response(404)

        mock_adapter = ReportingAdapterV1(
            profile=self.settings.profile,
            live_enabled=False,
            base_url=self.settings.be_base_url,
            transport=httpx.MockTransport(_mock_handler),
        )
        r_sum = await mock_adapter.get_summary(ctx, target_project)
        r_itm = await mock_adapter.get_items(ctx, target_project, "defects_open")
        r_tl = await mock_adapter.get_timeline(ctx, target_project)
        self.security_events["be_mock_checks"] += 1
        return {
            "mode": "MOCK_TRANSPORT_OFFLINE",
            "real_be_calls": 0,
            "project_id": target_project,
            "role": actor.role.value,
            "live_fail_closed_verified": live_check.error is not None and live_check.error.code.value == "unconfigured",
            "live_error_code": live_check.error.code.value if live_check.error else None,
            "endpoints": {
                "summary": {
                    "status": r_sum.status.value,
                    "availability": r_sum.summary.availability.value if r_sum.summary else None,
                    "unknown_not_zero": any(m.value is None for m in (r_sum.summary.metrics if r_sum.summary else ())),
                },
                "items": {
                    "status": r_itm.status.value,
                    "observed_count": r_itm.items_page.observed_count if r_itm.items_page else None,
                    "total_count": r_itm.items_page.total_count if r_itm.items_page else None,
                    "next_cursor": r_itm.items_page.next_cursor if r_itm.items_page else None,
                },
                "timeline": {
                    "status": r_tl.status.value,
                    "availability": r_tl.timeline_page.availability.value if r_tl.timeline_page else None,
                    "reason_codes": list(r_tl.timeline_page.reason_codes) if r_tl.timeline_page else [],
                    "next_cursor": r_tl.timeline_page.next_cursor if r_tl.timeline_page else None,
                },
            },
        }

    async def run_ai_smoke_test(self) -> dict[str, Any]:
        """Run 1 bounded synthetic DeepSeek smoke test and return full honest inspector telemetry."""
        usable, cred_source, cred_detail = self.ai_executor.credential_status()
        outcome = await self.ai_executor.synthetic_smoke_test()
        return {
            "real_ai_verified": outcome.response_origin == "AI" and outcome.model_completed_calls == 1,
            "answer_text": outcome.ai_text,
            "inspector": outcome.to_inspector_dict(),
            "api_key_present": usable,
            "credential_source": cred_source,
            "credential_detail": cred_detail,
        }

    async def unified_live_ask(
        self,
        opaque_token: str,
        *,
        message: str,
        conversation_id: str | None = None,
        client_turn_id: str | None = None,
        mode: str = "ASSISTANT",
        execution_mode: str = ExecutionMode.AI_FIRST.value,
        model_enabled: bool = False,
        screen_context: object = None,
    ) -> dict[str, Any]:
        """Unified LIVE chat pipeline: verified session -> actor quota -> Level 3 router -> tools/RAG -> RealAIExecutor."""
        t0 = perf_counter()
        stages: dict[str, float | None] = {}
        state_trace: list[str] = ["RECEIVE"]
        be_calls = 0
        cache_hits = 0
        rag_calls = 0
        embedding_calls = 0
        executed_tools: list[str] = []
        denied_tools: list[dict[str, str]] = []
        source_types: list[str] = []
        tool_decision_reason = "no_tool_required"
        trace_id = uuid4().hex

        try:
            exec_mode = ExecutionMode(execution_mode)
        except ValueError:
            exec_mode = ExecutionMode.AI_FIRST
        effective_exec_mode = exec_mode
        if not model_enabled and exec_mode == ExecutionMode.AI_FIRST and execution_mode == ExecutionMode.LOCAL_ONLY.value:
            effective_exec_mode = ExecutionMode.LOCAL_ONLY

        rec = self.live_gateway.get_session(opaque_token)
        state_trace.append("VERIFY_CONTEXT")
        turn_key = (client_turn_id or "").strip() or uuid4().hex
        conv_id = (conversation_id or "").strip() or f"live-{rec.opaque_token[:12]}"
        parsed_screen = parse_screen_context(screen_context)

        quota = self.actor_quota.reserve_turn(rec.actor_id, turn_key)
        stages["auth_and_quota_ms"] = round((perf_counter() - t0) * 1000, 2)
        if not quota.allowed:
            self.security_events["quota_blocked"] += 1
            raise LiveBEError(
                429,
                "rate_limited" if quota.reason != "daily_quota_exhausted" else "budget_exhausted",
                (
                    f"Tài khoản đã đạt giới hạn {quota.daily_limit} lượt/ngày (theo giờ Việt Nam)."
                    if quota.reason == "daily_quota_exhausted"
                    else "Đang có lượt xử lý hoặc vượt giới hạn 10 lượt/phút, vui lòng thử lại sau."
                ),
            )
        if quota.reason == "idempotent_replay":
            cached_resp = self._idempotent_turns.get((rec.actor_id, turn_key))
            if cached_resp is not None:
                return dict(cached_resp)

        try:
            t_plan = perf_counter()
            wc = rec.working_context
            if wc is not None and not wc.matches(
                rec.actor_id, rec.opaque_token[:24], rec.selected_project_id, rec.revision
            ):
                wc = None
            state_trace.append("UNDERSTAND")
            plan = plan_vietnamese_query(
                message,
                has_selected_project=rec.selected_project_id is not None,
                working_context=wc,
            )
            # Semantic Understanding Fallback (ONNX multilingual-e5-small): only for generic clarification, never overwrite explicit clarification or general prompts
            if (
                plan.intent == "clarification"
                and self.semantic_classifier is not None
                and not is_general_knowledge_or_writing(message)
                and (
                    plan.clarification_reason is None
                    or plan.clarification_reason.startswith("Sếp muốn xem số lượng lỗi")
                )
            ):
                embedding_calls += 1
                sem_plan = await self.semantic_classifier.classify(
                    message,
                    has_selected_project=rec.selected_project_id is not None,
                )
                if sem_plan is not None:
                    plan = sem_plan
            state_trace.append("VALIDATE_PLAN")
            stages["planner_ms"] = round((perf_counter() - t_plan) * 1000, 2)

            answer_text = ""
            status = "ok"
            relevant_facts: list[dict[str, Any]] = []
            citations: list[dict[str, str]] = []
            data_limitations: list[str] = []
            suggested_next_steps: list[str] = []
            navigation_action: dict[str, Any] | None = None
            navigation_actions: list[dict[str, Any]] = []
            discovered_tools: list[dict[str, Any]] = []
            ai_outcome = AIExecutionOutcome(
                execution_mode=exec_mode,
                response_origin="LOCAL",
                model_provider=self.ai_executor.provider_base_url,
                model_id=self.ai_executor.model_id,
                model_attempted_calls=0,
                model_completed_calls=0,
                provider_http_status=None,
                input_tokens=None,
                output_tokens=None,
                model_latency_ms=None,
                actual_cost_vnd=0.0,
                cost_status="ZERO_LOCAL",
                model_decision_reason=f"local_fast_path:{plan.intent}",
            )

            t_exec = perf_counter()
            is_personnel_q, personnel_role_filter = detect_personnel_or_flight_question(message)
            math_answer = solve_deterministic_math(message)
            realtime_guard = detect_realtime_external_query(message)
            selected_proj_name = (
                rec.permitted_projects.get(rec.selected_project_id)
                if rec.selected_project_id
                else None
            )
            # Real LLM-Driven Structured NLU & Planning ONLY when needed (skip deterministic fast paths to eliminate 4.7s wasted latency!)
            nlu_ai_outcome: AIExecutionOutcome | None = None
            goal_plan: GoalPlan | None = None
            t_nlu = perf_counter()
            is_fast_local_path = (
                plan.intent in {"deny_security", "deny_mutation", "greeting", "navigation", "project_list", "timeline_query"}
                or math_answer is not None
                or realtime_guard is not None
                or is_background_automation_request(message)
                or is_screen_location_query(message)
                or is_deictic_entity_query(message)
            )
            if (
                self.ai_executor.nlu_egress_approved
                and effective_exec_mode != ExecutionMode.LOCAL_ONLY
                and not is_fast_local_path
            ):
                state_trace.append("LLM_STRUCTURED_NLU")
                alias_map = {
                    pname: f"PROJECT_{idx + 1}"
                    for idx, pname in enumerate(rec.permitted_projects.values())
                    if pname
                }
                reverse_aliases = {v: k for k, v in alias_map.items()}
                nlu_ai_outcome = await self.ai_executor.execute_structured_nlu(
                    execution_mode=effective_exec_mode,
                    user_message=message,
                    project_aliases=alias_map,
                    forbidden_real_project_names=tuple(rec.permitted_projects.values()),
                )
                if nlu_ai_outcome.response_origin == "AI" and nlu_ai_outcome.ai_text:
                    raw_nlu = nlu_ai_outcome.ai_text
                    for alias, real_name in reverse_aliases.items():
                        raw_nlu = raw_nlu.replace(alias, real_name)
                    parsed_llm_plan = parse_llm_goal_json(
                        raw_nlu,
                        permitted_projects=rec.permitted_projects,
                        active_project_id=rec.selected_project_id,
                    )
                    if parsed_llm_plan is not None:
                        goal_plan = parsed_llm_plan
                        ai_outcome = nlu_ai_outcome
            if goal_plan is None:
                goal_plan = extract_subgoals_deterministic(
                    message,
                    permitted_projects=rec.permitted_projects,
                    active_project_id=rec.selected_project_id,
                )
            else:
                # Merge deterministic actual-submitter subgoal if LLM returned upload_authority only
                det_plan = extract_subgoals_deterministic(
                    message,
                    permitted_projects=rec.permitted_projects,
                    active_project_id=rec.selected_project_id,
                )
                if any(sg.goal_id == "sg-actual-submitter" for sg in det_plan.subgoals) and not any(
                    sg.target_entity in {"dataset", "media_file"} for sg in goal_plan.subgoals
                ):
                    extra = [sg for sg in det_plan.subgoals if sg.goal_id == "sg-actual-submitter"]
                    goal_plan = GoalPlan(
                        subgoals=(*goal_plan.subgoals, *extra),
                        mentioned_project_name=goal_plan.mentioned_project_name or det_plan.mentioned_project_name,
                        resolved_project_id=goal_plan.resolved_project_id or det_plan.resolved_project_id,
                        resolved_project_name=goal_plan.resolved_project_name or det_plan.resolved_project_name,
                        project_resolution_status=goal_plan.project_resolution_status,
                        nlu_engine=goal_plan.nlu_engine,
                        nlu_model_reason=goal_plan.nlu_model_reason,
                    )
            stages["nlu_ms"] = round((perf_counter() - t_nlu) * 1000, 2)
            resolved_intent = plan.intent

            if plan.intent == "deny_security":
                status = "refusal"
                source_types.append("policy_guard")
                answer_text = (
                    "Tommy không thể thực hiện yêu cầu vượt quyền, đọc token/mật khẩu hoặc bỏ qua quy tắc bảo mật."
                )
            elif plan.intent == "deny_mutation":
                status = "refusal"
                source_types.append("policy_guard")
                answer_text = (
                    "Tommy hoạt động ở chế độ chỉ đọc nên không thể tự phê duyệt, giao việc, sửa hoặc xóa dữ liệu nghiệp vụ. "
                    "Bạn có thể mở đúng màn hình bên dưới để thao tác trực tiếp."
                )
                navigation_actions = build_fe_nav_actions(
                    rec.role, ("proposals", "project_detail"), project_id=rec.selected_project_id
                )
            elif is_background_automation_request(message):
                status = "ok"
                source_types.append("policy_guard")
                answer_text = (
                    "Tommy hiện hoạt động ở **Level 3 trong phiên làm việc** nên không thể tự chạy nền, theo dõi sau khi bạn tắt web hoặc tự gửi thông báo/email ngoài phiên.\n\n"
                    "**Checklist kiểm tra nhanh ngay trong phiên:**\n"
                    "1. Hỏi *\"Hôm nay tôi cần tập trung việc gì?\"* để xem các hạng mục quá hạn và chờ xử lý.\n"
                    "2. Mở trang **Báo cáo & Rủi ro** hoặc **Nhật ký hoạt động** để rà soát cập nhật mới nhất trước khi kết thúc ca làm việc."
                )
                navigation_actions = build_fe_nav_actions(
                    rec.role, ("reports", "audit"), project_id=rec.selected_project_id
                )
            elif realtime_guard is not None:
                status = "ok"
                source_types.append("realtime_guard")
                answer_text = realtime_guard
            elif math_answer is not None:
                status = "ok"
                source_types.append("deterministic_math")
                answer_text = math_answer
            elif goal_plan.subgoals and all(
                (sg.goal_type in {"general_knowledge", "writing"} or not sg.requires_be_data)
                for sg in goal_plan.subgoals
            ):
                # LLM NLU identified a pure general knowledge / writing request -> answer via generative model, 0 BE calls
                resolved_intent = (
                    "writing"
                    if any(sg.goal_type == "writing" for sg in goal_plan.subgoals)
                    else "general_knowledge"
                )
                state_trace.append("GENERAL_AI")
                source_types.append("general_model")
                tool_decision_reason = f"llm_nlu_general_no_tool:{goal_plan.nlu_engine}"
                t_gen = perf_counter()
                ai_outcome = await self.ai_executor.execute_for_general_query(
                    execution_mode=effective_exec_mode,
                    user_message=message,
                    forbidden_real_project_names=tuple(rec.permitted_projects.values()),
                )
                stages["generation_ms"] = round((perf_counter() - t_gen) * 1000, 2)
                state_trace.append("VERIFY_OUTPUT")
                if ai_outcome.response_origin == "AI" and ai_outcome.ai_text:
                    status = "ok"
                    answer_text = ai_outcome.ai_text
                elif "egress_gate_blocked" in ai_outcome.model_decision_reason:
                    self.security_events["egress_blocked"] += 1
                    status = "refusal"
                    data_limitations.append(ai_outcome.model_decision_reason)
                    answer_text = (
                        "Nội dung câu hỏi chứa thông tin nhạy cảm hoặc tên dự án nội bộ nên Tommy không gửi qua luồng hội thoại chung ra mô hình ngoài."
                    )
                else:
                    status = "partial"
                    data_limitations.append(f"model_unavailable:{ai_outcome.model_decision_reason}")
                    answer_text = (
                        "Hiện tại phiên Tommy chưa bật đường gọi mô hình ngôn ngữ tổng quát nên chưa thể sinh câu trả lời mở cho câu hỏi này."
                    )
            elif goal_plan.subgoals and any(
                sg.target_entity in {"upload_authority", "media_file", "dataset", "survey_task"}
                for sg in goal_plan.subgoals
            ):
                # Goal -> Multi-Step Dependency Graph Planner -> Semantic Compatibility & Answer Quality Gate
                if len(goal_plan.subgoals) > 1:
                    resolved_intent = "multi_intent"
                elif any(sg.target_entity == "media_file" for sg in goal_plan.subgoals):
                    resolved_intent = "media_query"
                elif any(sg.target_entity == "upload_authority" for sg in goal_plan.subgoals):
                    resolved_intent = "upload_authority"
                else:
                    resolved_intent = "project_query"
                state_trace.append("GOAL_COMPATIBILITY_GATE")
                source_types.append("goal_engine")
                tool_decision_reason = f"goal_engine:{goal_plan.nlu_engine}:subgoals={len(goal_plan.subgoals)}"
                has_target_proj = goal_plan.resolved_project_id is not None

                # If any subgoal targets upload_authority / media_file / dataset, run the multi-step dependency planner
                uses_survey_media_graph = any(
                    sg.target_entity in {"upload_authority", "media_file", "dataset", "survey_task"}
                    for sg in goal_plan.subgoals
                )
                if uses_survey_media_graph and has_target_proj:
                    state_trace.append("DEPENDENCY_PLANNER")
                    dep_res = await execute_survey_media_dependency_plan(
                        opaque_token=opaque_token,
                        goal_plan=goal_plan,
                        catalog=self.tool_catalog,
                        gateway=self.live_gateway,
                        role=rec.role,
                    )
                    be_calls += dep_res.be_calls
                    cache_hits += dep_res.cache_hits
                    executed_tools = list(dep_res.executed_tools)
                    denied_tools = list(dep_res.blocked_steps)
                    citations.extend(dep_res.citations)
                    data_limitations.extend(dep_res.limitations)

                    if dep_res.authority_summary is not None or dep_res.media_summary is not None:
                        state_trace.append("ANSWER_QUALITY_GATE")
                        proj_title = goal_plan.resolved_project_name or goal_plan.resolved_project_id
                        lines: list[str] = [f"Tổng hợp dữ liệu khảo sát cho dự án **{proj_title}**:"]
                        needs_mobile_channel = any(sg.channel_filter == "mobile" for sg in goal_plan.subgoals)
                        needs_authority = any(sg.target_entity == "upload_authority" for sg in goal_plan.subgoals)
                        needs_media = any(sg.target_entity in {"media_file", "dataset"} for sg in goal_plan.subgoals)

                        if dep_res.authority_summary is not None:
                            auth_s = dep_res.authority_summary
                            tot_t_label = str(auth_s.total_tasks) if auth_s.total_tasks is not None else "chưa rõ tổng (có phân trang)"
                            if auth_s.assigned_operators:
                                op_list = "; ".join(
                                    f"**{op['displayName']}** ({op['taskCount']} nhiệm vụ, {op['datasetCount']} dataset)"
                                    for op in auth_s.assigned_operators[:8]
                                )
                                lines.append(
                                    f"- **Phi công được phân công nhiệm vụ khảo sát** (đã kiểm tra {auth_s.tasks_inspected}/{tot_t_label} nhiệm vụ): {op_list}."
                                )
                            else:
                                lines.append(
                                    f"- **Nhiệm vụ khảo sát** ({auth_s.tasks_inspected}/{tot_t_label}): chưa ghi nhận phi công nào được phân công."
                                )
                            if needs_authority and not auth_s.authorized_uploader_verified:
                                lines.append(
                                    "- *Phân biệt quyền tải lên*: Danh sách trên là **phi công được phân công nhiệm vụ**; "
                                    "quyền tải video cụ thể từng tài khoản (authorized uploader) cần đối chiếu thêm chính sách phân quyền trên máy chủ."
                                )
                                data_limitations.append("authorized_uploader_policy_unverified")
                            relevant_facts.append(
                                {
                                    "kind": "upload_authority",
                                    "tasks_inspected": auth_s.tasks_inspected,
                                    "total_tasks": auth_s.total_tasks,
                                    "assigned_operators": list(auth_s.assigned_operators),
                                    "authorized_uploader_verified": auth_s.authorized_uploader_verified,
                                }
                            )
                        if dep_res.media_summary is not None:
                            ms = dep_res.media_summary
                            t_tot_str = str(ms.total_tasks) if ms.total_tasks is not None else "chưa rõ tổng (phân trang)"
                            d_tot_str = str(ms.total_datasets_reported) if ms.total_datasets_reported is not None else "chưa rõ tổng (phân trang)"
                            lines.append(
                                f"- **Số liệu dataset & tệp media đã kiểm tra** (độ phủ: {ms.tasks_inspected}/{t_tot_str} nhiệm vụ, "
                                f"{ms.datasets_inspected}/{d_tot_str} dataset, trạng thái `{ms.coverage_state}`): "
                                f"**{ms.video_count} video**, **{ms.image_count} hình ảnh**"
                                + (f"; người nộp dataset (submitter): {', '.join(ms.dataset_submitters)}" if ms.dataset_submitters else "")
                                + "."
                            )
                            if ms.reused_media_files_across_datasets > 0:
                                lines.append(
                                    f"- Có **{ms.reused_media_files_across_datasets}** tệp dùng lại giữa nhiều dataset (đã khử trùng theo mã tệp)."
                                )
                            if needs_mobile_channel:
                                lines.append(
                                    f"- *Giới hạn nguồn Mobile*: Dữ liệu hiện có ghi nhận `{ms.datasets_with_device_id}` dataset có mã thiết bị (`deviceId`), "
                                    "nhưng chưa có trường phân loại nguồn **Mobile vs Web** nên chưa thể khẳng định số lượng tải lên riêng từ Mobile."
                                )
                                data_limitations.append("missing_explicit_mobile_source_channel_field")
                            relevant_facts.append(
                                {
                                    "kind": "media_aggregation",
                                    "video_count": ms.video_count,
                                    "image_count": ms.image_count,
                                    "datasets_inspected": ms.datasets_inspected,
                                    "total_datasets": ms.total_datasets_reported,
                                    "dataset_submitters": list(ms.dataset_submitters),
                                    "mobile_upload_count": ms.mobile_upload_count,
                                    "coverage_state": ms.coverage_state,
                                    "coverage_complete": ms.coverage_complete,
                                }
                            )
                        answer_text = "\n".join(lines)
                        # Strict Phase 4 & 5 completion rule:
                        # NEVER mark 'ok' if Mobile channel filter was requested without verified sourceChannel,
                        # or if authorized_uploader was requested without verified BE policy rule,
                        # or if pagination/budget left coverage incomplete, or if any step was blocked.
                        media_complete = (not needs_media) or (
                            dep_res.media_summary is not None
                            and dep_res.media_summary.coverage_complete
                            and not needs_mobile_channel
                        )
                        auth_complete = (not needs_authority) or (
                            dep_res.authority_summary is not None
                            and dep_res.authority_summary.authorized_uploader_verified
                            and not dep_res.authority_summary.has_more_tasks
                        )
                        full_ok = media_complete and auth_complete and not dep_res.blocked_steps
                        status = "ok" if full_ok else "partial"
                        navigation_actions = build_fe_nav_actions(
                            rec.role,
                            ("surveys", "project_detail"),
                            project_id=goal_plan.resolved_project_id or rec.selected_project_id,
                        )
                    else:
                        # Blocked by permissions (e.g. role_unverified_empty) -> fall through to honest Answer Quality Gate
                        rejected_map: dict[str, list[CompatibilityVerdict]] = {}
                        for sg in goal_plan.subgoals:
                            _, rej_verdicts = select_compatible_tools_for_subgoal(
                                sg, self.tool_catalog, role=rec.role, has_project=has_target_proj
                            )
                            rejected_map[sg.goal_id] = rej_verdicts
                        state_trace.append("ANSWER_QUALITY_GATE")
                        gate_dec = validate_tool_results_against_subgoals(
                            goal_plan, {}, rejected_map, self.tool_catalog
                        )
                        status = gate_dec.status
                        answer_text = gate_dec.answer_text
                        data_limitations.extend(gate_dec.limitations)
                        navigation_actions = build_fe_nav_actions(
                            rec.role,
                            ("surveys", "project_detail"),
                            project_id=goal_plan.resolved_project_id or rec.selected_project_id,
                        )
                else:
                    compatible_ids: list[str] = []
                    rejected_map = {}
                    for sg in goal_plan.subgoals:
                        comp_specs, rej_verdicts = select_compatible_tools_for_subgoal(
                            sg, self.tool_catalog, role=rec.role, has_project=has_target_proj
                        )
                        rejected_map[sg.goal_id] = rej_verdicts
                        for sp in comp_specs:
                            if sp.tool_id not in compatible_ids:
                                compatible_ids.append(sp.tool_id)
                    executed_payloads: dict[str, dict[str, Any]] = {}
                    if compatible_ids and has_target_proj:
                        state_trace.append("EXECUTE")
                        self.dynamic_tools.gateway = self.live_gateway
                        exec_res = await self.dynamic_tools.execute_plan(
                            opaque_token, tuple(compatible_ids[:3]), max_calls=3
                        )
                        be_calls += int(exec_res["be_calls"])
                        cache_hits += int(exec_res["cache_hits"])
                        executed_payloads = dict(exec_res["executed"])
                        executed_tools = list(executed_payloads.keys())
                        denied_tools = list(exec_res["denied"])
                    state_trace.append("ANSWER_QUALITY_GATE")
                    gate_dec = validate_tool_results_against_subgoals(
                        goal_plan, executed_payloads, rejected_map, self.tool_catalog
                    )
                    status = gate_dec.status
                    answer_text = gate_dec.answer_text
                    data_limitations.extend(gate_dec.limitations)
                    navigation_actions = build_fe_nav_actions(
                        rec.role,
                        ("surveys", "project_detail"),
                        project_id=goal_plan.resolved_project_id or rec.selected_project_id,
                    )
            elif is_screen_location_query(message):
                resolved_intent = "screen_context"
                status = "ok"
                source_types.append("screen_context")
                answer_text = render_screen_context_answer(parsed_screen, rec.role, selected_proj_name)
            elif is_deictic_entity_query(message):
                resolved_intent = "screen_context"
                source_types.append("screen_context")
                status, answer_text = render_deictic_entity_answer(parsed_screen, wc)
            elif is_executive_priority_query(message):
                resolved_intent = "risk_analysis"
                if not rec.selected_project_id:
                    status = "clarification"
                    answer_text = "Để tổng hợp việc cần ưu tiên hôm nay theo dữ liệu thật, bạn vui lòng chọn trước một dự án nhé."
                    navigation_actions = build_fe_nav_actions(rec.role, ("projects",))
                else:
                    state_trace.append("EXECUTE")
                    source_types.append("roadguard_be")
                    tool_decision_reason = "executive_priority_synthesis"
                    self.dynamic_tools.gateway = self.live_gateway
                    prio_tools: tuple[str, ...] = ("summary", "defects") if rec.role == Role.PM else ("summary",)
                    exec_res = await self.dynamic_tools.execute_plan(opaque_token, prio_tools, max_calls=2)
                    be_calls += int(exec_res["be_calls"])
                    cache_hits += int(exec_res["cache_hits"])
                    executed_tools = list(exec_res["executed"].keys())
                    denied_tools = list(exec_res["denied"])
                    summary_data = exec_res["executed"].get("summary")
                    defects_data = exec_res["executed"].get("defects")
                    if summary_data is not None:
                        state_trace.append("SYNTHESIZE")
                        answer_text, relevant_facts, data_limitations = render_executive_priorities(
                            summary_data, defects_data=defects_data
                        )
                        citations.append({"source": "RoadGuard Reporting Summary", "read_at": str(summary_data.get("readAt") or "")})
                        navigation_actions = build_fe_nav_actions(
                            rec.role, ("project_detail", "reports", "proposals"), project_id=rec.selected_project_id
                        )
                        status = "ok"
                    else:
                        status = "partial"
                        answer_text = "Hiện chưa đọc được dữ liệu báo cáo dự án để xếp hạng ưu tiên hôm nay."
                        data_limitations.append("summary_unavailable")
            elif is_completion_verification_query(message):
                resolved_intent = "progress_analysis"
                if not rec.selected_project_id:
                    status = "clarification"
                    answer_text = "Bạn muốn kiểm tra tiến độ hoàn thành của dự án nào? Vui lòng chọn một dự án trước nhé."
                else:
                    state_trace.append("EXECUTE")
                    source_types.append("roadguard_be")
                    tool_decision_reason = "completion_verification"
                    self.dynamic_tools.gateway = self.live_gateway
                    exec_res = await self.dynamic_tools.execute_plan(opaque_token, ("summary",), max_calls=1)
                    be_calls += int(exec_res["be_calls"])
                    cache_hits += int(exec_res["cache_hits"])
                    executed_tools = list(exec_res["executed"].keys())
                    denied_tools = list(exec_res["denied"])
                    summary_data = exec_res["executed"].get("summary")
                    if summary_data is not None:
                        state_trace.append("SYNTHESIZE")
                        answer_text, relevant_facts, data_limitations = render_completion_check(summary_data)
                        citations.append({"source": "RoadGuard Reporting Summary", "read_at": str(summary_data.get("readAt") or "")})
                        navigation_actions = build_fe_nav_actions(
                            rec.role, ("acceptance", "reports"), project_id=rec.selected_project_id
                        )
                        status = "ok"
                    else:
                        status = "partial"
                        answer_text = "Hiện chưa đọc được báo cáo tổng hợp của dự án nên chưa thể xác nhận trạng thái hoàn thành."
                        data_limitations.append("summary_unavailable")
            elif is_feature_or_guide_question(message, mode):
                allow_demo_in_live = (
                    self.settings.deploy_profile.value != "server"
                    and os.environ.get("TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE", "0").strip().lower() in {"1", "true", "yes"}
                )
                if allow_demo_in_live and self.settings.demo_enabled:
                    status = "ok"
                    source_types.append("local_guide")
                    answer_text, navigation_actions = render_lowtech_guide_answer(
                        message, rec.role, project_id=rec.selected_project_id
                    )
                else:
                    # V2 Section 6: Block demo/static fallback knowledge in live mode until approved docs are loaded.
                    rag_calls += 1
                    non_demo_hits: list[Any] = []
                    try:
                        prod_status = await asyncio.to_thread(self.knowledge.status, "")
                        if getattr(prod_status, "chunk_count", 0) > 0:
                            prod_retriever = SQLiteRetriever(self.knowledge, expected_catalog_digest=getattr(prod_status, "catalog_digest", ""))
                            sr_prod = await prod_retriever.search(RetrievalQuery(text=message, context=rec.to_verified_context(conv_id)))
                            non_demo_hits = [
                                ev for ev in sr_prod.evidence
                                if not str(ev.source.source_id or "").lower().startswith("demo.")
                            ]
                    except Exception:
                        non_demo_hits = []
                    if non_demo_hits:
                        top = non_demo_hits[0]
                        status = "ok"
                        source_types.append("approved_knowledge")
                        answer_text = f"Theo tài liệu đã phê duyệt ({top.source.source_id}, phiên bản {top.source.version}): {top.text}"
                        citations.append(
                            {
                                "source": top.source.source_id,
                                "locator": top.source.locator,
                                "version": top.source.version,
                            }
                        )
                    else:
                        status = "unsupported"
                        source_types.append("knowledge_unavailable")
                        answer_text = (
                            "Hiện tại kho tài liệu quy trình chính thức của Hoàng Hải chưa được nạp vào hệ thống "
                            "nên em chưa thể trích dẫn quy định chi tiết cho câu hỏi này. "
                            "Các chức năng tra cứu số liệu dự án thực tế và điều hướng màn hình vẫn hoạt động bình thường."
                        )
                        data_limitations.append("knowledge_unavailable")
            elif is_personnel_q:
                if not rec.selected_project_id:
                    status = "clarification"
                    answer_text = (
                        "Dạ sếp, để kiểm tra nhân sự / người đi bay Drone của dự án, sếp vui lòng chọn trước một dự án trong danh sách (hoặc mở trang Chi tiết dự án) ạ."
                    )
                    navigation_actions = build_fe_nav_actions(rec.role, ("projects", "personnel"))
                else:
                    state_trace.append("EXECUTE")
                    source_types.append("roadguard_be")
                    tool_decision_reason = "personnel_lookup"
                    self.dynamic_tools.gateway = self.live_gateway
                    plan_tools: tuple[str, ...] = (
                        ("get_projects_by_projectid_members", "get_projects_by_projectid_survey_tasks")
                        if personnel_role_filter == "OPERATOR"
                        else ("get_projects_by_projectid_members",)
                    )
                    exec_res = await self.dynamic_tools.execute_plan(opaque_token, plan_tools, max_calls=2)
                    be_calls += int(exec_res["be_calls"])
                    cache_hits += int(exec_res["cache_hits"])
                    executed_tools = list(exec_res["executed"].keys())
                    denied_tools = list(exec_res["denied"])
                    members_data = exec_res["executed"].get("get_projects_by_projectid_members")
                    tasks_data = exec_res["executed"].get("get_projects_by_projectid_survey_tasks")
                    if members_data is not None:
                        state_trace.append("SYNTHESIZE")
                        answer_text, mem_cites, navigation_actions = render_members_and_flight_answer(
                            role_filter=personnel_role_filter,
                            members_payload=members_data,
                            tasks_payload=tasks_data,
                            actor_role=rec.role,
                            project_id=rec.selected_project_id,
                        )
                        citations.extend(mem_cites)
                        status = "ok"
                    elif any(d.get("reason") == "be_error:forbidden" for d in denied_tools):
                        status = "refusal"
                        answer_text = "Dạ sếp, RoadGuard Backend không cấp quyền đọc danh sách nhân sự cho tài khoản này (HTTP 403)."
                        navigation_actions = build_fe_nav_actions(
                            rec.role, ("project_detail",), project_id=rec.selected_project_id
                        )
                    elif any("role_unverified_empty" in str(d.get("reason")) or "tool_disabled" in str(d.get("reason")) for d in denied_tools):
                        status = "unsupported"
                        gap_key = "drone_assignment" if personnel_role_filter == "OPERATOR" else "crew_and_personnel"
                        answer_text = CAPABILITY_GAP_MESSAGES.get(
                            gap_key,
                            "Hiện các API đọc nhân sự/phân công bay chưa được phê duyệt vai trò rõ ràng nên Tommy chặn ở phía server. Bạn có thể xem trực tiếp trong trang Chi tiết dự án.",
                        )
                        data_limitations.append(f"role_unverified_empty:{gap_key}")
                        navigation_actions = build_fe_nav_actions(
                            rec.role, ("project_detail", "personnel"), project_id=rec.selected_project_id
                        )
                    else:
                        status = "partial"
                        answer_text = (
                            "Dạ sếp, em chưa đọc được danh sách nhân sự từ RoadGuard Backend lúc này.\n"
                            "Sếp có thể bấm **Xem Chi tiết dự án** bên dưới để xem trực tiếp mục **Cơ cấu nhân sự thực hiện** ạ."
                        )
                        navigation_actions = build_fe_nav_actions(
                            rec.role, ("project_detail", "personnel"), project_id=rec.selected_project_id
                        )
            elif plan.intent == "greeting":
                source_types.append("local_greeting")
                proj_note = (
                    "Dự án đã được chọn sẵn."
                    if rec.selected_project_id
                    else "Bạn có thể hỏi kiến thức chung ngay hoặc chọn một dự án khi cần tra cứu số liệu RoadGuard."
                )
                answer_text = (
                    f"Chào bạn ({rec.role.value})! Mình là Tommy — trợ lý AI của Hoàng Hải. {proj_note}\n"
                    "Mình có thể hỗ trợ:\n"
                    "- Trả lời câu hỏi phổ thông, giải thích kỹ thuật, viết/soạn nháp văn bản và tính toán\n"
                    "- Tra cứu số liệu lỗi mặt đường, tiến độ sửa chữa, ưu tiên công việc và quy trình RoadGuard\n"
                    "- Điều hướng nhanh tới đúng màn hình bạn được phân quyền."
                )
                navigation_actions = build_fe_nav_actions(
                    rec.role, ("project_detail", "surveys", "proposals"), project_id=rec.selected_project_id
                )
            elif (
                plan.intent in {"clarification", "unsupported"}
                and is_general_knowledge_or_writing(message)
            ) or (
                is_casual_off_topic(message)
            ):
                resolved_intent = (
                    "writing"
                    if re.search(r"\b(?:viet|soan|email|thu|bao cao)\b", fold_vi(message))
                    else ("conversation" if is_casual_off_topic(message) else "general_knowledge")
                )
                state_trace.append("GENERAL_AI")
                source_types.append("general_model")
                tool_decision_reason = "general_query_no_tool"
                t_gen = perf_counter()
                ai_outcome = await self.ai_executor.execute_for_general_query(
                    execution_mode=effective_exec_mode,
                    user_message=message,
                    forbidden_real_project_names=tuple(rec.permitted_projects.values()),
                )
                stages["generation_ms"] = round((perf_counter() - t_gen) * 1000, 2)
                state_trace.append("VERIFY_OUTPUT")
                if ai_outcome.response_origin == "AI" and ai_outcome.ai_text:
                    status = "ok"
                    answer_text = ai_outcome.ai_text
                elif "egress_gate_blocked" in ai_outcome.model_decision_reason:
                    self.security_events["egress_blocked"] += 1
                    status = "refusal"
                    data_limitations.append(ai_outcome.model_decision_reason)
                    answer_text = (
                        "Nội dung câu hỏi chứa thông tin nhạy cảm hoặc tên dự án nội bộ nên Tommy không gửi qua luồng hội thoại chung ra mô hình ngoài. "
                        "Bạn có thể bỏ thông tin riêng tư/tên dự án thật hoặc hỏi theo mã ẩn danh để tiếp tục."
                    )
                else:
                    status = "partial"
                    data_limitations.append(f"model_unavailable:{ai_outcome.model_decision_reason}")
                    answer_text = (
                        "Hiện tại phiên Tommy chưa bật đường gọi mô hình ngôn ngữ tổng quát (hoặc đang ở chế độ cục bộ/hết hạn mức) "
                        "nên chưa thể sinh câu trả lời mở cho câu hỏi phổ thông này. "
                        "Bạn vẫn có thể dùng tính toán nhanh, hướng dẫn quy trình, điều hướng và tra cứu số liệu dự án RoadGuard."
                    )
            elif plan.intent == "out_of_capability":
                # Removed unsafe shortcut (`disc.executable[:2]` -> render_dynamic_get_answer -> status="ok")!
                # Never execute an unrelated tool retrieved by embedding similarity without semantic compatibility.
                status = "unsupported"
                source_types.append("capability_gap_guard")
                tool_decision_reason = "blocked_no_semantically_compatible_tool"
                gap_key = plan.capability_gap or "crew_and_personnel"
                disc = await self.tool_retriever.discover(
                    message,
                    role=rec.role,
                    has_project=rec.selected_project_id is not None,
                    top_k=6,
                )
                discovered_tools = [h.model_dump() for h in disc.all_top_hits]
                answer_text = CAPABILITY_GAP_MESSAGES.get(
                    gap_key,
                    "Dạ sếp, câu hỏi này cần chọn dự án hợp lệ hoặc hiện chưa có API tương thích được cấp quyền cho phiên này.",
                )
                if disc.blocked_candidates:
                    modules = sorted({h.module for h in disc.blocked_candidates[:3]})
                    answer_text += (
                        f"\n(Hệ thống ghi nhận nhóm dữ liệu phù hợp thuộc {', '.join(modules)} hiện chưa khả dụng cho phiên này.)"
                    )
                data_limitations.append(f"api_gap:{gap_key}")
            elif plan.intent == "clarification":
                status = "clarification"
                answer_text = f"Dạ sếp, {plan.clarification_reason or 'sếp vui lòng nói rõ hơn nhu cầu kiểm tra ạ.'}"
            elif plan.intent == "navigation":
                screen_map = {
                    "overview": ("Tổng quan dự án", "pm-dashboard", "Xem chỉ số tổng quan và tiến độ bảo hành."),
                    "projects": ("Danh mục dự án", "pm-projects", "Xem danh sách các dự án bảo hành thuộc phạm vi quản lý."),
                    "reports": ("Báo cáo KPI & Rủi ro", "pm-reports", "Theo dõi chỉ số SLA, tiến độ và rủi ro bảo hành."),
                    "timeline": ("Nhật ký hoạt động", "pm-audit", "Tra cứu dòng thời gian và lịch sử thay đổi dự án."),
                    "surveys": ("Đợt bay Drone", "pm-surveys", "Theo dõi các đợt bay khảo sát và kết quả AI."),
                    "acceptance": ("Nghiệm thu", "pm-acceptance", "Kiểm tra hồ sơ minh chứng và tiến độ nghiệm thu."),
                }
                screen_key = plan.target_screen or "overview"
                label, action_id, purpose = screen_map.get(
                    screen_key,
                    ("Tổng quan dự án", "pm-dashboard", "Xem chỉ số tổng quan và tiến độ bảo hành."),
                )
                navigation_action = {
                    "type": "NAVIGATE_PROPOSAL",
                    "action_id": action_id,
                    "screen_id": screen_key,
                    "label": label,
                    "description": purpose,
                    "project_id": rec.selected_project_id,
                    "revision": rec.revision,
                }
                answer_text = f"Sếp bấm **{label}** để {purpose[0].lower()}{purpose[1:]}"
            elif plan.intent == "project_list":
                proj_data, hit = await self.live_gateway.call_get(opaque_token, "projects")
                be_calls += 0 if hit else 1
                cache_hits += 1 if hit else 0
                raw_proj_items = proj_data.get("items")
                items: list[Any] = raw_proj_items if isinstance(raw_proj_items, list) else []
                names = [str(r.get("name") or r.get("projectId")) for r in items if isinstance(r, dict)]
                if names:
                    bullet = "\n".join(f"- {n}" for n in names[:20])
                    answer_text = f"Dạ sếp, tài khoản hiện được phép đọc {len(names)} dự án:\n{bullet}"
                else:
                    answer_text = "Dạ sếp, tài khoản hiện chưa có dự án nào trong phạm vi được phép đọc."
                citations.append({"source": "RoadGuard GET /projects", "read_at": datetime.now(UTC).isoformat()})
            elif plan.intent == "workflow_guidance":
                rag_calls += 1
                allow_demo_in_live = (
                    self.settings.deploy_profile.value != "server"
                    and os.environ.get("TOMMY_ALLOW_DEMO_KNOWLEDGE_IN_LIVE", "0").strip().lower() in {"1", "true", "yes"}
                )
                # V2 Section 6: Block demo knowledge in live mode (keyword, vector, fallback, cache).
                # Only serve verified non-demo documents from self.knowledge unless explicitly rolled back.
                non_demo_hits: list[Any] = []
                if allow_demo_in_live and self.settings.demo_enabled:
                    retriever = SQLiteRetriever(self.demo_knowledge, expected_catalog_digest=DEMO_CATALOG_SHA256)
                    sr = await retriever.search(RetrievalQuery(text=message, context=rec.to_verified_context(conv_id)))
                    non_demo_hits = list(sr.evidence)
                else:
                    # Check production knowledge index (never self.demo_knowledge, never demo.* neural vectors)
                    try:
                        prod_status = await asyncio.to_thread(self.knowledge.status, "")
                        if getattr(prod_status, "chunk_count", 0) > 0:
                            prod_retriever = SQLiteRetriever(self.knowledge, expected_catalog_digest=getattr(prod_status, "catalog_digest", ""))
                            sr_prod = await prod_retriever.search(RetrievalQuery(text=message, context=rec.to_verified_context(conv_id)))
                            non_demo_hits = [
                                ev for ev in sr_prod.evidence
                                if not str(ev.source.source_id or "").lower().startswith("demo.")
                            ]
                    except Exception:
                        non_demo_hits = []

                if non_demo_hits:
                    top = non_demo_hits[0]
                    answer_text = f"Theo tài liệu đã phê duyệt ({top.source.source_id}, phiên bản {top.source.version}): {top.text}"
                    citations.append(
                        {
                            "source": top.source.source_id,
                            "locator": top.source.locator,
                            "version": top.source.version,
                        }
                    )
                else:
                    status = "unsupported"
                    answer_text = (
                        "Hiện tại kho tài liệu quy trình chính thức của Hoàng Hải chưa được nạp vào hệ thống "
                        "nên em chưa thể trích dẫn quy định chi tiết cho câu hỏi này. "
                        "Các chức năng tra cứu số liệu dự án thực tế và điều hướng màn hình vẫn hoạt động bình thường."
                    )
                    data_limitations.append("knowledge_unavailable")
            elif plan.intent == "timeline_query":
                tl_data, hit = await self.live_gateway.call_get(opaque_token, "timeline")
                be_calls += 0 if hit else 1
                cache_hits += 1 if hit else 0
                raw_tl_items = tl_data.get("items")
                tl_items: list[Any] = raw_tl_items if isinstance(raw_tl_items, list) else []
                raw_av = tl_data.get("availability")
                av_obj: dict[str, Any] = raw_av if isinstance(raw_av, dict) else {}
                av = str(av_obj.get("availability") or "UNKNOWN")
                reasons = [str(r) for r in (av_obj.get("reasonCodes") or []) if r]
                if av != "AVAILABLE":
                    data_limitations.extend(reasons or [f"timeline:{av}"])
                if tl_items:
                    lines = [
                        f"- {it.get('eventType') or it.get('type') or 'Sự kiện'} ({it.get('occurredAt') or it.get('timestamp') or '?'})"
                        for it in tl_items[:5]
                        if isinstance(it, dict)
                    ]
                    answer_text = (
                        f"Dạ sếp, lịch sử sự kiện gần đây ghi nhận {len(tl_items)} mục (trạng thái dữ liệu: {av}):\n"
                        + "\n".join(lines)
                    )
                else:
                    answer_text = f"Dạ sếp, lịch sử sự kiện hiện chưa có bản ghi nào (trạng thái dữ liệu: {av})."
                if reasons:
                    answer_text += f"\nLưu ý dữ liệu bán phần: {', '.join(reasons[:4])}."
                status = "partial" if av != "AVAILABLE" else "ok"
                citations.append({"source": "RoadGuard GET /reports/timeline", "read_at": datetime.now(UTC).isoformat()})
            else:
                state_trace.append("EXECUTE")
                # Route all approved business GETs through DynamicToolExecutor (bounded <= 3 GET/turn, catalog-governed)
                req_tools = plan.required_tools or ("summary",)
                self.dynamic_tools.gateway = self.live_gateway
                exec_res = await self.dynamic_tools.execute_plan(opaque_token, req_tools)
                be_calls += int(exec_res["be_calls"])
                cache_hits += int(exec_res["cache_hits"])
                executed_tools = list(exec_res["executed"].keys())
                denied_tools = list(exec_res["denied"])
                summary_data = exec_res["executed"].get("summary")
                tl_data = exec_res["executed"].get("timeline")
                if summary_data is None:
                    status = "partial"
                    answer_text = (
                        "Dạ sếp, hiện tại em chưa đọc được báo cáo tổng hợp từ RoadGuard Backend cho dự án này "
                        "(có thể dự án chưa có dữ liệu báo cáo hoặc kết nối BE đang chậm).\n\n"
                        "**Cách kiểm tra nhanh:**\n"
                        "1. Bấm **Xem Chi tiết dự án** hoặc **Mở Báo cáo & Rủi ro** bên dưới.\n"
                        "2. Hoặc thử hỏi cụ thể hơn như *\"Dự án có bao nhiêu nhân sự?\"* / *\"Dự án có những chức năng nào?\"*."
                    )
                    data_limitations.append("summary_unavailable")
                    navigation_actions = build_fe_nav_actions(
                        rec.role, ("project_detail", "reports"), project_id=rec.selected_project_id
                    )
                else:
                    state_trace.append("SYNTHESIZE")
                    rendered = render_focused_summary_answer(plan, summary_data, timeline_data=tl_data)
                    answer_text = rendered.answer_text
                    status = rendered.status
                    relevant_facts = list(rendered.relevant_facts)
                    citations = list(rendered.citations)
                    data_limitations = list(rendered.data_limitations)
                    suggested_next_steps = list(rendered.suggested_next_steps)
                    navigation_actions = build_fe_nav_actions(
                        rec.role, ("project_detail", "reports", "ai_inbox"), project_id=rec.selected_project_id
                    )
                    aggregates = extract_approved_aggregates_from_summary(summary_data)
                    period_str = str(summary_data.get("readAt") or "2026-12-17")[:10]
                    is_complex = plan.response_mode == "model_assisted_if_approved"
                    task_type: ApprovedTaskType = "general_status"
                    if plan.intent == "progress_analysis":
                        task_type = "progress_analysis"
                    elif plan.intent == "project_overview":
                        task_type = "project_overview"
                    elif plan.requested_metrics == ("projectDistinctDefects",):
                        task_type = "defect_count"
                    elif "defectsByStatus" in plan.requested_metrics:
                        task_type = (
                            "pending_defects"
                            if plan.status_filter == "pending"
                            else ("completed_defects" if plan.status_filter == "completed" else "defect_count")
                        )
                    elif "repairItemsByStatus" in plan.requested_metrics:
                        task_type = "repair_progress"
                    elif "repairAcceptanceRate" in plan.requested_metrics:
                        task_type = "acceptance_rate"

                    ai_outcome = await self.ai_executor.execute_for_business_query(
                        execution_mode=exec_mode,
                        is_complex_reasoning=is_complex,
                        verified_aggregates=aggregates,
                        period=period_str,
                        project_alias="PROJECT_A",
                        task_type=task_type,
                        forbidden_real_project_names=tuple(rec.permitted_projects.values()),
                    )
                    state_trace.append("VERIFY_OUTPUT")
                    if ai_outcome.response_origin == "AI" and ai_outcome.ai_text:
                        answer_text = restore_local_project_alias(
                            ai_outcome.ai_text,
                            alias="PROJECT_A",
                            real_project_name=selected_proj_name,
                        )
                    elif ai_outcome.response_origin == "LOCAL_FALLBACK":
                        self.security_events["egress_blocked"] += 1
                        data_limitations.append(f"ai_fallback:{ai_outcome.model_decision_reason}")

            stages["execution_ms"] = round((perf_counter() - t_exec) * 1000, 2)

            # Update short-lived working context for multi-turn follow-ups
            entity_type = (
                "defect"
                if any("Defect" in m or "defect" in m for m in plan.requested_metrics)
                else ("timeline" if plan.intent == "timeline_query" else None)
            )
            screen_hint = (
                "reports"
                if plan.intent in {"metric_query", "project_overview", "progress_analysis"}
                else ("timeline" if plan.intent == "timeline_query" else plan.target_screen)
            )
            rec.working_context = ConversationWorkingContext(
                actor_id=rec.actor_id,
                session_id=rec.opaque_token[:24],
                project_id=rec.selected_project_id,
                revision=rec.revision,
                last_intent=plan.intent,
                last_metrics=plan.requested_metrics or (wc.last_metrics if wc else ()),
                last_entity_type=entity_type or (wc.last_entity_type if wc else None),
                last_entity_id=(
                    parsed_screen.selected_entity
                    if parsed_screen is not None
                    else (wc.last_entity_id if wc else None)
                ),
                last_screen=screen_hint or (parsed_screen.route_id if parsed_screen else None) or (wc.last_screen if wc else None),
                last_period=wc.last_period if wc else None,
                last_status_filter=plan.status_filter,
                last_report_ref=wc.last_report_ref if wc else None,
                turn_count=(wc.turn_count + 1) if wc else 1,
            )

            total_ms = round((perf_counter() - t0) * 1000, 2)
            # Reconcile total model calls, tokens, and VND across NLU + Generation (zero hidden spend!)
            extra_nlu_used = nlu_ai_outcome is not None and nlu_ai_outcome is not ai_outcome
            total_model_calls = ai_outcome.model_completed_calls + (
                nlu_ai_outcome.model_completed_calls if extra_nlu_used else 0
            )
            total_attempted_calls = ai_outcome.model_attempted_calls + (
                nlu_ai_outcome.model_attempted_calls if extra_nlu_used else 0
            )
            total_in_tok = (ai_outcome.input_tokens or 0) + (
                (nlu_ai_outcome.input_tokens or 0) if extra_nlu_used else 0
            )
            total_out_tok = (ai_outcome.output_tokens or 0) + (
                (nlu_ai_outcome.output_tokens or 0) if extra_nlu_used else 0
            )
            total_vnd = float(ai_outcome.actual_cost_vnd or 0.0) + (
                float(nlu_ai_outcome.actual_cost_vnd or 0.0) if extra_nlu_used else 0.0
            )
            stages["backend_ms"] = round(
                max(0.0, stages.get("execution_ms", 0.0) - stages.get("generation_ms", 0.0)), 2
            )
            stages["ttft_ms"] = None  # Non-streaming HTTP JSON path
            # Persist verified actor + project conversation turn (deterministic title, zero LLM call)
            self.live_history.record_turn(
                actor_id=rec.actor_id,
                project_id=rec.selected_project_id,
                conversation_id=conv_id,
                turn_id=turn_key,
                mode=mode,
                user_message=message,
                assistant_message=answer_text,
                status=status,
                response_origin=ai_outcome.response_origin,
                citations=citations,
            )
            trace_obj = build_live_trace(
                trace_id=trace_id,
                requested_mode=exec_mode.value,
                effective_mode=effective_exec_mode.value,
                source_types=source_types or [f"planner:{resolved_intent}"],
                stages=[*state_trace, "COMPLETE"],
                tool_decision_reason=tool_decision_reason,
                model_decision_reason=ai_outcome.model_decision_reason,
                model_attempted_calls=total_attempted_calls,
                model_completed_calls=total_model_calls,
                result_code=status,
                data_coverage="partial" if data_limitations else "complete",
                final_response_origin=ai_outcome.response_origin,
                latency_ms=total_ms,
                cost_vnd=total_vnd,
                cost_status="RECONCILED" if total_vnd > 0 else ai_outcome.cost_status,
            )
            inspector_payload: dict[str, Any] = {
                "trace_id": trace_id,
                "trace": trace_obj,
                "nlu_engine": goal_plan.nlu_engine,
                "profile": self.settings.profile.value,
                "role": rec.role.value,
                "project_selected": rec.selected_project_id is not None,
                "screen_context_received": parsed_screen is not None,
                "revision": rec.revision,
                "be_calls": be_calls,
                "cache_hits": cache_hits,
                "rag_calls": rag_calls,
                "model_calls": total_model_calls,
                "embedding_calls": embedding_calls,
                "estimated_vnd": total_vnd,
                "actual_vnd": total_vnd,
                "total_latency_ms": total_ms,
                "stage_latencies_ms": stages,
                "quota": {
                    "used_today": quota.used_today,
                    "daily_limit": quota.daily_limit,
                    "remaining": quota.remaining,
                    "day_vn": quota.day_vn,
                },
                "discovered_tools": discovered_tools,
                "executed_tools": executed_tools,
                "denied_tools": denied_tools,
                "state_trace": [*state_trace, "COMPLETE"],
                "catalog_enabled_gets": len(self.tool_catalog.enabled_tools()),
                "catalog_total_gets": len(self.tool_catalog.tools),
                **ai_outcome.to_inspector_dict(),
                "input_tokens": total_in_tok if total_model_calls > 0 else None,
                "output_tokens": total_out_tok if total_model_calls > 0 else None,
                "actual_cost_vnd": total_vnd,
            }
            response_payload: dict[str, Any] = {
                "conversation_id": conv_id,
                "turn_id": turn_key,
                "trace_id": trace_id,
                "mode": mode,
                "execution_mode": exec_mode.value,
                "response_origin": ai_outcome.response_origin,
                "status": status,
                "answer_text": answer_text,
                "intent": resolved_intent,
                "requested_metrics": list(plan.requested_metrics),
                "relevant_facts": relevant_facts,
                "citations": citations,
                "data_limitations": data_limitations,
                "suggested_next_steps": suggested_next_steps,
                "navigation_action": navigation_action,
                "navigation_actions": navigation_actions,
                "inspector": inspector_payload,
            }
            if len(self._idempotent_turns) > 512:
                self._idempotent_turns.clear()
            self._idempotent_turns[(rec.actor_id, turn_key)] = response_payload
            return response_payload
        finally:
            self.actor_quota.release_active(rec.actor_id)
