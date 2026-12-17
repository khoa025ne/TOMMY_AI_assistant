"""Low-tech friendly Vietnamese response composer, GUIDE step-by-step handbook, and verified FE navigation actions."""

from __future__ import annotations

import re
from typing import Any

from tommy.contracts.common import Role
from tommy.intelligence.semantic_metrics import fold_vi

# Verified FE_Drone_Web routes synchronized with src/config/navigationCore.ts
ROLE_LABEL_VI: dict[str, str] = {
    "PM": "Chỉ huy trưởng dự án (PM)",
    "PROJECT_MANAGER": "Chỉ huy trưởng dự án (PM)",
    "SUP": "Kỹ sư Giám sát",
    "SUPERVISOR": "Kỹ sư Giám sát",
    "OPERATOR": "Phi công Drone",
    "DRONE_OPERATOR": "Phi công Drone",
    "CREW": "Đội thi công sửa chữa",
    "REPAIR_CREW": "Đội thi công sửa chữa",
    "REPORTER": "Người phản ánh hiện trường",
}

STATUS_LABEL_VI: dict[str, str] = {
    "ACTIVE": "Đang hoạt động",
    "INACTIVE": "Tạm ngưng",
    "PENDING": "Đang chờ xử lý",
    "IN_PROGRESS": "Đang thực hiện",
    "COMPLETED": "Đã hoàn thành",
    "APPROVED": "Đã phê duyệt",
    "REJECTED": "Bị từ chối",
    "CANCELLED": "Đã hủy",
    "DRAFT": "Bản nháp",
    "OPEN": "Đang mở",
    "CLOSED": "Đã đóng",
}

TOOL_FRIENDLY_NAME_VI: dict[str, str] = {
    "get_projects_by_projectid_members": "Cơ cấu nhân sự dự án",
    "get_projects_by_projectid_member_contacts": "Danh bạ liên hệ nhân sự dự án",
    "get_projects_by_projectid_members_eligible": "Nhân sự đủ điều kiện bổ sung",
    "get_projects_by_projectid_crew_tasks": "Nhiệm vụ đội thi công sửa chữa",
    "get_projects_by_projectid_drone_missions": "Danh sách chuyến bay Drone",
    "get_projects_by_projectid_survey_plans": "Kế hoạch bay khảo sát",
    "get_projects_by_projectid_survey_tasks": "Phân công nhiệm vụ bay khảo sát",
    "get_users": "Danh sách tài khoản hệ thống",
    "summary": "Báo cáo tổng hợp dự án",
    "timeline": "Nhật ký hoạt động dự án",
    "defects": "Danh sách lỗi mặt đường",
    "projects": "Danh mục dự án",
}


def friendly_tool_label(tool_id: str, rel_path: str, raw_summary: str) -> str:
    if tool_id in TOOL_FRIENDLY_NAME_VI:
        return TOOL_FRIENDLY_NAME_VI[tool_id]
    cleaned = (raw_summary or "").strip()
    if cleaned and cleaned.upper() != "SOURCE_REVIEW" and not cleaned.startswith("GET "):
        return cleaned
    tail = rel_path.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ").strip()
    return f"Dữ liệu {tail}" if tail else "Dữ liệu dự án"


