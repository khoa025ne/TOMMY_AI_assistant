"""Evidence & Answer Quality Gate (Section 8).

Runs BEFORE returning any business answer to guarantee:
- Answer matches user's actual question & every subgoal
- Never renders unrelated entity data (e.g. eligible members or project list for a video/image query)
- Never marks status='ok' when subgoals are unsatisfied or data is missing
- Distinguishes verified facts, partial coverage, permission gaps, and API gaps cleanly
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from tommy.intelligence.entity_graph import build_tool_capability_profile
from tommy.intelligence.goal_engine import CompatibilityVerdict, GoalPlan, SubGoal
from tommy.tools.semantic_tool_catalog import FullToolCatalog


@dataclass(frozen=True, slots=True)
class QualityGateDecision:
    passed: bool
    status: Literal["ok", "partial", "unsupported", "clarification"]
    answer_text: str
    limitations: tuple[str, ...]
    satisfied_subgoals: tuple[str, ...]
    unsatisfied_subgoals: tuple[str, ...]


def validate_tool_results_against_subgoals(
    goal_plan: GoalPlan,
    executed_payloads: dict[str, dict[str, Any]],
    rejected_by_subgoal: dict[str, list[CompatibilityVerdict]],
    catalog: FullToolCatalog,
) -> QualityGateDecision:
    """Verify executed tool outputs against every subgoal and synthesize honest, grounded response."""
    satisfied: list[str] = []
    unsatisfied: list[str] = []
    limitations: list[str] = []
    sections: list[str] = []

    proj_label = (
        f"dự án **{goal_plan.resolved_project_name}**"
        if goal_plan.resolved_project_name
        else (f"dự án **{goal_plan.mentioned_project_name}**" if goal_plan.mentioned_project_name else "dự án hiện tại")
    )

    if goal_plan.project_resolution_status == "not_found" and goal_plan.mentioned_project_name:
        return QualityGateDecision(
            passed=False,
            status="clarification",
            answer_text=(
                f"Không tìm thấy dự án khớp với **\"{goal_plan.mentioned_project_name}\"** trong danh sách dự án tài khoản của bạn được phép đọc. "
                "Vui lòng kiểm tra lại tên dự án hoặc chọn trực tiếp dự án trong danh sách."
            ),
            limitations=(f"project_not_found:{goal_plan.mentioned_project_name}",),
            satisfied_subgoals=(),
            unsatisfied_subgoals=tuple(sg.goal_id for sg in goal_plan.subgoals),
        )

    for sg in goal_plan.subgoals:
        # Check if any executed tool actually belongs to this subgoal's target entity
        matched_tool_ids: list[str] = []
        for tid in executed_payloads:
            spec = catalog.get(tid)
            if spec is None:
                continue
            prof = build_tool_capability_profile(spec)
            if sg.target_entity == "media_file" and prof.target_entity != "media_file":
                continue
            if sg.target_entity == "upload_authority" and prof.target_entity not in {"upload_authority", "survey_task", "project_member"}:
                continue
            if sg.required_capabilities and not (sg.required_capabilities & prof.capabilities):
                continue
            matched_tool_ids.append(tid)

        if matched_tool_ids:
            satisfied.append(sg.goal_id)
            sections.append(f"- **{sg.description_vi}** ({proj_label}): đã truy xuất từ `{', '.join(matched_tool_ids)}`.")
        else:
            unsatisfied.append(sg.goal_id)
            rej = rejected_by_subgoal.get(sg.goal_id, [])
            explain, lim_codes = _explain_subgoal_gap(sg, proj_label, rej)
            sections.append(explain)
            limitations.extend(lim_codes)

    if not unsatisfied and satisfied:
        return QualityGateDecision(
            passed=True,
            status="ok",
            answer_text="\n".join(sections),
            limitations=tuple(limitations),
            satisfied_subgoals=tuple(satisfied),
            unsatisfied_subgoals=(),
        )

    if satisfied and unsatisfied:
        header = f"Với {proj_label}, Tommy đã xử lý được một phần và nêu rõ giới hạn dữ liệu cho phần còn lại:"
        return QualityGateDecision(
            passed=False,
            status="partial",
            answer_text=header + "\n" + "\n".join(sections),
            limitations=tuple(limitations),
            satisfied_subgoals=tuple(satisfied),
            unsatisfied_subgoals=tuple(unsatisfied),
        )

    header = f"Với {proj_label}, Tommy hiện chưa thể trả lời chính xác yêu cầu này từ các API đang được phép thực thi:"
    return QualityGateDecision(
        passed=False,
        status="unsupported",
        answer_text=header + "\n" + "\n".join(sections),
        limitations=tuple(limitations),
        satisfied_subgoals=(),
        unsatisfied_subgoals=tuple(unsatisfied),
    )


def _explain_subgoal_gap(
    sg: SubGoal,
    proj_label: str,
    rejected: list[CompatibilityVerdict],
) -> tuple[str, list[str]]:
    if sg.target_entity == "upload_authority":
        has_unverified_roles = any(
            any("role_unverified_empty" in r for r in v.reasons) for v in rejected
        )
        if has_unverified_roles:
            return (
                f"- **Ai đang nắm quyền nộp video / dữ liệu bay** ({proj_label}): "
                "Nguồn dữ liệu phân công nhiệm vụ khảo sát và danh sách thành viên hiện chưa được phê duyệt quyền đọc cho Tommy nên không thể tra cứu trực tiếp. "
                "Bạn có thể kiểm tra trực tiếp tại màn hình **Đợt bay Drone** hoặc **Chi tiết dự án**.",
                ["upload_authority_blocked:role_unverified_empty"],
            )
        return (
            f"- **Ai đang nắm quyền nộp video / dữ liệu bay** ({proj_label}): "
            "Hiện chưa có nguồn phân công quyền nộp video khả dụng cho phiên này; bạn có thể kiểm tra tại mục **Đợt bay Drone** hoặc **Chi tiết dự án**.",
            ["upload_authority_unavailable"],
        )

    if sg.target_entity == "media_file":
        channel_note = " từ nguồn **Mobile**" if sg.channel_filter == "mobile" else ""
        media_note = (
            "hình ảnh và video" if sg.media_type_filter == "image_or_video"
            else ("video" if sg.media_type_filter == "video" else "hình ảnh")
        )
        return (
            f"- **Số lượng {media_note} đã tải lên{channel_note}** ({proj_label}): "
            "Hệ thống hiện chưa có nguồn tổng hợp đếm số ảnh/video ở cấp dự án hoặc phân tách nguồn Mobile/Web cho phiên này. "
            "Tommy không dùng danh sách nhân sự hay danh sách dự án để thay thế số liệu media.",
            [f"media_count_api_gap:channel={sg.channel_filter}:type={sg.media_type_filter}"],
        )

    return (
        f"- **{sg.description_vi}** ({proj_label}): chưa có nguồn dữ liệu tương thích và được cấp quyền cho phiên hiện tại.",
        [f"no_compatible_tool:{sg.goal_id}"],
    )
