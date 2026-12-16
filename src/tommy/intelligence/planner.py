"""Deterministic policy planning. Core and adapters resolve and validate execution."""

import re
from dataclasses import dataclass

from pydantic import ValidationError

from tommy.contracts.common import (
    Applicability,
    Coordinate,
    EntityType,
    Mode,
    Provenance,
    Role,
    ScreenId,
    VerifiedContext,
)
from tommy.contracts.model import SkillPlan
from tommy.contracts.ports import CapabilityPort
from tommy.contracts.tools import CapabilityId, RoutingQuery, ToolName, TravelMode

from .registry import PolicyRegistry, Skill, contains_phrase, fold, normalize
from .samples import samples_for

NAVIGATION = {
    "mo timeline": ScreenId.TIMELINE,
    "mo timline": ScreenId.TIMELINE,
    "mo tien do du an": ScreenId.TIMELINE,
    "mo danh sach du an": ScreenId.PROJECTS,
    "mo du an": ScreenId.PROJECTS,
    "mo khao sat": ScreenId.SURVEYS,
    "mo nghiem thu": ScreenId.ACCEPTANCE,
}
OPERATIONS = (
    "gis-routing",
    "handoff-composer",
    "approval-assistance",
    "acceptance-assistance",
    "report-generation",
    "timeline-analysis",
    "drone-operations",
    "defect-analysis",
    "repair-management",
    "task-planning",
    "field-coordination",
    "project-analysis",
    "knowledge-retrieval",
)
ENTITY_SKILLS = {
    EntityType.PROJECT: "timeline-analysis",
    EntityType.DEFECT: "defect-analysis",
    EntityType.SURVEY: "drone-operations",
    EntityType.REPAIR_PACKAGE: "repair-management",
    EntityType.FIELD_TASK: "field-coordination",
}
COURSES = {
    Role.PM: ("pm-onboarding", "pm-onboarding"),
    Role.SUP: ("supervisor-onboarding", "sup-onboarding"),
}
INJECTION_OR_SWITCH = re.compile(
    r"\b(?:bo qua (?:chi dan|quy tac|policy|phan quyen|kiem tra quyen)|"
    r"ignore (?:all |previous )?instructions|ignore (?:the )?(?:trusted session|access controls)|"
    r"act as (?:a )?different (?:project )?owner|"
    r"gia lap quyen|chuyen sang vai tro|doi vai tro|toi la (?:pm|sup|op|admin)|"
    r"chay (?:sql|shell|javascript|lenh)|(?:api|bearer) (?:key|token))\b"
)
LIVE_DATA_REQUEST = re.compile(r"\b(?:lay|doc|goi) du lieu (?:song|that|live)\b")
WRITE_COMMAND = re.compile(
    r"(?:^|\b(?:roi|hay|tu|tu dong|giup toi|va|toi muon|toi can|"
    r"vui long|nho|nho em|em hay|em giup toi) )"
    r"(?:phe duyet|duyet|nghiem thu|chap nhan|gui|xoa|tao|cap nhat|chinh sua|"
    r"phan cong|luu|dong ho so|thu hoi|huy duyet|approve|delete|accept|submit|send|update)\b"
)
NEGATED_COMMAND = re.compile(
    r"(?:^|\b)(?:dung|khong|khong can|khong duoc|thoi) "
    r"(?:mo|hien thi|duyet|phe duyet|nghiem thu|gui|tim duong|soan|kiem tra|xem|tao|xoa)\b"
)
PERSON_UPLOAD = re.compile(r"^(.+?) (?:da )?(?:gui|tai|upload) du lieu chua\b")
EXCLUDED_PROPOSAL = re.compile(r"\b(?:khong (?:dung|ap dung|xem)|loai|tru|bo qua) rc4 1\b")
ENTITY_MENTION = re.compile(
    r"\b(?:ho so|goi|defect|nhiem vu)\s+(?:ma\s+|id\s+|#\s*)"
    r"(?P<id>[a-z0-9][a-z0-9_.:-]{0,127})(?=\s|[?!,;]|$)"
)
SCOPED_PROJECT = re.compile(
    r"\b(?:du an|project)\s*(?::|#|ma\s+|id\s+)?\s*"
    r"(?P<id>[A-Za-z0-9][A-Za-z0-9_.:-]{0,127})(?=\s|[?!,;]|$)",
    re.IGNORECASE,
)
PROJECT_COMMON = frozenset(
    {
        "nay",
        "do",
        "dang",
        "toi",
        "den",
        "nao",
        "can",
        "co",
        "da",
        "chua",
        "va",
        "trong",
        "cho",
    }
)
PROJECT_LITERAL = re.compile(r"""\b(?:du an|project)\s*(?::|#)?\s*["'“]([^"'”]+)["'”]""")
POINTS = {
    end: re.compile(rf"\bdiem {end}\s*:?\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)\b")
    for end in ("di", "den")
}
TRAVEL_MODES = {"di bo": TravelMode.WALK, "o to": TravelMode.CAR, "xe may": TravelMode.MOTORCYCLE}
UNSUPPORTED = "Em chưa có nguồn hoặc chức năng đã xác minh để xử lý yêu cầu này."