def build_fe_nav_actions(
    role: Role,
    keys: tuple[str, ...],
    *,
    project_id: str | None = None,
) -> list[dict[str, Any]]:
    base = "/sup" if role == Role.SUP else "/pm"
    catalog: dict[str, tuple[str, str, str]] = {
        "dashboard": ("Mở Tổng quan", f"{base}/dashboard", "Xem nhanh toàn bộ chỉ số vận hành"),
        "projects": ("Mở Danh mục dự án", f"{base}/projects", "Xem và chọn dự án bảo hành"),
        "project_detail": (
            "Xem Chi tiết dự án",
            f"{base}/projects/{project_id}" if project_id else f"{base}/projects",
            "Xem cơ cấu nhân sự, tim tuyến và tiến độ dự án",
        ),
        "alignment": (
            "Mở Tim tuyến & Bản đồ",
            f"{base}/projects/{project_id}/alignment" if project_id else f"{base}/alignment",
            "Kiểm tra tim tuyến và phân đoạn đường bộ",
        ),
        "surveys": ("Mở Đợt bay Drone", f"{base}/surveys", "Theo dõi kế hoạch và nhiệm vụ bay khảo sát"),
        "ai_inbox": ("Mở Hộp thư duyệt lỗi AI", f"{base}/ai-inbox", "Thẩm định các lỗi mặt đường AI phát hiện"),
        "proposals": ("Mở Đợt sửa chữa", f"{base}/proposals", "Xem hoặc phê duyệt gói sửa chữa"),
        "acceptance": ("Mở Nghiệm thu", f"{base}/acceptance", "Kiểm tra kết quả thi công và nghiệm thu"),
        "field_tasks": ("Mở Nhiệm vụ hiện trường", f"{base}/field-tasks", "Theo dõi đội thi công ngoài hiện trường"),
        "audit": ("Mở Nhật ký hoạt động", f"{base}/audit-trail", "Xem dòng thời gian sự kiện dự án"),
        "reports": ("Mở Báo cáo & Rủi ro", f"{base}/reports", "Xem thống kê tổng hợp và phân tích rủi ro"),
        "personnel": ("Mở Quản lý nhân sự", f"{base}/personnel", "Xem danh sách thành viên và vai trò"),
    }
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for k in keys:
        if k in catalog and k not in seen:
            seen.add(k)
            label, route, desc = catalog[k]
            out.append(
                {
                    "action_id": f"fe-nav-{k}",
                    "label": label,
                    "route": route,
                    "description": desc,
                    "authorized": True,
                }
            )
    return out


def is_feature_or_guide_question(message: str, mode: str) -> bool:
    folded = fold_vi(message)
    always_roadguard_triggers = (
        "bao nhieu chuc nang",
        "cac chuc nang",
        "chuc nang nao",
        "bat dau tu dau",
        "dung he thong",
        "them thanh vien",
        "tao dot bay",
        "nghiem thu nhu the nao",
    )
    if any(t in folded for t in always_roadguard_triggers):
        return True
    contextual_guide_triggers = (
        "co nhung gi",
        "lam sao de",
        "cach su dung",
        "huong dan",
        "quy trinh",
        "phe duyet",
    )
    roadguard_context = (
        "roadguard", "hoang hai", "du an", "he thong", "drone", "khao sat",
        "sua chua", "nghiem thu", "thanh vien", "nhan su", "tim tuyen", "chuc nang",
        "dot bay", "goi sua", "dot sua", "phe duyet", "ho so", "loi mat duong",
    )
    if any(t in folded for t in contextual_guide_triggers) and any(c in folded for c in roadguard_context):
        return True
    return mode.upper() == "GUIDE" and not any(
        k in folded for k in ("bao nhieu loi", "nhiu loi", "bao nhieu nhan su", "ai di bay", "thang nao")
    )


