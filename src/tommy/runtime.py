import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import Engine

from .config import WORKSPACE, Settings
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
from .contracts.model import RequestBudget, SkillPlan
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
from .core.budget.persistent import SQLiteBudgetLedger
from .core.model.provider import ProviderAdapter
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
from .intelligence.planner import PolicyPlanner
from .intelligence.registry import PolicyRegistry, normalize
from .knowledge.index import SQLiteKnowledgeIndex
from .knowledge.local_cli import DEMO_CATALOG_SHA256, load_demo_catalog
from .knowledge.retrieval import SQLiteRetriever
from .tools.authorization import parse_tool_call
from .tools.capabilities import DEMO_PROJECT, SourceCapabilities, is_demo_actor
from .tools.executor import ScopedToolExecutor
from .tools.navigation import ActionGrant, ActionRegistry, ActionResolution
from .tools.roadguard import MockRoadGuardRead
from .tools.routing import DisabledRouting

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
            scope = Scope(conversation_id=request.conversation_id, project_id=DEMO_PROJECT, revision=0)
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
        elif mode == Mode.ASSISTANT and "do phu la gi" in normalize(message) and not set(
            plan.intent_candidates
        ) & {
            "deny_untrusted_instruction", "deny_mutation", "live_data_unavailable",
            "verify-project", "verify-entity", "negated-command",
        }:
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
            args["title"] = "Công việc mẫu"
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


class LocalRuntime:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine: Engine = create_sqlite_engine(database_path(settings.storage_dir, "tommy.db"))
        self.sessions = SQLiteSessionStore(self.engine)
        self.conversations = SQLiteConversationStore(self.engine)
        self.usage = SQLiteUsageStore(self.engine)
        self.authority = DemoAuthority(self.conversations)
        self.capabilities = LocalCapabilities(settings)
        self.navigation = LocalNavigation(self.capabilities)
        self.knowledge = SQLiteKnowledgeIndex(database_path(settings.storage_dir, "knowledge.db"))
        self.demo_knowledge = SQLiteKnowledgeIndex(database_path(settings.storage_dir, "knowledge-demo.db"))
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
            await self.demo_knowledge.rebuild(load_demo_catalog(WORKSPACE))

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
