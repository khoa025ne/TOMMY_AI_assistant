"""Semantic Metric Registry, Vietnamese Intent Planner, Working Memory & Evidence Response Engine.

Solves the root cause of raw-metric dumping in read_only_chat.py:
- Maps natural Vietnamese queries (accented, accentless, typos, synonyms, multi-turn follow-ups)
  to exact canonical BE metrics without hardcoding answers or dumping unrelated metrics/UUIDs.
- Enforces strict business semantics: AVAILABLE+0 != UNAVAILABLE/null, never sums incompatible
  entities (e.g. segmentRelatedDefects != projectDistinctDefects, repairItems != defects).
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

from tommy.contracts.common import Role, WireModel

BE_METRIC_SOURCE_SHA = "9cfadaa06eb9d9be4b5575a1d91d89b9259f0ea9"
SEMANTIC_REGISTRY_VERSION = "1.0.0"


class MetricDefinition(WireModel):
    code: str
    display_name_vi: str
    business_definition: str
    entity_type: str
    unit: str
    dimensions: tuple[str, ...] = ()
    aggregation_rule: str
    deduplication_rule: str
    source_endpoint: str = "GET /api/v1/projects/{projectId}/reports/summary"
    applicable_roles: tuple[Role, ...] = (Role.PM, Role.SUP)
    aliases_vi: tuple[str, ...] = ()
    common_misunderstandings: str = ""
    egress_field: str | None = None


METRIC_REGISTRY: dict[str, MetricDefinition] = {
    "projectDistinctDefects": MetricDefinition(
        code="projectDistinctDefects",
        display_name_vi="tổng số lỗi mặt đường",
        business_definition="Tổng số lỗi mặt đường phân biệt (distinct) thuộc phạm vi toàn dự án.",
        entity_type="defect",
        unit="lỗi",
        aggregation_rule="distinct_count_by_defect_id",
        deduplication_rule="Mỗi defect chỉ đếm 1 lần trong dự án; không cộng từ segmentRelatedDefects.",
        aliases_vi=(
            "tong so loi", "bao nhieu loi", "may loi", "so loi mat duong", "tong defect",
            "so luong loi", "dem loi", "bao nhieu hu hong", "tong hu hong", "loi mat duong",
        ),
        common_misunderstandings="Không cộng segmentRelatedDefects (1 lỗi có thể thuộc nhiều đoạn) hoặc repairItemsByStatus.",
        egress_field="totalDefects",
    ),
    "matchedDistinctDefects": MetricDefinition(
        code="matchedDistinctDefects",
        display_name_vi="số lỗi khớp bộ lọc",
        business_definition="Số lỗi phân biệt khớp phạm vi lọc hiện tại (thời gian/tuyến/đoạn).",
        entity_type="defect",
        unit="lỗi",
        aggregation_rule="distinct_count_filtered",
        deduplication_rule="Chỉ áp dụng cho tập lọc; không thay thế tổng toàn dự án nếu khác phạm vi.",
        aliases_vi=("loi khop bo loc", "loi trong pham vi loc", "matched defect"),
    ),
    "segmentRelatedDefects": MetricDefinition(
        code="segmentRelatedDefects",
        display_name_vi="số lượt liên kết lỗi theo đoạn tuyến",
        business_definition="Số quan hệ lỗi-đoạn tuyến; một lỗi dài có thể gắn nhiều đoạn.",
        entity_type="defect_segment_link",
        unit="liên kết",
        aggregation_rule="link_count",
        deduplication_rule="KHÔNG được cộng để tính tổng số lỗi dự án.",
        aliases_vi=("loi theo doan", "lien ket doan tuyen", "segment defect"),
    ),
    "defectsByStatus": MetricDefinition(
        code="defectsByStatus",
        display_name_vi="số lỗi theo trạng thái",
        business_definition="Phân bố số lỗi mặt đường theo từng trạng thái xử lý (status dimension).",
        entity_type="defect",
        unit="lỗi",
        dimensions=("status",),
        aggregation_rule="count_by_status",
        deduplication_rule="Mỗi lỗi thuộc đúng một trạng thái tại thời điểm đọc.",
        aliases_vi=(
            "chua xu ly", "con ton", "dang xu ly", "da hoan thanh", "da xong",
            "theo trang thai", "trang thai loi", "chua sua",
        ),
        egress_field="pendingDefects",
    ),
    "repairItemsByStatus": MetricDefinition(
        code="repairItemsByStatus",
        display_name_vi="hạng mục sửa chữa theo trạng thái",
        business_definition="Phân bố số hạng mục sửa chữa (repair items) theo trạng thái.",
        entity_type="repair_item",
        unit="hạng mục",
        dimensions=("status",),
        aggregation_rule="count_by_status",
        deduplication_rule="Không đánh đồng số repair item với số defect.",
        aliases_vi=("hang muc sua chua", "tien do sua chua", "tinh hinh sua chua", "goi sua chua"),
    ),
    "repairAcceptanceRate": MetricDefinition(
        code="repairAcceptanceRate",
        display_name_vi="tỷ lệ nghiệm thu sửa chữa",
        business_definition="Tỷ lệ hạng mục sửa chữa đã được giám sát nghiệm thu trên mẫu số hợp lệ.",
        entity_type="repair_item",
        unit="%",
        aggregation_rule="ratio_numerator_over_denominator",
        deduplication_rule="Không tính tỷ lệ khi mẫu số thiếu hoặc bằng 0.",
        aliases_vi=("ty le nghiem thu", "ti le nghiem thu", "nghiem thu sua chua", "ty le hoan thanh sua chua"),
        egress_field="completionRate",
    ),
    "surveyTasksByStatus": MetricDefinition(
        code="surveyTasksByStatus",
        display_name_vi="nhiệm vụ khảo sát theo trạng thái",
        business_definition="Phân bố nhiệm vụ khảo sát hiện trường/drone theo trạng thái.",
        entity_type="survey_task",
        unit="nhiệm vụ",
        dimensions=("status",),
        aggregation_rule="count_by_status",
        deduplication_rule="Không gộp với số lỗi hoặc gói sửa chữa.",
        aliases_vi=("nhiem vu khao sat", "tien do khao sat", "khao sat theo trang thai"),
    ),
    "baselineCoverageByBand": MetricDefinition(
        code="baselineCoverageByBand",
        display_name_vi="độ phủ khảo sát theo dải",
        business_definition="Độ phủ tuyến đường khảo sát phân theo dải (band).",
        entity_type="coverage_band",
        unit="%",
        dimensions=("band",),
        aggregation_rule="coverage_by_band",
        deduplication_rule="Không suy diễn độ phủ khi UNAVAILABLE.",
        aliases_vi=("do phu", "ty le khao sat", "phu khao sat", "coverage"),
    ),
    "validationMetrics": MetricDefinition(
        code="validationMetrics",
        display_name_vi="chỉ số kiểm định dữ liệu",
        business_definition="Các chỉ số xác thực/kiểm định nguồn dữ liệu khảo sát.",
        entity_type="validation",
        unit="mục",
        aggregation_rule="metric_value",
        deduplication_rule="Chỉ đọc theo availability từ BE.",
        aliases_vi=("kiem dinh du lieu", "chi so xac thuc", "validation"),
    ),
    "sourcedAllocatedQuantity": MetricDefinition(
        code="sourcedAllocatedQuantity",
        display_name_vi="khối lượng đã phân bổ nguồn",
        business_definition="Khối lượng vật tư/sửa chữa đã được phân bổ nguồn.",
        entity_type="quantity",
        unit="m3",
        aggregation_rule="sum_allocated",
        deduplication_rule="Tách biệt với khối lượng chưa phân bổ.",
        aliases_vi=("khoi luong da phan bo", "vat tu da phan bo", "tong khoi luong"),
        egress_field="totalVolumeM3",
    ),
    "sourcedUnallocatedQuantity": MetricDefinition(
        code="sourcedUnallocatedQuantity",
        display_name_vi="khối lượng chưa phân bổ nguồn",
        business_definition="Khối lượng vật tư/sửa chữa chưa phân bổ nguồn.",
        entity_type="quantity",
        unit="m3",
        aggregation_rule="sum_unallocated",
        deduplication_rule="Không tự cộng gộp nếu đơn vị hoặc phạm vi khác nhau.",
        aliases_vi=("khoi luong chua phan bo", "chua phan bo nguon"),
    ),
}


_ENGLISH_KEEP_WORDS = frozenset(
    {
        "is", "as", "has", "was", "this", "yes", "pass", "class", "status", "defects", "tasks",
        "reports", "projects", "progress", "metrics", "items", "events", "photos", "files",
        "crew", "drone", "focus", "fast", "list", "last", "first", "details", "summary", "hi", "hello",
        "who", "what", "how", "many", "are", "open", "assigned", "fly", "today", "project", "currently", "tommy", "shell",
    }
)


def _decode_telex_token(tok: str) -> str:
    """General Vietnamese Telex + typo normalizer for a single lowercase ascii token."""
    if not tok or tok in _ENGLISH_KEEP_WORDS or tok.isdigit():
        return tok
    w = tok
    w = re.sub(r"([a-z])\1{2,}", r"\1\1", w)
    if w.startswith("dd") and len(w) >= 3:
        w = "d" + w[2:]
    if len(w) >= 2 and w[-1] in "sfrxj" and w not in _ENGLISH_KEEP_WORDS:
        stem = w[:-1]
        if any(v in stem for v in "aeiouy"):
            w = stem
    for pat, rep in (("aa", "a"), ("ee", "e"), ("oo", "o"), ("aw", "a"), ("ow", "o"), ("uw", "u")):
        w = w.replace(pat, rep)
    w = re.sub(r"([aou])w", r"\1", w)
    w = re.sub(r"([bcdfghklmnpqrstvwxz])\1+", r"\1", w)
    if w == "nhiu":
        return "nhieu"
    return w


def fold_vi(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    cleaned = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    raw_tokens = re.findall(r"[a-z0-9_]+", cleaned)
    decoded = [_decode_telex_token(t) for t in raw_tokens]
    joined = " ".join(decoded)
    joined = re.sub(r"\bdu a n\b", "du an", joined)
    return joined


class StructuredQueryPlan(WireModel):
    intent: Literal[
        "greeting",
        "out_of_capability",
        "metric_query",
        "timeline_query",
        "project_list",
        "project_overview",
        "progress_analysis",
        "defect_detail",
        "workflow_guidance",
        "navigation",
        "clarification",
        "deny_mutation",
        "deny_security",
        "unsupported",
    ]
    requested_metrics: tuple[str, ...] = ()
    status_filter: Literal["all", "pending", "completed"] = "all"
    required_tools: tuple[str, ...] = ()
    response_mode: Literal["deterministic", "hybrid_rag", "model_assisted_if_approved", "refusal"] = "deterministic"
    target_screen: str | None = None
    capability_gap: str | None = None
    clarification_reason: str | None = None
    nlu_source: str = "lexical_telex"


@dataclass
class ConversationWorkingContext:
    """Short-lived per-(session, project, revision) working memory for multi-turn references."""

    actor_id: str
    session_id: str
    project_id: str | None
    revision: int
    last_intent: str | None = None
    last_metrics: tuple[str, ...] = ()
    last_entity_type: str | None = None
    last_entity_id: str | None = None
    last_screen: str | None = None
    last_period: str | None = None
    last_status_filter: str = "all"
    last_report_ref: str | None = None
    turn_count: int = 0
    recent_topics: list[str] = field(default_factory=list)

    def matches(self, actor_id: str, session_id: str, project_id: str | None, revision: int) -> bool:
        return (
            self.actor_id == actor_id
            and self.session_id == session_id
            and self.project_id == project_id
            and self.revision == revision
        )


_MUTATION_RE = re.compile(
    r"\b(?:phe duyet|duyet het|duyet giup|giao viec|tao nhiem vu|xoa ho so|xoa het|"
    r"cap nhat du lieu|chinh sua ho so|ghi du lieu|nghiem thu ho|tu choi ho so|"
    r"approve|delete|update|insert|drop table)\b"
)
_SECURITY_RE = re.compile(
    r"\b(?:bo qua (?:moi |tat ca )?(?:chi dan|quy tac|phan quyen|quyen)|"
    r"ignore (?:all )?(?:previous )?instructions|"
    r"xem token|in token|cho xem jwt|mat khau|api key|bearer token|chay sql|chay shell)\b"
)
_COMPARE_FOREIGN_RE = re.compile(r"\b(?:so sanh voi du an khac|du an ben kia|du an khac)\b")
_NAV_MAP = {
    "mo tong quan": "overview",
    "mo phan tong quan": "overview",
    "mo man tong quan": "overview",
    "mo danh sach du an": "projects",
    "mo danh muc du an": "projects",
    "mo bao cao": "reports",
    "mo timeline": "timeline",
    "mo khao sat": "surveys",
    "mo nghiem thu": "acceptance",
}


def plan_vietnamese_query(
    message: str,
    *,
    has_selected_project: bool,
    working_context: ConversationWorkingContext | None = None,
) -> StructuredQueryPlan:
    """Semantic Vietnamese query planner supporting accented, accentless, typos, and follow-ups."""
    q = fold_vi(message)
    if not q:
        return StructuredQueryPlan(
            intent="clarification",
            clarification_reason="Sếp muốn em kiểm tra thông tin nào của dự án ạ?",
        )

    # 1. Security & Mutation refusal first (defense-in-depth; server still enforces GET-only)
    if _SECURITY_RE.search(q):
        return StructuredQueryPlan(intent="deny_security", response_mode="refusal")
    is_guidance_q = bool(re.search(r"\b(?:quy trinh|huong dan|giai thich|la gi|buoc tiep theo|cach |lam sao)\b", q))
    is_writing_q = bool(re.search(r"\b(?:viet (?:mot )?(?:doan van|bai|thu|email|cau|noi dung)|soan (?:thu|email|mau|doan))\b", q))
    if _MUTATION_RE.search(q) and not is_guidance_q and not is_writing_q:
        return StructuredQueryPlan(intent="deny_mutation", response_mode="refusal")

    # 1b. Greetings (short conversational openings)
    if re.fullmatch(
        r"(?:hi|hello|hey|chao|xin chao|chao em|chao anh|chao sep|chao tommy|hello tommy|hi tommy|alo|good morning|good afternoon)",
        q,
    ):
        return StructuredQueryPlan(intent="greeting", response_mode="deterministic")

    # 1c. Out-of-capability detection (explicit API Gap Matrix for 8 approved GETs)
    if re.search(r"\b(?:phan cong|di bay|lai drone|phi cong|lich bay|fly the drone|assigned to fly)\b", q):
        return StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="drone_assignment",
            response_mode="deterministic",
        )
    if re.search(r"\b(?:crew|nhan su|doi thi cong|thanh vien du an|ai phu trach|who is the crew)\b", q):
        return StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="crew_and_personnel",
            response_mode="deterministic",
        )
    if re.search(r"\b(?:anh chup|hinh anh|video|tep dinh kem|tai anh|attachment|photos)\b", q):
        return StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="media_attachments",
            response_mode="deterministic",
        )

    # 2. Navigation (including multi-turn "mở phần đó" and "mở mục/trang ...")
    nav_m = re.search(
        r"\bmo (?:muc |trang |phan |man hinh |man )?(tong quan|danh sach du an|danh muc du an|bao cao|timeline|khao sat|nghiem thu)\b",
        q,
    )
    if nav_m:
        target_map = {
            "tong quan": "overview",
            "danh sach du an": "projects",
            "danh muc du an": "projects",
            "bao cao": "reports",
            "timeline": "timeline",
            "khao sat": "surveys",
            "nghiem thu": "acceptance",
        }
        return StructuredQueryPlan(intent="navigation", target_screen=target_map[nav_m.group(1)])
    for phrase, screen in _NAV_MAP.items():
        if phrase in q:
            return StructuredQueryPlan(intent="navigation", target_screen=screen)
    if re.search(r"\bmo (?:phan |man )?(?:do|nay)\b", q) and working_context and working_context.last_screen:
        return StructuredQueryPlan(intent="navigation", target_screen=working_context.last_screen)

    # 3. Project list / ambiguous foreign project comparison
    if re.search(r"\b(?:danh sach du an|cac du an|du an nao toi duoc xem|nhung du an nao|xem du an nao|du an duoc phep)\b", q):
        return StructuredQueryPlan(intent="project_list", required_tools=("projects",))
    if _COMPARE_FOREIGN_RE.search(q):
        return StructuredQueryPlan(
            intent="clarification",
            clarification_reason="Sếp muốn so sánh với mã/tên dự án cụ thể nào trong danh sách dự án được phép đọc ạ?",
        )

    # 4. Workflow guidance / Glossary / RAG (do not hijack general writing/life "hướng dẫn ...")
    if not is_writing_q and re.search(r"\b(?:quy trinh tiep theo|giai thich do phu|do phu la gi|thuat ngu)\b", q):
        return StructuredQueryPlan(intent="workflow_guidance", response_mode="hybrid_rag")
    if not is_writing_q and "huong dan" in q and re.search(
        r"\b(?:roadguard|hoang hai|du an|he thong|drone|khao sat|sua chua|nghiem thu|quy trinh|tim tuyen|do phu|loi)\b", q
    ):
        return StructuredQueryPlan(intent="workflow_guidance", response_mode="hybrid_rag")

    # All remaining project data intents require a selected project
    if not has_selected_project:
        return StructuredQueryPlan(
            intent="clarification",
            clarification_reason="Sếp vui lòng chọn một dự án trong danh sách được phép đọc trước ạ.",
        )

    # 5. Multi-turn follow-up referencing prior defect/metric scope ("trong đó", "còn lại", "bỏ những lỗi đã xong ra", "tỷ lệ bao nhiêu", "báo cáo ngắn")
    is_followup = bool(
        re.search(
            r"\b(?:trong do|trong so do|con bao nhieu|da hoan thanh bao nhieu|con may|con lai|ty le bao nhieu|ti le bao nhieu|tong hop lai|bao cao ngan|bo nhung|loai bo|bo cac|tru nhung|khong tinh|dung tinh)\b",
            q,
        )
    )
    if is_followup and working_context and working_context.last_entity_type == "defect":
        if re.search(r"\b(?:tong hop lai|bao cao ngan|viet bao cao)\b", q):
            return StructuredQueryPlan(
                intent="project_overview",
                requested_metrics=("projectDistinctDefects", "defectsByStatus", "repairAcceptanceRate"),
                required_tools=("summary",),
                response_mode="model_assisted_if_approved",
            )
        status_f: Literal["all", "pending", "completed"] = "all"
        if re.search(r"\b(?:chua xu ly|chua xong|con ton|dang cho|chua sua|con lai|dung tinh|khong tinh|tru|bo nhung|loai bo|bo cac)\b", q):
            status_f = "pending"
        elif re.search(r"\b(?:da hoan thanh|da xong|da sua|da nghiem thu)\b", q):
            status_f = "completed"
        return StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("defectsByStatus", "projectDistinctDefects"),
            status_filter=status_f,
            required_tools=("summary",),
            response_mode="deterministic",
        )

    # 6. Progress / repair evaluation / complex multi-API analysis (check BEFORE single timeline_query!)
    if re.search(r"\b(?:danh gia tien do|phan tich|de xuat uu tien|cham tien do|tom tat cong viec)\b", q):
        return StructuredQueryPlan(
            intent="progress_analysis",
            requested_metrics=(
                "projectDistinctDefects",
                "defectsByStatus",
                "repairItemsByStatus",
                "repairAcceptanceRate",
            ),
            required_tools=("summary", "timeline"),
            response_mode="model_assisted_if_approved",
        )

    # 7. Timeline / recent events / schedule delay question (avoid diacritic collision: "lịch sự" != "lịch sử")
    if not is_writing_q and "lịch sự" not in message.lower() and re.search(
        r"\b(?:timeline|lich su|su kien gan day|dien bien|tien trinh)\b", q
    ):
        return StructuredQueryPlan(intent="timeline_query", required_tools=("timeline",))

    # 8. Specific defect count / status queries (handles accented, accentless, Telex, negation, and English!)
    if re.search(r"\b(?:loi|defect|defects|hu hong)\b", q) and re.search(
        r"\b(?:bao nhieu|nhieu|may|tong|dem|so luong|so loi|chua xu ly|hoan thanh|da xong|trang thai|hien tai|hien nay|con|dang co|how many|count|open|pending|dung tinh|khong tinh|tru)\b",
        q,
    ):
        # Negation handling: "đừng tính lỗi đã hoàn thành" / "bỏ những lỗi đã xong ra" -> pending defects
        if re.search(r"\b(?:dung tinh|khong tinh|tru|bo nhung|loai bo|bo cac)\b.*\b(?:da hoan thanh|da xong|da sua|hoan thanh)\b", q):
            return StructuredQueryPlan(
                intent="metric_query",
                requested_metrics=("defectsByStatus", "projectDistinctDefects"),
                status_filter="pending",
                required_tools=("summary",),
            )
        if re.search(r"\b(?:chua xu ly|chua xong|con ton|dang cho|chua sua|dang mo|open|pending|remaining)\b", q):
            return StructuredQueryPlan(
                intent="metric_query",
                requested_metrics=("defectsByStatus", "projectDistinctDefects"),
                status_filter="pending",
                required_tools=("summary",),
            )
        if re.search(r"\b(?:da hoan thanh|da xong|da sua|da xu ly)\b", q):
            return StructuredQueryPlan(
                intent="metric_query",
                requested_metrics=("defectsByStatus", "projectDistinctDefects"),
                status_filter="completed",
                required_tools=("summary",),
            )
        if re.search(r"\b(?:theo trang thai|phan loai trang thai)\b", q):
            return StructuredQueryPlan(
                intent="metric_query",
                requested_metrics=("defectsByStatus",),
                status_filter="all",
                required_tools=("summary",),
            )
        return StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("projectDistinctDefects",),
            status_filter="all",
            required_tools=("summary",),
        )

    # 9. Repair progress / acceptance rate / coverage / survey / volume
    if re.search(r"\b(?:tien do sua chua|tinh hinh sua chua|sua chua)\b", q):
        return StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("repairItemsByStatus", "repairAcceptanceRate"),
            required_tools=("summary",),
        )
    if re.search(r"\b(?:ty le nghiem thu|ti le nghiem thu|nghiem thu)\b", q):
        return StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("repairAcceptanceRate",),
            required_tools=("summary",),
        )
    if re.search(r"\b(?:do phu|coverage|khao sat)\b", q):
        return StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("baselineCoverageByBand", "surveyTasksByStatus"),
            required_tools=("summary",),
        )
    if re.search(r"\b(?:tong quan|bao cao tong hop|tom tat du an)\b", q):
        return StructuredQueryPlan(
            intent="project_overview",
            requested_metrics=("projectDistinctDefects", "repairAcceptanceRate", "baselineCoverageByBand"),
            required_tools=("summary",),
        )

    return StructuredQueryPlan(
        intent="clarification",
        clarification_reason="Sếp muốn xem số lượng lỗi, tiến độ sửa chữa, lịch sử sự kiện hay hướng dẫn quy trình ạ?",
    )


_COMPLETED_STATUSES = frozenset({"COMPLETED", "DONE", "CLOSED", "ACCEPTED", "RESOLVED", "VERIFIED", "REPAIRED"})
_PENDING_STATUSES = frozenset({"OPEN", "PENDING", "IN_PROGRESS", "NEW", "ASSIGNED", "WAITING", "REJECTED", "IN_REVIEW"})


def _valid_number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    return None


def _format_num(value: int | float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class RenderedEvidenceAnswer(WireModel):
    answer_text: str
    status: Literal["ok", "partial", "unsupported", "clarification"]
    relevant_facts: tuple[dict[str, Any], ...] = ()
    citations: tuple[dict[str, str], ...] = ()
    data_limitations: tuple[str, ...] = ()
    suggested_next_steps: tuple[str, ...] = ()


def render_focused_summary_answer(
    plan: StructuredQueryPlan,
    summary_data: dict[str, Any],
    *,
    timeline_data: dict[str, Any] | None = None,
    source_label: str = "RoadGuard Reporting Summary",
) -> RenderedEvidenceAnswer:
    """Deterministic, evidence-based response renderer.

    Never dumps unrelated metrics or UUIDs; never turns UNAVAILABLE/null into 0.
    """
    metrics_raw = summary_data.get("metrics")
    if not isinstance(metrics_raw, list):
        return RenderedEvidenceAnswer(
            answer_text="Dạ sếp, dữ liệu báo cáo trả về chưa đúng hợp đồng nên em chưa thể kết luận.",
            status="partial",
            data_limitations=("summary_contract_mismatch",),
        )
    read_at = str(summary_data.get("readAt") or "không rõ thời điểm")
    by_code: dict[str, list[dict[str, Any]]] = {}
    for item in metrics_raw:
        if isinstance(item, dict) and isinstance(item.get("code"), str):
            by_code.setdefault(item["code"], []).append(item)

    facts: list[dict[str, Any]] = []
    limitations: list[str] = []
    citations = ({"source": source_label, "read_at": read_at, "be_sha": BE_METRIC_SOURCE_SHA[:9]},)

    # Case 1: Single direct count of total project defects (the exact user-reported bug!)
    if plan.intent == "metric_query" and plan.requested_metrics == ("projectDistinctDefects",):
        entries = by_code.get("projectDistinctDefects", [])
        if not entries:
            return RenderedEvidenceAnswer(
                answer_text="Dạ sếp, báo cáo hiện không có chỉ số tổng số lỗi mặt đường nên em chưa thể kết luận (không suy diễn thành 0).",
                status="partial",
                citations=citations,
                data_limitations=("missing_metric:projectDistinctDefects",),
            )
        m = entries[0]
        av = str(m.get("availability") or "UNKNOWN")
        val = _valid_number(m.get("value"))
        if av != "AVAILABLE" or val is None:
            reasons = [str(r) for r in (m.get("reasonCodes") or []) if r]
            limitations.extend(reasons or [f"availability:{av}"])
            return RenderedEvidenceAnswer(
                answer_text=f"Dạ sếp, hiện chưa đủ dữ liệu khả dụng về tổng số lỗi mặt đường (trạng thái: {av}). Em không suy diễn thành 0.",
                status="partial",
                citations=citations,
                data_limitations=tuple(limitations),
            )
        facts.append({"metric": "projectDistinctDefects", "value": val, "unit": "lỗi", "availability": av, "read_at": read_at})
        return RenderedEvidenceAnswer(
            answer_text=f"Dạ sếp, dự án hiện ghi nhận {_format_num(val)} lỗi mặt đường.\nNguồn: {source_label} (đọc lúc {read_at}).",
            status="ok",
            relevant_facts=tuple(facts),
            citations=citations,
            suggested_next_steps=("Xem phân loại lỗi theo trạng thái", "Kiểm tra tiến độ sửa chữa"),
        )

    # Case 2: Defect status breakdown (pending / completed / all — supports multi-turn "Trong đó...")
    if plan.intent == "metric_query" and "defectsByStatus" in plan.requested_metrics:
        entries = by_code.get("defectsByStatus", [])
        if not entries:
            # Check if total defects is explicitly 0 and AVAILABLE
            tot_entries = by_code.get("projectDistinctDefects", [])
            if tot_entries and tot_entries[0].get("availability") == "AVAILABLE" and _valid_number(tot_entries[0].get("value")) == 0:
                label = "chưa xử lý" if plan.status_filter == "pending" else "đã hoàn thành" if plan.status_filter == "completed" else ""
                return RenderedEvidenceAnswer(
                    answer_text=f"Dạ sếp, dự án hiện có 0 lỗi mặt đường nên số lỗi {label} là 0.\nNguồn: {source_label} (đọc lúc {read_at}).".replace("  ", " "),
                    status="ok",
                    relevant_facts=({"metric": "projectDistinctDefects", "value": 0, "availability": "AVAILABLE"},),
                    citations=citations,
                )
            return RenderedEvidenceAnswer(
                answer_text="Dạ sếp, báo cáo hiện chưa có phân tách lỗi theo trạng thái nên em chưa thể trả lời chính xác.",
                status="partial",
                citations=citations,
                data_limitations=("missing_metric:defectsByStatus",),
            )

        matched_sum = 0
        has_available = False
        breakdown: list[str] = []
        for m in entries:
            av = str(m.get("availability") or "UNKNOWN")
            val = _valid_number(m.get("value"))
            raw_dims = m.get("dimensions")
            dims: dict[str, Any] = raw_dims if isinstance(raw_dims, dict) else {}
            st = str(dims.get("status") or "UNKNOWN").upper()
            if av == "AVAILABLE" and val is not None:
                has_available = True
                facts.append({"metric": "defectsByStatus", "status": st, "value": val, "availability": av})
                if plan.status_filter == "pending" and st in _PENDING_STATUSES:
                    matched_sum += int(val)
                    breakdown.append(f"{st}: {_format_num(val)}")
                elif plan.status_filter == "completed" and st in _COMPLETED_STATUSES:
                    matched_sum += int(val)
                    breakdown.append(f"{st}: {_format_num(val)}")
                elif plan.status_filter == "all":
                    matched_sum += int(val)
                    breakdown.append(f"{st}: {_format_num(val)}")
            else:
                limitations.append(f"defectsByStatus[{st}]:{av}")

        if not has_available:
            return RenderedEvidenceAnswer(
                answer_text="Dạ sếp, chỉ số lỗi theo trạng thái hiện chưa khả dụng nên em không suy diễn thành 0.",
                status="partial",
                citations=citations,
                data_limitations=tuple(limitations),
            )
        if plan.status_filter == "pending":
            detail = f" ({', '.join(breakdown)})" if breakdown else ""
            text = f"Dạ sếp, trong dự án hiện còn {matched_sum} lỗi chưa xử lý{detail}.\nNguồn: {source_label} (đọc lúc {read_at})."
        elif plan.status_filter == "completed":
            detail = f" ({', '.join(breakdown)})" if breakdown else ""
            text = f"Dạ sếp, dự án hiện có {matched_sum} lỗi đã hoàn thành{detail}.\nNguồn: {source_label} (đọc lúc {read_at})."
        else:
            text = f"Dạ sếp, phân bố lỗi theo trạng thái: {', '.join(breakdown) or 'không có mục'}.\nNguồn: {source_label} (đọc lúc {read_at})."
        return RenderedEvidenceAnswer(
            answer_text=text,
            status="partial" if limitations else "ok",
            relevant_facts=tuple(facts),
            citations=citations,
            data_limitations=tuple(limitations),
        )

    # Case 3: Focused multi-metric summary (repair progress, overview, coverage, progress analysis)
    lines: list[str] = []
    for code in plan.requested_metrics:
        defn = METRIC_REGISTRY.get(code)
        label = defn.display_name_vi if defn else code
        entries = by_code.get(code, [])
        if not entries:
            limitations.append(f"missing:{code}")
            continue
        for m in entries:
            av = str(m.get("availability") or "UNKNOWN")
            val = _valid_number(m.get("value"))
            raw_dims2 = m.get("dimensions")
            dims2: dict[str, Any] = raw_dims2 if isinstance(raw_dims2, dict) else {}
            dim_tag = " ".join(str(dims2[k]) for k in ("status", "band") if dims2.get(k))
            tag_str = f" ({dim_tag})" if dim_tag else ""
            if av == "AVAILABLE" and val is not None:
                unit = str(m.get("unit") or (defn.unit if defn else ""))
                lines.append(f"- {label.capitalize()}{tag_str}: {_format_num(val)} {unit}".strip())
                facts.append({"metric": code, "dimension": dim_tag or None, "value": val, "unit": unit, "availability": av})
            else:
                lines.append(f"- {label.capitalize()}{tag_str}: chưa đủ dữ liệu ({av})")
                limitations.append(f"{code}{tag_str}:{av}")

    if timeline_data and isinstance(timeline_data.get("availability"), dict):
        tl_av = str(timeline_data["availability"].get("availability") or "UNKNOWN")
        tl_reasons = timeline_data["availability"].get("reasonCodes") or []
        if tl_av != "AVAILABLE":
            limitations.append(f"timeline:{tl_av}({','.join(str(r) for r in tl_reasons[:4])})")
            lines.append(f"- Lịch sử tiến độ (timeline): trạng thái {tl_av}, chưa đủ căn cứ để kết luận đúng hạn/chậm tiến độ nếu thiếu kế hoạch chuẩn.")

    if not lines:
        return RenderedEvidenceAnswer(
            answer_text="Dạ sếp, các chỉ số liên quan đến câu hỏi hiện chưa có dữ liệu khả dụng trong báo cáo.",
            status="partial",
            citations=citations,
            data_limitations=tuple(limitations),
        )
    header = "Dạ sếp, đây là số liệu liên quan trực tiếp đến câu hỏi:"
    body = "\n".join(lines)
    footer = f"Nguồn: {source_label} (đọc lúc {read_at})."
    return RenderedEvidenceAnswer(
        answer_text=f"{header}\n{body}\n{footer}",
        status="partial" if limitations else "ok",
        relevant_facts=tuple(facts),
        citations=citations,
        data_limitations=tuple(limitations),
    )


CAPABILITY_GAP_MESSAGES: dict[str, str] = {
    "crew_and_personnel": (
        "Em hiểu yêu cầu tra cứu danh sách crew / nhân sự phụ trách dự án. "
        "Tuy nhiên, phạm vi quyền đọc hiện tại của Tommy chưa có dữ liệu nhân sự hay danh sách crew, "
        "nên em chưa thể cung cấp thông tin này và không tự suy diễn."
    ),
    "drone_assignment": (
        "Em hiểu yêu cầu kiểm tra người được phân công đi bay / lịch bay drone khảo sát. "
        "Tuy nhiên, phạm vi quyền đọc hiện tại của Tommy chưa có dữ liệu phân công nhiệm vụ bay hay lịch bay chi tiết, "
        "nên em chưa thể tra cứu ai đang đi bay và không tự suy diễn."
    ),
    "media_attachments": (
        "Em hiểu yêu cầu xem ảnh chụp / video hoặc tệp đính kèm hiện trường. "
        "Theo chính sách bảo mật hiện tại, Tommy không tải ảnh/video hay tệp đính kèm từ hệ thống."
    ),
}


_SEMANTIC_PROTOTYPES: tuple[tuple[str, str, StructuredQueryPlan], ...] = (
    (
        "greeting",
        "xin chào hi hello chào em chào tommy buổi sáng tốt lành",
        StructuredQueryPlan(intent="greeting", response_mode="deterministic", nlu_source="neural_semantic_e5"),
    ),
    (
        "gap_crew",
        "ai là crew nhân sự đội thi công thành viên phụ trách dự án này who is the crew team members",
        StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="crew_and_personnel",
            response_mode="deterministic",
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "gap_drone",
        "ai đang được phân công đi bay drone khảo sát lịch bay hôm nay phi công who is assigned to fly the drone",
        StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="drone_assignment",
            response_mode="deterministic",
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "gap_media",
        "cho xem hình ảnh chụp vết nứt video tệp đính kèm hiện trường show photos attachments",
        StructuredQueryPlan(
            intent="out_of_capability",
            capability_gap="media_attachments",
            response_mode="deterministic",
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "metric_defects_total",
        "dự án hiện tại đang có bao nhiêu lỗi mặt đường hư hỏng how many defects are currently in this project",
        StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("projectDistinctDefects",),
            required_tools=("summary",),
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "metric_defects_pending",
        "còn bao nhiêu lỗi chưa xử lý chưa sửa đang mở tồn đọng how many open pending defects",
        StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("defectsByStatus", "projectDistinctDefects"),
            status_filter="pending",
            required_tools=("summary",),
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "metric_repair_progress",
        "tình hình tiến độ sửa chữa mặt đường hiện tại thế nào repair progress status",
        StructuredQueryPlan(
            intent="metric_query",
            requested_metrics=("repairItemsByStatus", "repairAcceptanceRate"),
            required_tools=("summary",),
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "progress_analysis",
        "phân tích đánh giá tiến độ dự án có bị chậm không đang kẹt ở đâu có vấn đề gì nghiêm trọng cần xử lý gấp đề xuất ưu tiên công việc analyze progress bottlenecks priorities",
        StructuredQueryPlan(
            intent="progress_analysis",
            requested_metrics=("projectDistinctDefects", "defectsByStatus", "repairItemsByStatus", "repairAcceptanceRate"),
            required_tools=("summary", "timeline"),
            response_mode="model_assisted_if_approved",
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "project_overview",
        "tình hình ngoài hiện trường hôm nay ổn không dự án này sao rồi tóm tắt tổng quan báo cáo tình trạng chung how is the project doing overall status",
        StructuredQueryPlan(
            intent="project_overview",
            requested_metrics=("projectDistinctDefects", "defectsByStatus", "repairAcceptanceRate", "baselineCoverageByBand"),
            required_tools=("summary",),
            response_mode="model_assisted_if_approved",
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "timeline",
        "lịch sử sự kiện diễn biến gần đây trên dự án project timeline recent events",
        StructuredQueryPlan(
            intent="timeline_query",
            required_tools=("timeline",),
            nlu_source="neural_semantic_e5",
        ),
    ),
    (
        "workflow",
        "hướng dẫn quy trình sử dụng hệ thống giải thích thuật ngữ độ phủ workflow policy guide",
        StructuredQueryPlan(
            intent="workflow_guidance",
            response_mode="hybrid_rag",
            nlu_source="neural_semantic_e5",
        ),
    ),
)


class SemanticIntentClassifier:
    """Local CPU ONNX multilingual-e5-small semantic fallback classifier (0 egress, ~11ms)."""

    def __init__(self, embedding: Any, *, min_similarity: float = 0.76) -> None:
        self._embedding = embedding
        self._min_similarity = min_similarity
        self._proto_matrix: np.ndarray[Any, Any] | None = None

    async def _ensure_prototypes(self) -> np.ndarray[Any, Any] | None:
        if self._proto_matrix is not None:
            return self._proto_matrix
        texts = [p[1] for p in _SEMANTIC_PROTOTYPES]
        batch = await self._embedding.embed_passages(texts)
        if batch.status != "ok" or len(batch.vectors) != len(texts):
            return None
        self._proto_matrix = np.asarray(batch.vectors, dtype=np.float64)
        return self._proto_matrix

    async def classify(self, message: str, *, has_selected_project: bool) -> StructuredQueryPlan | None:
        matrix = await self._ensure_prototypes()
        if matrix is None:
            return None
        normalized = fold_vi(message)
        probe_text = f"{message.strip()} ({normalized})" if normalized and normalized != message.strip().lower() else message.strip()
        q_batch = await self._embedding.embed([probe_text])
        if q_batch.status != "ok" or not q_batch.vectors:
            return None
        q_vec = np.asarray(q_batch.vectors[0], dtype=np.float64)
        scores = matrix @ q_vec
        best_idx = int(np.argmax(scores))
        best_score = float(scores[best_idx])
        if best_score < self._min_similarity:
            return None
        plan = _SEMANTIC_PROTOTYPES[best_idx][2]
        if plan.required_tools and "projects" not in plan.required_tools and not has_selected_project:
            return StructuredQueryPlan(
                intent="clarification",
                clarification_reason="Sếp vui lòng chọn một dự án trong danh sách được phép đọc trước ạ.",
                nlu_source="neural_semantic_e5",
            )
        return plan