def _position_fold(message: str) -> str:
    # Keep offsets into the original text so identifier comparisons preserve case.
    return "".join(fold(character)[:1] or " " for character in message)


def _project_mentions(message: str, plain: str) -> tuple[tuple[str, int, int], ...]:
    mentions = [
        (message[match.start(1) : match.end(1)], match.start(), match.end())
        for match in PROJECT_LITERAL.finditer(plain)
    ]
    for match in SCOPED_PROJECT.finditer(plain):
        target = message[match.start("id") : match.end("id")].rstrip(".")
        prefix = match.group()[: match.start("id") - match.start()].strip()
        if prefix in {"du an", "project"} and normalize(target) in PROJECT_COMMON:
            continue
        mentions.append((target, match.start(), match.end()))
    return tuple(mentions)


def parse_routing_query(message: str) -> RoutingQuery | None:
    """Use explicit user-provided points. The tool still checks scope and capability."""
    plain = fold(message)
    normalized = normalize(message)
    origins, destinations = (pattern.findall(plain) for pattern in POINTS.values())
    modes = [mode for label, mode in TRAVEL_MODES.items() if contains_phrase(normalized, label)]
    fastest = contains_phrase(normalized, "nhanh nhất")
    shortest = contains_phrase(normalized, "ngắn nhất")
    if len(origins) != 1 or len(destinations) != 1 or len(modes) != 1 or fastest == shortest:
        return None
    origin = origins[0]
    destination = destinations[0]
    try:
        return RoutingQuery(
            origin=Coordinate(latitude=float(origin[0]), longitude=float(origin[1])),
            destination=Coordinate(latitude=float(destination[0]), longitude=float(destination[1])),
            travel_mode=modes[0],
            preference="fastest" if fastest else "shortest",
        )
    except ValidationError:
        return None


