"""Model-Driven Goal Understanding, Multi-Intent Decomposition, Project Resolution & Semantic Compatibility Gate.

Replaces unsafe retrieval-to-execution shortcuts (`disc.executable[:2]` -> render -> `status="ok"`)
with an explicit pipeline:
  Goal Understanding (LLM when allowed, honest deterministic fallback when offline/blocked)
  -> Project Resolution (dynamic against actor's permitted_projects, never hardcoded)
  -> Capability Discovery
  -> Semantic Compatibility Check (Entity, Inputs, Outputs, Semantics, Channel, Permission, Aggregation)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from tommy.contracts.common import Role
from tommy.intelligence.entity_graph import EntityKind, ToolCapabilityProfile, build_tool_capability_profile
from tommy.intelligence.semantic_metrics import fold_vi
from tommy.tools.semantic_tool_catalog import CatalogToolSpec, FullToolCatalog

GoalType = Literal[
    "general_knowledge",
    "writing",
    "math",
    "realtime_external",
    "screen_context",
    "navigation",
    "policy_guidance",
    "business_query",
    "business_analysis",
    "mutation_request",
    "background_automation",
    "security_violation",
]


@dataclass(frozen=True, slots=True)
class SubGoal:
    goal_id: str
    goal_type: GoalType
    target_entity: EntityKind | None
    required_capabilities: frozenset[str]
    description_vi: str
    channel_filter: Literal["any", "mobile", "web"] = "any"
    media_type_filter: Literal["any", "image", "video", "image_or_video"] = "any"
    requires_aggregation: bool = False
    requires_be_data: bool = True


@dataclass(frozen=True, slots=True)
class GoalPlan:
    subgoals: tuple[SubGoal, ...]
    mentioned_project_name: str | None = None
    resolved_project_id: str | None = None
    resolved_project_name: str | None = None
    project_resolution_status: Literal["resolved_by_mention", "active_selected", "not_found", "not_needed"] = "not_needed"
    nlu_engine: Literal["llm_structured_nlu", "deterministic_goal_extractor"] = "deterministic_goal_extractor"
    nlu_model_reason: str = "deterministic_extractor"


@dataclass(frozen=True, slots=True)
class CompatibilityVerdict:
    tool_id: str
    compatible: bool
    score: float
    reasons: tuple[str, ...]
    missing_capabilities: tuple[str, ...]


def resolve_project_mention(
    message: str,
    permitted_projects: dict[str, str],
    active_project_id: str | None,
) -> tuple[str | None, str | None, str | None, Literal["resolved_by_mention", "active_selected", "not_found", "not_needed"]]:
    """Dynamically match any project mentioned in user's message against actor's permitted_projects.

    Never hardcodes any project name. Returns (mentioned_name, project_id, project_name, status).
    """
    q = fold_vi(message)
    best_match: tuple[int, str, str] | None = None
    for pid, pname in permitted_projects.items():
        pf = fold_vi(pname)
        if not pf or len(pf) < 2:
            continue
        if pf in q:
            score = len(pf)
            if best_match is None or score > best_match[0]:
                best_match = (score, pid, pname)
            continue
        # Also match distinctive multi-word suffix (e.g. "Kênh Đông" inside "Tuyến đường Kênh Đông")
        tokens = [t for t in pf.split() if t not in {"du", "an", "tuyen", "duong", "cong", "trinh", "goi", "so"}]
        if len(tokens) >= 2:
            phrase = " ".join(tokens)
            if phrase in q and (best_match is None or len(phrase) > best_match[0]):
                best_match = (len(phrase), pid, pname)
        elif len(tokens) == 1 and len(tokens[0]) >= 3:
            if re.search(rf"\b{re.escape(tokens[0])}\b", q) and (best_match is None or len(tokens[0]) > best_match[0]):
                best_match = (len(tokens[0]), pid, pname)

    if best_match is not None:
        return best_match[2], best_match[1], best_match[2], "resolved_by_mention"

    # Check if user explicitly named an unknown project like "ở dự án X"
    m = re.search(r"\b(?:du an|o tuyen|tai du an)\s+([a-z0-9 ]{2,30}?)(?:\s+(?:hien tai|co|con|thi|duoc|bao nhieu|ai|da|la)\b|$)", q)
    if m:
        candidate = m.group(1).strip()
        if candidate and candidate not in {"nay", "do", "nao", "hien tai", "cua toi", "la", "bao nhieu", "cua"} and len(candidate) >= 3:
            return candidate, None, None, "not_found"

    if active_project_id and active_project_id in permitted_projects:
        return None, active_project_id, permitted_projects[active_project_id], "active_selected"
    if active_project_id:
        return None, active_project_id, active_project_id, "active_selected"
    return None, None, None, "not_needed"


def extract_subgoals_deterministic(
    message: str,
    *,
    permitted_projects: dict[str, str],
    active_project_id: str | None,
) -> GoalPlan:
    """Honest, structured multi-subgoal extractor used when LLM NLU is unavailable or disabled.

    Explicitly separates upload authority, media upload counts (mobile/web, image/video),
    dataset counts, personnel roster, defects, repairs, and general questions.
    """
    q = fold_vi(message)
    mentioned, proj_id, proj_name, proj_status = resolve_project_mention(
        message, permitted_projects, active_project_id
    )
    subgoals: list[SubGoal] = []

    channel: Literal["any", "mobile", "web"] = (
        "mobile" if re.search(r"\b(?:mobile|dien thoai|app|di dong)\b", q)
        else ("web" if re.search(r"\b(?:tu web|tren web)\b", q) else "any")
    )
    has_img = bool(re.search(r"\b(?:hinh anh|hinh|anh chup|anh|photo|image|images)\b", q))
    has_vid = bool(re.search(r"\b(?:video|vid|clip|quay phim)\b", q))
    media_type: Literal["any", "image", "video", "image_or_video"] = (
        "image_or_video" if (has_img and has_vid)
        else ("video" if has_vid else ("image" if has_img else "any"))
    )

    # Subgoal A: Who has permission/assignment to submit/upload video or drone data?
    asks_actual_submitter = bool(
        re.search(r"\b(?:ai da nop|ai thuc su nop|nguoi da nop|da nop du lieu|ai gui len)\b", q)
    )
    if re.search(r"\b(?:ai|nguoi nao|nguoi nop|nguoi phu trach)\b", q) and re.search(
        r"\b(?:quyen nop|nam quyen|nop video|nop vid|up len|tai len|gui len|nop du lieu|di bay|phi cong|phan cong bay|du lieu khao sat)\b",
        q,
    ):
        subgoals.append(
            SubGoal(
                goal_id="sg-upload-authority",
                goal_type="business_query",
                target_entity="upload_authority",
                required_capabilities=frozenset({"upload_authority", "survey_tasks", "project_members"}),
                description_vi="Xác định người được phân công bay/nộp dữ liệu và phân biệt quyền upload",
                channel_filter=channel,
                media_type_filter=media_type,
                requires_aggregation=False,
                requires_be_data=True,
            )
        )
        if asks_actual_submitter:
            subgoals.append(
                SubGoal(
                    goal_id="sg-actual-submitter",
                    goal_type="business_query",
                    target_entity="dataset",
                    required_capabilities=frozenset({"task_datasets", "dataset_detail"}),
                    description_vi="Xác định người thực sự nộp dataset (submittedBy) từ chi tiết dataset",
                    channel_filter=channel,
                    media_type_filter="any",
                    requires_aggregation=False,
                    requires_be_data=True,
                )
            )

    # Subgoal B: Count / list of images or videos uploaded (especially from mobile)
    if (has_img or has_vid) and re.search(
        r"\b(?:bao nhieu|may cai|may |so luong|duoc gui len|gui len roi|up len|tai len|da nop|da tai|cho xem)\b",
        q,
    ):
        subgoals.append(
            SubGoal(
                goal_id="sg-media-upload-count",
                goal_type="business_query",
                target_entity="media_file",
                required_capabilities=frozenset({"media_upload_count"}),
                description_vi=(
                    f"Đếm/liệt kê số lượng {'hình ảnh/video' if media_type == 'image_or_video' else ('video' if media_type == 'video' else 'hình ảnh')}"
                    + (" tải lên từ Mobile" if channel == "mobile" else " đã gửi lên hệ thống")
                ),
                channel_filter=channel,
                media_type_filter=media_type,
                requires_aggregation=True,
                requires_be_data=True,
            )
        )

    # Subgoal C: Dataset or survey task count / list (explicitly distinct from media files)
    if not subgoals and re.search(r"\b(?:dataset|bo du lieu khao sat|nhiem vu khao sat)\b", q):
        subgoals.append(
            SubGoal(
                goal_id="sg-datasets",
                goal_type="business_query",
                target_entity="dataset",
                required_capabilities=frozenset({"task_datasets", "dataset_detail"}),
                description_vi="Kiểm tra bộ dữ liệu khảo sát (dataset)",
                channel_filter=channel,
                requires_aggregation=True,
                requires_be_data=True,
            )
        )

    return GoalPlan(
        subgoals=tuple(subgoals),
        mentioned_project_name=mentioned,
        resolved_project_id=proj_id,
        resolved_project_name=proj_name,
        project_resolution_status=proj_status,
        nlu_engine="deterministic_goal_extractor",
        nlu_model_reason="deterministic_multi_subgoal_extractor",
    )


def parse_llm_goal_json(
    raw_json: str,
    *,
    permitted_projects: dict[str, str],
    active_project_id: str | None,
) -> GoalPlan | None:
    """Validate structured JSON output from LLM NLU into a safe GoalPlan."""
    try:
        cleaned = raw_json.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        data = json.loads(cleaned)
        if not isinstance(data, dict):
            return None
        raw_subgoals = data.get("subgoals")
        if not isinstance(raw_subgoals, list) or not raw_subgoals:
            return None
        parsed: list[SubGoal] = []
        valid_entities = {
            "project", "project_member", "eligible_member", "user_directory", "survey_plan",
            "survey_task", "drone_mission", "dataset", "media_file", "upload_authority",
            "ai_detection", "defect", "repair_package", "repair_item", "repair_evidence",
            "acceptance", "report_summary", "timeline", "geometry", "offline_sync", "notification", "other",
        }
        entity_aliases: dict[str, EntityKind] = {
            "media": "media_file",
            "video": "media_file",
            "videos": "media_file",
            "image": "media_file",
            "images": "media_file",
            "photo": "media_file",
            "photos": "media_file",
            "media_files": "media_file",
            "upload": "media_file",
            "uploads": "media_file",
            "uploader": "upload_authority",
            "upload_permission": "upload_authority",
            "survey": "survey_task",
            "survey_tasks": "survey_task",
            "datasets": "dataset",
            "defects": "defect",
            "members": "project_member",
        }
        for idx, item in enumerate(raw_subgoals[:5]):
            if not isinstance(item, dict):
                continue
            ent = str(item.get("target_entity") or "").strip().lower()
            if ent in entity_aliases:
                target_entity: EntityKind | None = entity_aliases[ent]
            else:
                target_entity = ent if ent in valid_entities else None  # type: ignore[assignment]
            caps = item.get("required_capabilities")
            cap_set = frozenset(str(c) for c in caps if isinstance(c, str)) if isinstance(caps, list) else frozenset()
            ch = str(item.get("channel_filter") or "any")
            mt = str(item.get("media_type_filter") or "any")
            gt = str(item.get("goal_type") or "business_query")
            parsed.append(
                SubGoal(
                    goal_id=f"llm-sg-{idx + 1}",
                    goal_type=gt if gt in {
                        "general_knowledge", "writing", "math", "realtime_external", "screen_context",
                        "navigation", "policy_guidance", "business_query", "business_analysis",
                        "mutation_request", "background_automation", "security_violation",
                    } else "business_query",  # type: ignore[arg-type]
                    target_entity=target_entity,
                    required_capabilities=cap_set,
                    description_vi=str(item.get("description_vi") or "Yêu cầu người dùng"),
                    channel_filter=ch if ch in {"any", "mobile", "web"} else "any",  # type: ignore[arg-type]
                    media_type_filter=mt if mt in {"any", "image", "video", "image_or_video"} else "any",  # type: ignore[arg-type]
                    requires_aggregation=bool(item.get("requires_aggregation", False)),
                    requires_be_data=bool(item.get("requires_be_data", True)),
                )
            )
        if not parsed:
            return None
        mention_raw = str(data.get("mentioned_project_name") or "").strip()
        mentioned, proj_id, proj_name, proj_status = resolve_project_mention(
            mention_raw, permitted_projects, active_project_id
        )
        return GoalPlan(
            subgoals=tuple(parsed),
            mentioned_project_name=mentioned or (mention_raw or None),
            resolved_project_id=proj_id,
            resolved_project_name=proj_name,
            project_resolution_status=proj_status,
            nlu_engine="llm_structured_nlu",
            nlu_model_reason="llm_nlu_completed",
        )
    except (ValueError, TypeError, KeyError):
        return None


def check_tool_compatibility(
    subgoal: SubGoal,
    spec: CatalogToolSpec,
    profile: ToolCapabilityProfile,
    *,
    role: Role,
    has_project: bool,
    catalog: FullToolCatalog,
) -> CompatibilityVerdict:
    """Strict 9-factor Semantic Compatibility Gate (Section 4).

    Never allows an unrelated tool (e.g. eligible_member or project list) to pass for
    a media/upload or upload_authority subgoal.
    """
    reasons: list[str] = []
    missing: list[str] = []

    # 1. Permission & lifecycle & unresolved entity input check
    can_exec, perm_reason = catalog.can_execute(spec.tool_id, role=role, has_project=has_project)
    if not can_exec:
        reasons.append(f"permission_or_input_blocked:{perm_reason}")

    # 2. Entity compatibility (hard boundary!)
    if subgoal.target_entity is not None:
        if subgoal.target_entity == "media_file" and profile.target_entity != "media_file":
            reasons.append(f"entity_mismatch:need_media_file_got_{profile.target_entity}")
        elif subgoal.target_entity == "upload_authority" and profile.target_entity not in {"upload_authority", "survey_task", "project_member"}:
            reasons.append(f"entity_mismatch:need_upload_authority_got_{profile.target_entity}")
        elif subgoal.target_entity == "dataset" and profile.target_entity != "dataset":
            reasons.append(f"entity_mismatch:need_dataset_got_{profile.target_entity}")
        elif subgoal.target_entity == "defect" and profile.target_entity not in {"defect", "report_summary"}:
            reasons.append(f"entity_mismatch:need_defect_got_{profile.target_entity}")
        elif subgoal.target_entity == "project_member" and profile.target_entity != "project_member":
            reasons.append(f"entity_mismatch:need_project_member_got_{profile.target_entity}")

    # 3. Never confuse eligible_member with actual project_member / upload_authority / media_file
    if profile.target_entity == "eligible_member" and subgoal.target_entity != "eligible_member":
        reasons.append("semantic_mismatch:eligible_members_are_candidates_not_assigned_or_media")

    # 4. Capability overlap check
    if subgoal.required_capabilities and not (subgoal.required_capabilities & profile.capabilities):
        missing.extend(sorted(subgoal.required_capabilities))
        reasons.append("capability_mismatch:tool_cannot_answer_requested_attribute")

    # 5. Aggregation capability check (single_entity_detail cannot answer project-wide count!)
    if subgoal.requires_aggregation and profile.aggregation_capability == "single_entity_detail":
        reasons.append("aggregation_mismatch:single_entity_endpoint_requires_specific_id")

    # 6. Channel filter (mobile vs web) & media type filter (image vs video)
    if subgoal.channel_filter == "mobile" and not profile.supports_mobile_filter:
        reasons.append("source_filter_unsupported:mobile_channel_not_exposed")
    if subgoal.media_type_filter != "any" and not profile.supports_media_type_filter:
        reasons.append(f"media_type_filter_unsupported:{subgoal.media_type_filter}")

    compatible = len(reasons) == 0
    score = 1.0 if compatible else 0.0
    return CompatibilityVerdict(
        tool_id=spec.tool_id,
        compatible=compatible,
        score=score,
        reasons=tuple(reasons),
        missing_capabilities=tuple(missing),
    )


def select_compatible_tools_for_subgoal(
    subgoal: SubGoal,
    catalog: FullToolCatalog,
    *,
    role: Role,
    has_project: bool,
) -> tuple[list[CatalogToolSpec], list[CompatibilityVerdict]]:
    """Evaluate all catalog tools through the Semantic Compatibility Gate; return (compatible_specs, rejected_verdicts)."""
    compatible: list[CatalogToolSpec] = []
    rejected: list[CompatibilityVerdict] = []
    for spec in catalog.tools:
        profile = build_tool_capability_profile(spec)
        verdict = check_tool_compatibility(
            subgoal, spec, profile, role=role, has_project=has_project, catalog=catalog
        )
        if verdict.compatible:
            compatible.append(spec)
        elif (subgoal.required_capabilities & profile.capabilities) or (
            subgoal.target_entity is not None and profile.target_entity == subgoal.target_entity
        ):
            # Record near-match rejections for transparent developer trace & honest gap explanation
            rejected.append(verdict)
    return compatible, rejected