def render_lowtech_guide_answer(
    message: str,
    role: Role,
    *,
    project_id: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Return a clear, step-by-step Vietnamese guide tailored for low-tech PM/SUP users + clickable nav actions."""
    folded = fold_vi(message)
    is_sup = role == Role.SUP

    if any(k in folded for k in ("chuc nang", "co nhung gi", "lam duoc gi", "bat dau tu dau")):
        if is_sup:
            text = (
                "Dạ sếp (Giám sát), trong hệ thống RoadGuard hiện có **5 nhóm chức năng chính** dành cho Giám sát:\n"
                "1. **Quản lý dự án & Tim tuyến**: Theo dõi tiến độ bảo hành, kiểm tra và xác nhận tim tuyến trắc địa.\n"
                "2. **Giám sát bay Drone & Tiếp nhận lỗi**: Xem kết quả khảo sát Drone, theo dõi hộp thư lỗi AI.\n"
                "3. **Phê duyệt đợt sửa chữa**: Thẩm định phương án kỹ thuật, duyệt hoặc yêu cầu chỉnh sửa gói sửa chữa.\n"
                "4. **Nghiệm thu & Ký số đóng đợt**: Kiểm tra hình ảnh/hồ sơ hoàn công và xác nhận nghiệm thu.\n"
                "5. **Báo cáo, Rủi ro & Nhân sự**: Xem nhật ký hoạt động, báo cáo tổng hợp và quản lý nhân sự.\n\n"
                "Sếp có thể bấm nút bên dưới để mở thẳng trang cần dùng ạ."
            )
            navs = build_fe_nav_actions(role, ("project_detail", "proposals", "acceptance", "personnel"), project_id=project_id)
        else:
            text = (
                "Dạ sếp (Chỉ huy trưởng PM), trong một dự án bảo hành RoadGuard có **5 nhóm chức năng chính** theo đúng trình tự công việc:\n"
                "1. **Bước 1 — Thiết lập dự án & Tim tuyến**: Kiểm tra cơ cấu nhân sự (PM, Phi công Drone, Đội thi công) và nạp tim tuyến bản đồ.\n"
                "2. **Bước 2 — Khảo sát Drone**: Tạo yêu cầu bay khảo sát và giao cho Phi công Drone đi bay thu thập dữ liệu.\n"
                "3. **Bước 3 — Duyệt lỗi AI**: Mở Hộp thư duyệt lỗi AI để xác nhận các lỗi mặt đường (ổ gà, nứt, lún).\n"
                "4. **Bước 4 — Lập đợt sửa chữa & Giao đội thi công**: Gom các lỗi đã duyệt thành gói sửa chữa, trình Giám sát duyệt rồi giao cho Đội thi công.\n"
                "5. **Bước 5 — Theo dõi & Nghiệm thu**: Kiểm tra tiến độ hiện trường, nhật ký hoạt động và báo cáo tổng hợp.\n\n"
                "Sếp muốn làm bước nào trước? Bấm thẳng vào nút bên dưới để mở trang tương ứng ạ."
            )
            navs = build_fe_nav_actions(role, ("project_detail", "surveys", "ai_inbox", "proposals"), project_id=project_id)
        return text, navs

    if any(k in folded for k in ("them thanh vien", "nhan su", "doi thi cong", "phi cong")):
        text = (
            "Dạ sếp, để xem hoặc thêm nhân sự vào dự án, sếp làm theo 3 bước đơn giản:\n"
            "1. Mở trang **Chi tiết dự án** (hoặc **Quản lý nhân sự**).\n"
            "2. Kéo xuống mục **Cơ cấu nhân sự thực hiện** để xem danh sách PM, Phi công Drone và Đội thi công.\n"
            "3. Bấm nút **Thêm thành viên** màu cam ở góc phải để bổ sung nhân sự mới vào dự án."
        )
        return text, build_fe_nav_actions(role, ("project_detail", "personnel"), project_id=project_id)

    if any(k in folded for k in ("bay", "drone", "khao sat")):
        text = (
            "Dạ sếp, quy trình khảo sát bằng Drone gồm 3 bước:\n"
            "1. Vào mục **Đợt bay Drone** để tạo yêu cầu bay mới hoặc xem lịch bay hiện có.\n"
            "2. Phân công **Phi công Drone** thực hiện bay và tải bộ dữ liệu (ảnh/video) lên hệ thống.\n"
            "3. Sau khi hệ thống xử lý xong, vào **Hộp thư duyệt lỗi AI** để kiểm tra kết quả bàn giao."
        )
        return text, build_fe_nav_actions(role, ("surveys", "ai_inbox"), project_id=project_id)

    if any(k in folded for k in ("sua chua", "phe duyet", "de xuat", "nghiem thu")):
        text = (
            "Dạ sếp, quy trình sửa chữa và nghiệm thu gồm 4 bước:\n"
            "1. Xác nhận lỗi mặt đường tại **Hộp thư duyệt lỗi AI**.\n"
            "2. Vào **Đợt sửa chữa** để lập gói sửa chữa và trình Giám sát phê duyệt.\n"
            "3. Sau khi Giám sát duyệt, giao việc cho Đội thi công ở **Nhiệm vụ hiện trường**.\n"
            "4. Khi thi công xong, vào **Nghiệm thu** để đối chiếu ảnh trước/sau và đóng đợt."
        )
        return text, build_fe_nav_actions(role, ("proposals", "field_tasks", "acceptance"), project_id=project_id)

    text = (
        "Dạ sếp, em đang ở chế độ **Hướng dẫn từng bước**. Sếp có thể hỏi cụ thể hơn như:\n"
        "- *\"Dự án có những chức năng nào?\"*\n"
        "- *\"Hướng dẫn cách tạo đợt bay Drone\"*\n"
        "- *\"Cách lập đợt sửa chữa và trình duyệt\"*\n"
        "- *\"Cách xem hoặc thêm nhân sự vào dự án\"*\n\n"
        "Hoặc bấm nhanh các lối tắt bên dưới để mở đúng màn hình sếp cần ạ."
    )
    return text, build_fe_nav_actions(role, ("project_detail", "surveys", "proposals", "audit"), project_id=project_id)


def is_casual_off_topic(message: str) -> bool:
    folded = fold_vi(message)
    domain_words = (
        "du an",
        "loi",
        "mat duong",
        "drone",
        "bay",
        "khao sat",
        "nhan su",
        "thanh vien",
        "crew",
        "thi cong",
        "sua chua",
        "nghiem thu",
        "bao cao",
        "tien do",
        "nhat ky",
        "lich su",
        "tim tuyen",
        "ban do",
        "de xuat",
        "chuc nang",
        "huong dan",
        "quy trinh",
        "mo trang",
        "roadguard",
        "hoang hai",
        "pm",
        "giam sat",
        "tai khoan",
        "token",
        "mat khau",
        "xoa",
        "duyet",
    )
    if any(w in folded for w in domain_words):
        return False
    casual_cues = (
        "an gi",
        "mon nao ngon",
        "mon ngon",
        "an uong",
        "di lam met",
        "met qua",
        "lam dong",
        "da lat",
        "thoi tiet",
        "ca phe",
        "tra sua",
        "bun",
        "pho",
        "lau",
        "nuong",
        "buon",
        "vui",
        "tam su",
        "ke chuyen",
    )
    return any(c in folded for c in casual_cues)


def render_casual_reply(message: str) -> str:
    folded = fold_vi(message)
    if any(k in folded for k in ("lam dong", "da lat")) and any(k in folded for k in ("mon", "an", "ngon", "met")):
        return (
            "Đi làm về mệt mà làm một bữa nóng hổi ở Lâm Đồng thì hết ý luôn sếp ạ! Sếp có thể tham khảo vài món dễ ăn, ấm bụng:\n"
            "- **Lẩu gà lá é** hoặc **Lẩu bò Ba Toa**: nước dùng nóng, ăn rất hồi sức sau một ngày làm việc.\n"
            "- **Bánh căn / Bánh ướt lòng gà**: nhẹ bụng, dễ ăn buổi chiều tối.\n"
            "- **Đồ nướng ngói / sữa đậu nành nóng**: thư giãn nhẹ nhàng.\n\n"
            "Chúc sếp ăn ngon miệng và nghỉ ngơi thoải mái nhé! Khi nào cần kiểm tra dự án RoadGuard cứ gọi Tommy ạ."
        )
    if any(k in folded for k in ("met", "nghi ngoi", "buon")):
        return (
            "Dạ nghe sếp đi làm về mệt em cũng thương, sếp cứ nghỉ ngơi, uống nước ấm cho lại sức đã nhé!\n"
            "Công việc dự án RoadGuard lúc nào sếp rảnh cứ nhắn Tommy hỗ trợ tra cứu nhanh cho đỡ tốn sức ạ."
        )
    return (
        "Dạ câu này nằm ngoài phạm vi nghiệp vụ RoadGuard nên em chỉ trò chuyện nhẹ cùng sếp được thôi ạ.\n"
        "Khi nào sếp cần kiểm tra dự án, nhân sự, chuyến bay Drone, lỗi mặt đường hoặc mở nhanh một trang chức năng, cứ nhắn Tommy nhé!"
    )


def detect_personnel_or_flight_question(message: str) -> tuple[bool, str | None]:
    """Detect natural Vietnamese questions about who is flying drones, crew, or project members."""
    folded = fold_vi(message)
    if any(k in folded for k in ("di bay", "phi cong", "operator", "bay drone", "ban giao ket qua")):
        return True, "OPERATOR"
    if any(k in folded for k in ("doi thi cong", "crew", "ai sua", "tho sua")):
        return True, "CREW"
    if any(k in folded for k in ("nhan su", "thanh vien", "co bao nhieu nguoi", "ai phu trach", "chi huy truong")):
        return True, None
    return False, None


def render_members_and_flight_answer(
    *,
    role_filter: str | None,
    members_payload: dict[str, Any] | None,
    tasks_payload: dict[str, Any] | None,
    actor_role: Role,
    project_id: str | None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Compose a direct, natural Vietnamese answer from real /members (+ optional /survey-tasks) data."""
    citations: list[dict[str, Any]] = []
    raw_members: list[dict[str, Any]] = []
    if isinstance(members_payload, dict):
        citations.append({"source": "RoadGuard GET /projects/{projectId}/members", "title": "Cơ cấu nhân sự dự án"})
        for key in ("items", "members", "data", "results"):
            val = members_payload.get(key)
            if isinstance(val, list):
                raw_members = [m for m in val if isinstance(m, dict)]
                break

    def _m_name(m: dict[str, Any]) -> str:
        return str(m.get("displayName") or m.get("fullName") or m.get("userName") or m.get("email") or "Thành viên")

    def _m_role_code(m: dict[str, Any]) -> str:
        return str(m.get("role") or m.get("projectRole") or m.get("roleCode") or "").upper()

    def _m_status(m: dict[str, Any]) -> str:
        raw = str(m.get("status") or m.get("state") or "ACTIVE").upper()
        return STATUS_LABEL_VI.get(raw, raw)

    # Filter if asking specifically about drone pilot (OPERATOR) or repair crew (CREW)
    if role_filter == "OPERATOR":
        pilots = [m for m in raw_members if "OPERATOR" in _m_role_code(m) or "DRONE" in _m_role_code(m)]
        task_items: list[dict[str, Any]] = []
        if isinstance(tasks_payload, dict):
            citations.append({"source": "RoadGuard GET /projects/{projectId}/survey-tasks", "title": "Nhiệm vụ bay khảo sát"})
            for key in ("items", "tasks", "data"):
                val = tasks_payload.get(key)
                if isinstance(val, list):
                    task_items = [t for t in val if isinstance(t, dict)]
                    break
        if pilots:
            lines = [f"- **{_m_name(p)}** — Phi công Drone ({_m_status(p)})" for p in pilots]
            task_note = (
                f"\n- Hiện có **{len(task_items)}** nhiệm vụ bay khảo sát được ghi nhận trong dự án."
                if tasks_payload is not None
                else ""
            )
            text = (
                "Dạ sếp, người đảm nhận việc bay Drone và bàn giao dữ liệu khảo sát trong dự án này là:\n"
                + "\n".join(lines)
                + task_note
                + "\n\n**Bước tiếp theo sếp có thể làm:**\n"
                "1. Mở **Đợt bay Drone** để xem chi tiết lịch bay và trạng thái bàn giao dữ liệu.\n"
                "2. Mở **Chi tiết dự án** nếu muốn xem hoặc bổ sung thêm Phi công Drone."
            )
        else:
            text = (
                f"Dạ sếp, trong danh sách **{len(raw_members)} nhân sự** của dự án hiện chưa có thành viên nào mang vai trò **Phi công Drone (OPERATOR)**.\n\n"
                "**Cách xử lý nhanh:**\n"
                "1. Bấm **Xem Chi tiết dự án** bên dưới.\n"
                "2. Vào mục **Cơ cấu nhân sự thực hiện** → bấm **Thêm thành viên** để gán Phi công Drone."
            )
        return text, citations, build_fe_nav_actions(actor_role, ("surveys", "project_detail"), project_id=project_id)

    if role_filter == "CREW":
        crews = [m for m in raw_members if "CREW" in _m_role_code(m)]
        if crews:
            lines = [f"- **{_m_name(c)}** — Đội thi công ({_m_status(c)})" for c in crews]
            text = (
                f"Dạ sếp, thành viên thuộc **Đội thi công sửa chữa** trong dự án hiện có **{len(crews)} người**:\n"
                + "\n".join(lines)
            )
        else:
            text = (
                f"Dạ sếp, dự án hiện có **{len(raw_members)} nhân sự** nhưng chưa phân công thành viên **Đội thi công (CREW)**."
            )
        return text, citations, build_fe_nav_actions(actor_role, ("field_tasks", "project_detail"), project_id=project_id)

    # General member count & roster
    if raw_members:
        lines = [
            f"- **{_m_name(m)}** — {ROLE_LABEL_VI.get(_m_role_code(m), _m_role_code(m) or 'Thành viên')} ({_m_status(m)})"
            for m in raw_members[:15]
        ]
        text = (
            f"Dạ sếp, dự án hiện có **{len(raw_members)} nhân sự** đang tham gia:\n"
            + "\n".join(lines)
            + "\n\nSếp có thể bấm **Xem Chi tiết dự án** bên dưới để quản lý hoặc thêm thành viên mới ạ."
        )
    else:
        text = (
            "Dạ sếp, dự án hiện ghi nhận **0 nhân sự** trong cơ cấu thực hiện.\n"
            "Sếp bấm **Xem Chi tiết dự án** để thêm thành viên (PM, Phi công Drone, Đội thi công) nhé."
        )
    return text, citations, build_fe_nav_actions(actor_role, ("project_detail", "personnel"), project_id=project_id)


def strip_markdown_for_plain_thread(text: str) -> str:
    """Helper to verify clean plain-text rendering when needed."""
    return re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