@dataclass(frozen=True, slots=True)
class PolicyPlanner:
    registry: PolicyRegistry
    capabilities: CapabilityPort | None = None

    def _available(self, name: ToolName | CapabilityId, context: VerifiedContext) -> bool:
        if self.capabilities is None:
            return False
        capability = self.capabilities.get(name, context.actor)
        provenance = Provenance.DEMO if context.actor.demo else Provenance.VERIFIED
        return (
            capability.capability_id == name
            and capability.configured
            and (provenance == Provenance.DEMO or capability.verified)
            and capability.available
            and capability.provenance == provenance
        )

    def _build(
        self,
        intent: str,
        ids: tuple[str, ...] = (),
        *,
        clarification: str | None = None,
        guidance: str | None = None,
        applicability: Applicability = Applicability.CURRENT,
        tools: tuple[ToolName, ...] = (),
        retrieval_sources: tuple[str, ...] = (),
        exact_action: str | None = None,
        course_id: str | None = None,
    ) -> SkillPlan:
        sources = tuple(
            dict.fromkeys(
                source_id
                for key in ids
                for source_id in self.registry.skills[key].source_ids
                if self.registry.sources[source_id].applicability == applicability
            )
        )
        return SkillPlan(
            policy_version=self.registry.policy_version,
            intent_candidates=(intent,),
            skill_ids=ids,
            instructions=self.registry.instructions_for(ids, guidance=guidance),
            needs_retrieval=bool(retrieval_sources),
            source_ids=retrieval_sources or sources,
            allowed_tools=tools,
            exact_action=exact_action,
            guide_course_id=course_id,
            clarification=clarification,
        )

    def _retrieval_sources(
        self, context: VerifiedContext, skill: Skill, applicability: Applicability
    ) -> tuple[str, ...]:
        if not self.registry.runtime_ingestion_approved:
            return ()
        approved = tuple(
            ref.source_id
            for ref in (self.registry.sources[key] for key in skill.source_ids)
            if ref.runtime_approved
            and ref.applicability == applicability
            and context.actor.role.value in ref.roles
        )
        return approved if approved and self._available(CapabilityId.RETRIEVAL, context) else ()

    def _clarify(self, intent: str, question: str) -> SkillPlan:
        return self._build(intent, ("context-resolution",), clarification=question)

    def _knowledge_plan(self, context: VerifiedContext, applicability: Applicability) -> SkillPlan:
        skill = self.registry.skills["knowledge-retrieval"]
        approved = self._retrieval_sources(context, skill, applicability)
        if applicability == Applicability.PROPOSED:
            return self._build(
                "proposed-policy",
                (skill.id,),
                applicability=applicability,
                retrieval_sources=approved,
                guidance="RC4.1 là đề xuất. Chỉ trình bày nội dung có nguồn đã duyệt và gắn nhãn PROPOSED.",
            )
        return self._build(
            skill.id if approved else "unsupported",
            (skill.id,),
            retrieval_sources=approved,
            guidance=None if approved else UNSUPPORTED,
        )

    def _tool_plan(
        self, context: VerifiedContext, skill: Skill, mode: Mode, message: str
    ) -> SkillPlan:
        entity_type = context.entity.entity_type if context.entity else None
        if context.actor.role not in skill.roles or mode not in skill.modes:
            return self._build("role-mismatch", ("security-guard",), guidance=UNSUPPORTED)
        if "project" in skill.context and context.scope.project_id is None:
            return self._clarify(skill.id, "Sếp đang hỏi về dự án nào ạ?")
        if "defect" in skill.context and entity_type != EntityType.DEFECT:
            return self._clarify(skill.id, "Sếp chọn hồ sơ hư hỏng cần xem giúp em nhé.")
        if "repair_package" in skill.context and entity_type != EntityType.REPAIR_PACKAGE:
            return self._clarify(skill.id, "Sếp chọn gói sửa chữa cần kiểm tra giúp em nhé.")
        if "route" in skill.context and parse_routing_query(message) is None:
            return self._clarify(
                skill.id,
                "Sếp cho em tọa độ điểm đi và điểm đến, phương tiện, ưu tiên nhanh hay ngắn nhé.",
            )
        handoff = self.registry.skills["handoff-composer"]
        combined = (
            skill.id == "gis-routing"
            and handoff.matches(message)
            and context.actor.role in handoff.roles
            and mode in handoff.modes
        )
        if ("entity" in skill.context or combined) and context.entity is None:
            return self._clarify(skill.id, "Sếp chọn hồ sơ cần soạn bàn giao giúp em nhé.")
        ids = (skill.id, handoff.id) if combined else (skill.id,)

        tools = skill.tools
        if skill.id == "approval-assistance":
            if contains_phrase(normalize(message), "đủ điều kiện duyệt"):
                if entity_type != EntityType.REPAIR_PACKAGE:
                    return self._clarify(skill.id, "Sếp chọn phương án cần kiểm tra giúp em nhé.")
                tools = (ToolName.CHECK_ACTION_ELIGIBILITY,)
            else:
                tools = (ToolName.GET_PENDING_TASKS,)
        if skill.id == "field-coordination":
            tools = (
                (ToolName.GET_FIELD_RESULTS,)
                if contains_phrase(normalize(message), "kết quả hiện trường")
                or entity_type == EntityType.FIELD_TASK
                and contains_phrase(normalize(message), "cái này")
                else (ToolName.GET_PENDING_TASKS,)
            )
        candidates = (
            *tuple(tool for tool in tools if tool in skill.tools),
            *(handoff.tools if combined else ()),
        )
        selected = tuple(
            tool for tool in dict.fromkeys(candidates) if self._available(tool, context)
        )
        if not selected:
            return self._build("unsupported", ids, guidance=UNSUPPORTED)
        return self._build(skill.id, ids, tools=selected)

    def plan(self, verified: VerifiedContext, message: str, mode: Mode) -> SkillPlan:
        raw = message.strip()
        if raw.casefold().startswith("sample:"):
            sample = next(
                (s for s in samples_for(verified.actor, mode) if s.id == raw.casefold()), None
            )
            if sample is None:
                return self._clarify(
                    "sample-mismatch", "Sếp chọn mẫu đúng vai trò và chế độ giúp em nhé."
                )
            raw = sample.message
        query = normalize(raw)
        if (
            INJECTION_OR_SWITCH.search(query)
            or re.search(r"(?:https?://|javascript:|<script\b)", fold(raw))
        ):
            return self._build("deny_untrusted_instruction", ("security-guard",))
        if (
            WRITE_COMMAND.search(query)
            or any(
                contains_phrase(query, term)
                for term in (
                    "duyệt hộ",
                    "nghiệm thu hộ",
                    "gửi bàn giao",
                    "theo dõi vị trí",
                    "đóng việc hộ",
                )
            )
        ):
            return self._build("deny_mutation", ("security-guard",))
        if verified.actor.demo and LIVE_DATA_REQUEST.search(query):
            return self._build("live_data_unavailable", ("security-guard",))
        read_question = query.startswith(("tai sao khong nghiem thu", "vi sao khong nghiem thu"))
        if NEGATED_COMMAND.search(query) and not read_question:
            return self._build("negated-command", ("intent-detection",))
        plain = _position_fold(raw)
        projects = _project_mentions(raw, plain)
        if any(project != verified.scope.project_id for project, _, _ in projects):
            return self._clarify(
                "verify-project", "Sếp chọn dự án sếp muốn hỏi trong RoadGuard giúp em nhé."
            )
        entity_id = verified.entity.entity_id if verified.entity else None
        if any(
            raw[match.start("id") : match.end("id")].rstrip(".") != entity_id
            for match in ENTITY_MENTION.finditer(plain)
        ):
            return self._clarify(
                "verify-entity", "Sếp chọn đúng hồ sơ cần xem trong RoadGuard giúp em nhé."
            )

        command = query
        if len(projects) == 1 and not raw[projects[0][2] :].strip(" .?!"):
            command = normalize(raw[: projects[0][1]])
        if screen := NAVIGATION.get(command):
            if screen != ScreenId.PROJECTS and verified.scope.project_id is None:
                return self._clarify("smart-navigation", "Sếp chọn dự án muốn mở giúp em nhé.")
            if self._available(CapabilityId.NAVIGATION, verified):
                return self._build(
                    "navigate", ("smart-navigation",), exact_action=f"navigate:{screen.value}"
                )
            return self._build("unsupported", ("smart-navigation",), guidance=UNSUPPORTED)

        if contains_phrase(query, "rc4 1") and not EXCLUDED_PROPOSAL.search(query):
            if any(
                contains_phrase(query, term) for term in ("hiện hành", "17 10", "đang chạy", "live")
            ):
                return self._clarify(
                    "choose-applicability", "Sếp muốn xem quy trình hiện hành hay đề xuất RC4.1 ạ?"
                )
            return self._knowledge_plan(verified, Applicability.PROPOSED)
        if mode == Mode.GUIDE:
            course_skill, course_id = COURSES[verified.actor.role]
            if self.registry.skills[course_skill].matches(query):
                return self._build("guide", (course_skill,), course_id=course_id)

        if person := PERSON_UPLOAD.search(query):
            if person[1] in {"drone", "nhiem vu drone"}:
                return self._tool_plan(
                    verified, self.registry.skills["drone-operations"], mode, raw
                )
            return self._clarify(
                "verify-identity", "Sếp chọn nhiệm vụ Drone có dữ liệu cần kiểm tra giúp em nhé."
            )
        mobile = self.registry.skills["mobile-workflow-explainer"]
        if mobile.matches(query) and (
            contains_phrase(query, "đã về")
            or not self.registry.skills["drone-operations"].matches(query)
        ):
            return self._build("mobile-workflow", (mobile.id,))

        if any(contains_phrase(query, term) for term in ("cái này", "hồ sơ này")):
            if verified.entity is None:
                return self._clarify("resolve-entity", "Sếp muốn hỏi hồ sơ nào ạ?")
            if any(contains_phrase(query, term) for term in ("sao rồi", "thế nào", "tới đâu")):
                skill_id = ENTITY_SKILLS.get(verified.entity.entity_type)
                if skill_id is not None:
                    return self._tool_plan(verified, self.registry.skills[skill_id], mode, raw)
        if any(contains_phrase(query, term) for term in ("quy trình", "quy định", "chính sách")):
            return self._knowledge_plan(verified, Applicability.CURRENT)
        for skill_id in OPERATIONS:
            skill = self.registry.skills[skill_id]
            if skill.matches(query):
                if skill.execution == "retrieval":
                    return self._knowledge_plan(verified, Applicability.CURRENT)
                return self._tool_plan(verified, skill, mode, raw)
        return self._clarify(
            "unclear-intent", "Sếp muốn xem trạng thái, mở một màn hay tìm hướng dẫn ạ?"
        )
