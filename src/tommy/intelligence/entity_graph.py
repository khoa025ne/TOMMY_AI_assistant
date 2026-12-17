"""RoadGuard Business Entity Relationship Graph & Semantic Tool Capability Profiles.

Derived from actual RoadGuard OpenAPI contract & full_tool_catalog.json.
Provides structured semantic metadata for every catalog GET tool so Tommy never
blindly executes an unrelated API (e.g., eligible members or project list for a
mobile video/image upload question).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from tommy.contracts.common import Role
from tommy.tools.semantic_tool_catalog import CatalogToolSpec, FullToolCatalog

EntityKind = Literal[
    "project",
    "project_member",
    "eligible_member",
    "user_directory",
    "survey_plan",
    "survey_task",
    "drone_mission",
    "dataset",
    "media_file",
    "upload_authority",
    "ai_detection",
    "defect",
    "repair_package",
    "repair_item",
    "repair_evidence",
    "acceptance",
    "report_summary",
    "timeline",
    "geometry",
    "offline_sync",
    "notification",
    "other",
]

AggregationKind = Literal["none", "list_items", "project_summary_metrics", "single_entity_detail"]


@dataclass(frozen=True, slots=True)
class EntityNode:
    entity: EntityKind
    identifier_field: str
    parent_entities: tuple[EntityKind, ...]
    child_entities: tuple[EntityKind, ...]
    business_meaning_vi: str
    distinct_from: tuple[str, ...] = ()


ROADGUARD_ENTITY_GRAPH: dict[EntityKind, EntityNode] = {
    "project": EntityNode(
        entity="project",
        identifier_field="projectId",
        parent_entities=(),
        child_entities=("project_member", "survey_plan", "survey_task", "drone_mission", "defect", "repair_package", "report_summary", "timeline"),
        business_meaning_vi="Dự án bảo hành/sửa chữa đường bộ thuộc phạm vi được phân quyền.",
        distinct_from=("project_member", "media_file", "defect"),
    ),
    "project_member": EntityNode(
        entity="project_member",
        identifier_field="userId",
        parent_entities=("project",),
        child_entities=("survey_task", "drone_mission"),
        business_meaning_vi="Nhân sự đã tham gia vào dự án với vai trò cụ thể (PM, SUP, OP, CREW).",
        distinct_from=("eligible_member", "upload_authority", "actual_uploader"),
    ),
    "eligible_member": EntityNode(
        entity="eligible_member",
        identifier_field="userId",
        parent_entities=("project",),
        child_entities=(),
        business_meaning_vi="Ứng viên nhân sự đủ điều kiện để bổ sung vào dự án (CHƯA phải người đã tham gia hoặc người được phân công bay/nộp video).",
        distinct_from=("project_member", "assigned_operator", "upload_authority", "actual_uploader"),
    ),
    "survey_plan": EntityNode(
        entity="survey_plan",
        identifier_field="surveyPlanId",
        parent_entities=("project",),
        child_entities=("survey_task",),
        business_meaning_vi="Kế hoạch bay khảo sát của dự án.",
    ),
    "survey_task": EntityNode(
        entity="survey_task",
        identifier_field="taskId",
        parent_entities=("project", "survey_plan"),
        child_entities=("dataset", "drone_mission"),
        business_meaning_vi="Nhiệm vụ bay khảo sát cụ thể gắn phi công Drone (Operator) và có thể sinh ra dataset.",
        distinct_from=("dataset", "media_file", "eligible_member"),
    ),
    "drone_mission": EntityNode(
        entity="drone_mission",
        identifier_field="missionId",
        parent_entities=("project", "survey_task"),
        child_entities=("dataset",),
        business_meaning_vi="Chuyến bay Drone thực tế thuộc dự án.",
    ),
    "dataset": EntityNode(
        entity="dataset",
        identifier_field="datasetId",
        parent_entities=("survey_task", "drone_mission"),
        child_entities=("media_file", "ai_detection"),
        business_meaning_vi="Bộ dữ liệu khảo sát gắn với một survey task; 1 dataset không đồng nghĩa với 1 ảnh hay 1 video đơn lẻ.",
        distinct_from=("media_file", "survey_task", "submission"),
    ),
    "media_file": EntityNode(
        entity="media_file",
        identifier_field="fileId",
        parent_entities=("dataset", "repair_evidence"),
        child_entities=(),
        business_meaning_vi="Tệp hình ảnh hoặc video riêng lẻ (phân biệt nguồn Mobile vs Web, trạng thái upload hoàn thành vs lỗi).",
        distinct_from=("dataset", "survey_task", "eligible_member", "project"),
    ),
    "upload_authority": EntityNode(
        entity="upload_authority",
        identifier_field="userId",
        parent_entities=("project", "survey_task"),
        child_entities=(),
        business_meaning_vi="Người có quyền hoặc đang được phân công nộp video/dữ liệu bay (thường là Operator được gán nhiệm vụ bay hoặc thành viên có quyền tải lên theo chính sách BE).",
        distinct_from=("eligible_member", "project", "actual_uploader"),
    ),
    "ai_detection": EntityNode(
        entity="ai_detection",
        identifier_field="candidateId",
        parent_entities=("dataset",),
        child_entities=("defect",),
        business_meaning_vi="Phát hiện sơ bộ của AI (chưa phải hư hỏng đã được PM xác minh).",
        distinct_from=("defect",),
    ),
    "defect": EntityNode(
        entity="defect",
        identifier_field="defectId",
        parent_entities=("project", "ai_detection"),
        child_entities=("repair_item",),
        business_meaning_vi="Hư hỏng mặt đường đã được xác minh trong dự án.",
        distinct_from=("ai_detection", "repair_item"),
    ),
    "repair_package": EntityNode(
        entity="repair_package",
        identifier_field="packageId",
        parent_entities=("project",),
        child_entities=("repair_item", "acceptance"),
        business_meaning_vi="Đợt/gói sửa chữa gom nhiều hạng mục; trạng thái gói không thay thế kết quả từng hạng mục.",
        distinct_from=("repair_item",),
    ),
    "repair_item": EntityNode(
        entity="repair_item",
        identifier_field="itemId",
        parent_entities=("repair_package", "defect"),
        child_entities=("repair_evidence", "acceptance"),
        business_meaning_vi="Từng hạng mục sửa chữa cụ thể trong gói.",
    ),
    "repair_evidence": EntityNode(
        entity="repair_evidence",
        identifier_field="fileId",
        parent_entities=("repair_item",),
        child_entities=(),
        business_meaning_vi="Ảnh/chứng cứ hiện trường của nhiệm vụ sửa chữa hoặc kiểm tra hiện trường.",
    ),
    "acceptance": EntityNode(
        entity="acceptance",
        identifier_field="packageId",
        parent_entities=("repair_package", "repair_item"),
        child_entities=(),
        business_meaning_vi="Trạng thái nghiệm thu và tỷ lệ đạt nghiệm thu.",
    ),
    "report_summary": EntityNode(
        entity="report_summary",
        identifier_field="projectId",
        parent_entities=("project",),
        child_entities=(),
        business_meaning_vi="Báo cáo tổng hợp chỉ số KPI đã xác minh theo dự án (số lỗi, trạng thái lỗi, hạng mục sửa chữa, tỷ lệ nghiệm thu, độ phủ).",
    ),
    "timeline": EntityNode(
        entity="timeline",
        identifier_field="eventId",
        parent_entities=("project",),
        child_entities=(),
        business_meaning_vi="Dòng thời gian sự kiện nghiệp vụ của dự án.",
    ),
}


@dataclass(frozen=True, slots=True)
class ToolCapabilityProfile:
    tool_id: str
    target_entity: EntityKind
    required_inputs: tuple[str, ...]
    output_fields: tuple[str, ...]
    capabilities: frozenset[str]
    aggregation_capability: AggregationKind
    supports_mobile_filter: bool = False
    supports_media_type_filter: bool = False
    business_semantics_vi: str = ""


def build_tool_capability_profile(spec: CatalogToolSpec) -> ToolCapabilityProfile:
    """Derive strict semantic capability metadata for a catalog GET tool from its contract path & metadata."""
    tid = spec.tool_id
    rp = spec.rel_path.lower()
    req_inputs: list[str] = []
    if spec.requires_project_scope or "{projectid}" in rp or "{p}" in rp:
        req_inputs.append("projectId")
    for param in ("{taskid}", "{datasetid}", "{fileid}", "{caseid}", "{packageid}", "{itemid}", "{missionid}", "{userid}", "{id}"):
        if param in rp:
            req_inputs.append(param.strip("{}"))

    if tid in {"projects", "overviews"} or rp in {"/projects", "/projects/overviews"}:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="project",
            required_inputs=tuple(req_inputs),
            output_fields=("projectId", "name", "status"),
            capabilities=frozenset({"project_list", "project_overview"}),
            aggregation_capability="list_items",
            business_semantics_vi="Danh sách các dự án mà người dùng được phép đọc.",
        )
    if tid == "summary" or "/reports/summary" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="report_summary",
            required_inputs=tuple(req_inputs),
            output_fields=("projectDistinctDefects", "defectsByStatus", "repairItemsByStatus", "repairAcceptanceRate", "surveyTasksByStatus", "baselineCoverageByBand"),
            capabilities=frozenset({"defect_count", "defect_status", "repair_progress", "acceptance_rate", "survey_task_summary", "coverage_summary", "project_overview"}),
            aggregation_capability="project_summary_metrics",
            business_semantics_vi="Chỉ số tổng hợp đã xác minh của dự án (KHÔNG chứa số lượng ảnh/video tải lên từ Mobile hay tên người nộp video).",
        )
    if tid == "timeline" or "/reports/timeline" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="timeline",
            required_inputs=tuple(req_inputs),
            output_fields=("eventType", "occurredAt", "summary"),
            capabilities=frozenset({"timeline_events", "recent_activity"}),
            aggregation_capability="list_items",
            business_semantics_vi="Lịch sử sự kiện gần đây của dự án.",
        )
    if tid in {"defects", "defect"} or "/defects" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="defect",
            required_inputs=tuple(req_inputs),
            output_fields=("defectId", "title", "status", "severity", "dueDate"),
            capabilities=frozenset({"defect_list", "defect_detail", "overdue_defects"}),
            aggregation_capability="single_entity_detail" if "{d}" in rp or "{defectid}" in rp else "list_items",
            business_semantics_vi="Danh sách hoặc chi tiết hư hỏng mặt đường đã xác minh.",
        )
    if "/members/eligible" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="eligible_member",
            required_inputs=tuple(req_inputs),
            output_fields=("userId", "displayName", "role"),
            capabilities=frozenset({"eligible_member_candidates"}),
            aggregation_capability="list_items",
            business_semantics_vi="Danh sách nhân sự đủ điều kiện để bổ sung thêm vào dự án (KHÔNG phải người đang nắm quyền nộp video hay số liệu ảnh/video).",
        )
    if "/members" in rp or "/member-contacts" in rp or "/primary-project-manager" in rp or "/task-assignees" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="project_member",
            required_inputs=tuple(req_inputs),
            output_fields=("userId", "displayName", "role", "status"),
            capabilities=frozenset({"project_members", "personnel_roles"}),
            aggregation_capability="list_items",
            business_semantics_vi="Thành viên đã tham gia dự án và vai trò (PM/SUP/OP/CREW).",
        )
    if "/survey-tasks" in rp and "/datasets" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="dataset",
            required_inputs=tuple(req_inputs),
            output_fields=("datasetId", "status", "uploadedAt"),
            capabilities=frozenset({"task_datasets"}),
            aggregation_capability="list_items",
            supports_mobile_filter=False,
            supports_media_type_filter=False,
            business_semantics_vi="Danh sách dataset thuộc 1 nhiệm vụ khảo sát cụ thể (cần taskId; không tách trực tiếp ảnh vs video hay nguồn Mobile).",
        )
    if "/survey-tasks" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="survey_task",
            required_inputs=tuple(req_inputs),
            output_fields=("taskId", "assignedOperator", "status"),
            capabilities=frozenset({"survey_tasks", "drone_assignment", "upload_authority"}),
            aggregation_capability="list_items",
            business_semantics_vi="Danh sách nhiệm vụ bay khảo sát và phi công được phân công.",
        )
    if "/survey-plans" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="survey_plan",
            required_inputs=tuple(req_inputs),
            output_fields=("planId", "status"),
            capabilities=frozenset({"survey_plans"}),
            aggregation_capability="list_items",
            business_semantics_vi="Kế hoạch bay khảo sát của dự án.",
        )
    if "/drone-missions" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="drone_mission",
            required_inputs=tuple(req_inputs),
            output_fields=("missionId", "status"),
            capabilities=frozenset({"drone_missions"}),
            aggregation_capability="list_items",
            business_semantics_vi="Danh sách chuyến bay Drone của dự án.",
        )
    if "/datasets" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="dataset",
            required_inputs=tuple(req_inputs),
            output_fields=("datasetId", "coverage", "status"),
            capabilities=frozenset({"dataset_detail", "dataset_coverage"}),
            aggregation_capability="single_entity_detail",
            business_semantics_vi="Chi tiết hoặc độ phủ của 1 dataset cụ thể (cần datasetId).",
        )
    if "/evidence" in rp or "/files/" in rp or "/uploads/" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="media_file",
            required_inputs=tuple(req_inputs),
            output_fields=("fileId", "contentType"),
            capabilities=frozenset({"single_media_file"}),
            aggregation_capability="single_entity_detail",
            business_semantics_vi="Truy xuất 1 tệp chứng cứ/media đơn lẻ (cần fileId/evidenceId, không hỗ trợ đếm tổng theo dự án).",
        )
    if "/repair-packages" in rp or tid == "eligibility":
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="repair_package",
            required_inputs=tuple(req_inputs),
            output_fields=("packageId", "status"),
            capabilities=frozenset({"repair_packages", "repair_eligibility"}),
            aggregation_capability="list_items",
            business_semantics_vi="Thông tin đợt/gói sửa chữa và điều kiện gom đợt.",
        )
    if "/crew-tasks" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="repair_item",
            required_inputs=tuple(req_inputs),
            output_fields=("taskId", "status"),
            capabilities=frozenset({"crew_tasks"}),
            aggregation_capability="list_items",
            business_semantics_vi="Nhiệm vụ thi công ngoài hiện trường của đội sửa chữa.",
        )
    if "/ai-candidates" in rp or "/verification" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="ai_detection",
            required_inputs=tuple(req_inputs),
            output_fields=("candidateId", "status"),
            capabilities=frozenset({"ai_detections"}),
            aggregation_capability="list_items",
            business_semantics_vi="Các phát hiện sơ bộ từ AI chờ PM thẩm định.",
        )
    if "/users" in rp:
        return ToolCapabilityProfile(
            tool_id=tid,
            target_entity="user_directory",
            required_inputs=tuple(req_inputs),
            output_fields=("userId", "role"),
            capabilities=frozenset({"user_directory"}),
            aggregation_capability="list_items",
            business_semantics_vi="Danh bạ tài khoản hệ thống.",
        )
    return ToolCapabilityProfile(
        tool_id=tid,
        target_entity="other",
        required_inputs=tuple(req_inputs),
        output_fields=(),
        capabilities=frozenset({spec.batch_group}),
        aggregation_capability="list_items",
        business_semantics_vi=spec.summary or f"API {spec.rel_path}",
    )


def classify_catalog_permissions(
    catalog: FullToolCatalog,
    *,
    role: Role,
    has_project: bool = True,
) -> dict[str, Any]:
    """Classify all 125 tools into the 6 required governance states (Section 7)."""
    core_approved_ids = frozenset({"projects", "overviews", "summary", "items", "timeline", "defects", "defect", "eligibility"})
    discovered = [t for t in catalog.tools if not t.roles]
    verified = [t for t in catalog.tools if t.roles and t.tool_id not in core_approved_ids]
    approved = [t for t in catalog.tools if t.tool_id in core_approved_ids]
    enabled = [t for t in catalog.tools if t.enabled]
    executable = [
        t for t in catalog.tools
        if catalog.can_execute(t.tool_id, role=role, has_project=has_project)[0]
    ]
    live_verified = [t for t in catalog.tools if t.lifecycle_status == "LIVE_TESTED"]
    return {
        "role": role.value,
        "total_catalog_gets": len(catalog.tools),
        "DISCOVERED_UNVERIFIED_ROLES": len(discovered),
        "VERIFIED_WITH_ROLES_PENDING_OWNER_APPROVAL": len(verified),
        "APPROVED_CORE": len(approved),
        "ENABLED_IN_CATALOG_JSON": len(enabled),
        "EXECUTABLE_FOR_CURRENT_ACTOR": len(executable),
        "LIVE_VERIFIED": len(live_verified),
        "executable_tool_ids": [t.tool_id for t in executable],
    }
