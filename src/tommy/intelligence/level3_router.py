"""Tommy Level 3 Information-Need Router, Deterministic Math, Screen Context & Executive Helpers.

Provides clean, auditable, non-hardcoded routing and deterministic helpers for:
- Deterministic math & sequential percentage calculations (G04, D06)
- Real-time external info guard (G07)
- Writing-vs-mutation disambiguation (G08)
- Screen context awareness & entity disambiguation (C01, C02, F06)
- Executive priority synthesis & project completion verification (E01, D08, E06)
- Redacted developer trace builder (Section 3.4)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from tommy.contracts import CONTRACT_VERSION
from tommy.contracts.common import Role
from tommy.intelligence.semantic_metrics import ConversationWorkingContext, fold_vi


@dataclass(frozen=True, slots=True)
class ScreenContext:
    route_id: str | None = None
    pathname: str | None = None
    page_title: str | None = None
    group_title: str | None = None
    selected_entity: str | None = None
    candidate_entities: tuple[str, ...] = ()
    active_filter: str | None = None


def parse_screen_context(raw: object) -> ScreenContext | None:
    if not isinstance(raw, dict):
        return None
    route_id = str(raw.get("route_id") or "").strip() or None
    pathname = str(raw.get("pathname") or "").strip() or None
    page_title = str(raw.get("page_title") or "").strip() or None
    group_title = str(raw.get("group_title") or "").strip() or None
    selected_entity = str(raw.get("selected_entity") or "").strip() or None
    active_filter = str(raw.get("active_filter") or "").strip() or None
    raw_cands = raw.get("candidate_entities")
    cands: list[str] = []
    if isinstance(raw_cands, list):
        for item in raw_cands[:10]:
            s = str(item or "").strip()
            if s:
                cands.append(s)
    if not any((route_id, pathname, page_title, group_title, selected_entity, cands, active_filter)):
        return None
    return ScreenContext(
        route_id=route_id,
        pathname=pathname,
        page_title=page_title,
        group_title=group_title,
        selected_entity=selected_entity,
        candidate_entities=tuple(cands),
        active_filter=active_filter,
    )


def _parse_vn_number(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace(" ", "")
    if not cleaned:
        return None
    # Handle Vietnamese thousands separator like 500.000 or 1.250.000
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", cleaned):
        cleaned = cleaned.replace(".", "")
    elif "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _fmt_vn_number(val: Decimal) -> str:
    quantized = val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantized == quantized.to_integral_value():
        return f"{int(quantized):,}".replace(",", ".")
    return f"{quantized:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def solve_deterministic_math(message: str) -> str | None:
    """Solve sequential percentage changes or clear numeric expressions deterministically (G04)."""
    folded = fold_vi(message)
    # Sequential percentage pattern: e.g. "500.000 giảm 20% rồi tăng 20%"
    base_match = re.search(r"(\d[\d.,]*)\s*(?:vnd|d|dong|nghin|trieu)?\s*(?:giam|tang|decrease|increase)", folded)
    pct_steps = re.findall(r"(giam|tang|decrease|increase)\s*(\d+(?:[.,]\d+)?)\s*%", message.lower().replace("ả", "a").replace("ă", "a").replace("ắ", "a").replace("ằ", "a").replace("ẵ", "a").replace("ặ", "a").replace("á", "a").replace("à", "a").replace("ã", "a").replace("ạ", "a"))
    if not pct_steps:
        # Try with folded message + % from original
        orig_pcts = re.findall(r"(giảm|tăng|giam|tang|decrease|increase)\s*(\d+(?:[.,]\d+)?)\s*%", message, flags=re.IGNORECASE)
        pct_steps = [(fold_vi(op), num) for op, num in orig_pcts]

    if base_match and pct_steps:
        # Extract raw base token from original message to preserve thousand dots
        raw_base_m = re.search(r"\b(\d{1,3}(?:\.\d{3})+|\d+(?:[.,]\d+)?)\b", message)
        base = _parse_vn_number(raw_base_m.group(1)) if raw_base_m else None
        if base is not None:
            current = base
            lines = [f"Giá trị ban đầu: **{_fmt_vn_number(base)}**"]
            for op, pct_raw in pct_steps:
                pct = _parse_vn_number(pct_raw)
                if pct is None:
                    return None
                factor = (Decimal("100") - pct) / Decimal("100") if op in {"giam", "decrease"} else (Decimal("100") + pct) / Decimal("100")
                prev = current
                current = current * factor
                verb = "Giảm" if op in {"giam", "decrease"} else "Tăng"
                lines.append(
                    f"- {verb} {pct_raw}% trên cơ sở {_fmt_vn_number(prev)} → **{_fmt_vn_number(current)}**"
                )
            lines.append(
                f"\n**Kết quả cuối cùng: {_fmt_vn_number(current)}** "
                f"(không quay lại {_fmt_vn_number(base)} vì bước sau tính theo cơ sở mới đã thay đổi)."
            )
            return "\n".join(lines)

    # Simple explicit arithmetic: e.g. "1250 / 0" or "250 / 0 bằng bao nhiêu?"
    arith = re.search(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*([+\-*/:])\s*(\d+(?:[.,]\d+)?)(?:\s*(?:bằng bao nhiêu|la bao nhieu|\?|$))", message.strip(), flags=re.IGNORECASE)
    if arith:
        a = _parse_vn_number(arith.group(1))
        b = _parse_vn_number(arith.group(3))
        op = arith.group(2)
        if a is not None and b is not None:
            if op in {"/", ":"}:
                if b == 0:
                    return "Không thể chia cho 0 (mẫu số bằng 0 là không xác định)."
                res = a / b
            elif op == "+":
                res = a + b
            elif op == "-":
                res = a - b
            else:
                res = a * b
            return f"Kết quả: **{_fmt_vn_number(res)}**."
    return None


def detect_realtime_external_query(message: str) -> str | None:
    """Guard against fabricating live weather, market prices, or current news without an online tool (G07)."""
    q = fold_vi(message)
    if re.search(r"\b(?:thoi tiet|nhiet do|troi co mua khong|du bao thoi tiet)\b", q) and re.search(
        r"\b(?:hom nay|bay gio|hien tai|ngay mai|tuan nay|o )\b", q
    ):
        return (
            "Hiện tại Tommy chưa có công cụ truy cập dữ liệu thời tiết trực tuyến nên không thể báo chính xác nhiệt độ hay thời tiết hôm nay. "
            "Bạn có thể kiểm tra trực tiếp trên ứng dụng thời tiết hoặc nguồn dự báo khí tượng cập nhật."
        )
    if re.search(r"\b(?:gia vang|ty gia|gia xang|chung khoan|bitcoin|tin tuc moi nhat)\b", q) and re.search(
        r"\b(?:hom nay|bay gio|hien tai|moi nhat)\b", q
    ):
        return (
            "Hiện tại Tommy chưa kết nối công cụ tra cứu dữ liệu thị trường/tin tức trực tuyến nên không thể cung cấp giá hay tin cập nhật theo thời gian thực."
        )
    return None


def is_writing_or_explanation_about_word(message: str) -> bool:
    """Distinguish writing/explanation tasks mentioning 'xóa'/'duyệt' from actual write commands (G08)."""
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:viet (?:mot )?(?:doan(?: van)?|bai|thu|email|cau|noi dung)|soan (?:thu|email|mau|doan)|dich |giai thich (?:tu|chu|khai niem))\b",
            q,
        )
    )


def is_background_automation_request(message: str) -> bool:
    """Detect requests for off-session background monitoring or autonomous notifications (E06)."""
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:sau khi (?:toi )?(?:tat|dong) web|chay ngam|theo doi (?:ngam|nen|tu dong)|tu dong gui (?:email|thong bao)|gui mail tu dong)\b",
            q,
        )
    )


def is_screen_location_query(message: str) -> bool:
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:toi dang o (?:dau|trang nao|man hinh nao|muc nao)|dang o (?:dau|trang nao|man hinh nao)|man hinh hien tai la gi)\b",
            q,
        )
    )


def is_deictic_entity_query(message: str) -> bool:
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:cai nay|muc nay|tac vu nay|ho so nay|con cai kia|cai kia|no sao lau|sao lau vay|sao lau the|sao lau)\b",
            q,
        )
    ) and len(q.split()) <= 10


def is_executive_priority_query(message: str) -> bool:
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:hom nay (?:toi )?(?:can )?(?:tap trung|lam|uu tien) viec gi|viec (?:gi|nao) can uu tien|uu tien (?:hom nay|viec gi)|focus today)\b",
            q,
        )
    )


def is_completion_verification_query(message: str) -> bool:
    q = fold_vi(message)
    return bool(
        re.search(
            r"\b(?:da xong het (?:chua|roi)|xong het chua|xong het roi|hoan thanh het chua|du an xong chua|xu ly xong het)\b",
            q,
        )
    )


_ROADGUARD_DOMAIN_RE = re.compile(
    r"\b(?:du an|roadguard|hoang hai|mat duong|o ga|nut |lun |drone|khao sat|tim tuyen|do phu|"
    r"nghiem thu|sua chua|goi sua|dot sua|loi mat duong|defect|defects|crew|doi thi cong|nhan su|"
    r"bao cao|timeline|nhat ky|tien do|hien truong|man hinh|mo trang|phe duyet|giam sat|chi huy truong)\b"
)


def is_general_knowledge_or_writing(message: str) -> bool:
    """Detect general knowledge, learning, technical, or writing prompts that do NOT need RoadGuard BE."""
    q = fold_vi(message)
    if not q:
        return False
    if is_writing_or_explanation_about_word(message) and not re.search(
        r"\b(?:bao cao du an|email du an|phan tich loi|loi mat duong|du an a|du an b)\b", q
    ):
        return True
    if re.search(r"\b(?:cach trinh bay|tom tat cach|nguyen tac|so sanh|phan biet)\b", q) and not re.search(
        r"\b(?:du an nay|du an hien tai|du an khac|roadguard|hoang hai|loi mat duong|drone|khao sat|sua chua|nghiem thu)\b", q
    ):
        return True
    if _ROADGUARD_DOMAIN_RE.search(q):
        return False
    # Any non-domain question of >= 2 words is a general query (not an unknown BE tool!)
    return len(q.split()) >= 2


def render_screen_context_answer(
    screen_ctx: ScreenContext | None,
    role: Role,
    selected_project_name: str | None,
) -> str:
    if screen_ctx is None:
        proj_part = f"Dự án đang chọn trên phiên Tommy: **{selected_project_name}**." if selected_project_name else "Chưa chọn dự án cụ thể trên phiên Tommy."
        return (
            f"Hiện Tommy chưa nhận được thông tin ngữ cảnh màn hình từ giao diện nên không thể đoán chính xác bạn đang mở trang nào.\n"
            f"- Thông tin đã xác minh trên phiên: vai trò **{role.value}**. {proj_part}"
        )
    parts = ["Bạn đang ở màn hình đã xác minh trên RoadGuard:"]
    if screen_ctx.page_title:
        parts.append(f"- **Trang**: {screen_ctx.page_title}")
    if screen_ctx.group_title:
        parts.append(f"- **Nhóm chức năng**: {screen_ctx.group_title}")
    if screen_ctx.pathname:
        parts.append(f"- **Đường dẫn**: `{screen_ctx.pathname}`")
    if screen_ctx.selected_entity:
        parts.append(f"- **Đối tượng đang chọn**: `{screen_ctx.selected_entity}`")
    return "\n".join(parts)


def render_deictic_entity_answer(
    screen_ctx: ScreenContext | None,
    working_ctx: ConversationWorkingContext | None,
) -> tuple[str, str]:
    """Handle 'Cái này sao lâu?' / 'Còn cái kia?' using verified screen_context (C01, C02)."""
    if screen_ctx and len(screen_ctx.candidate_entities) >= 2 and not screen_ctx.selected_entity:
        c1, c2 = screen_ctx.candidate_entities[0], screen_ctx.candidate_entities[1]
        return (
            "clarification",
            f"Trên màn hình hiện có nhiều đối tượng khả dĩ (`{c1}` và `{c2}`). Bạn muốn kiểm tra đối tượng nào trước?",
        )
    entity = (screen_ctx.selected_entity if screen_ctx else None) or (
        working_ctx.last_entity_id if working_ctx else None
    )
    if entity:
        page_note = f" tại trang **{screen_ctx.page_title}**" if (screen_ctx and screen_ctx.page_title) else ""
        return (
            "ok",
            f"Mình ghi nhận bạn đang hỏi về đối tượng **`{entity}`**{page_note}. "
            "Hiện Tommy chưa có nhật ký nguyên nhân chi tiết cho riêng đối tượng này nên không suy đoán lý do chậm; "
            "bạn có thể kiểm tra lịch sử cập nhật/nhật ký hoạt động hoặc cho mình biết bạn muốn đối chiếu hạng mục liên quan nào.",
        )
    return (
        "clarification",
        "Bạn đang nhắc đến tác vụ, lỗi hay gói sửa chữa cụ thể nào? Hãy chọn đối tượng trên màn hình hoặc nêu mã giúp mình nhé.",
    )


def render_executive_priorities(
    summary_data: dict[str, Any],
    *,
    defects_data: dict[str, Any] | None = None,
    timeline_data: dict[str, Any] | None = None,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Synthesize up to 3 evidence-based priorities without inventing deadlines (E01)."""
    read_at = str(summary_data.get("readAt") or "không rõ thời điểm")
    priorities: list[str] = []
    limitations: list[str] = []
    facts: list[dict[str, Any]] = []

    defect_items = (
        [d for d in defects_data.get("items", []) if isinstance(d, dict)]
        if isinstance(defects_data, dict) and isinstance(defects_data.get("items"), list)
        else []
    )
    open_defects = [d for d in defect_items if str(d.get("status") or "").upper() in {"OPEN", "PENDING", "IN_PROGRESS"}]
    overdue = [d for d in open_defects if d.get("overdue") is True]
    no_due = [d for d in open_defects if not d.get("dueDate")]

    if overdue:
        first = overdue[0]
        title = str(first.get("title") or first.get("defectId") or "Hạng mục quá hạn")
        due = str(first.get("dueDate") or "đã quá hạn")
        priorities.append(
            f"1. **Xử lý mục quá hạn — {title}**: đang mở và quá hạn ({due}). Hành động: rà soát vướng mắc thi công và cập nhật kế hoạch khắc phục."
        )
        facts.append({"priority": 1, "kind": "overdue", "id": first.get("defectId"), "dueDate": due})

    # Extract summary counts
    metrics = summary_data.get("metrics") if isinstance(summary_data.get("metrics"), list) else []
    open_count: int | None = None
    pending_inspection = 0
    has_unavailable = False
    for m in metrics:
        if not isinstance(m, dict):
            continue
        if m.get("availability") != "AVAILABLE":
            has_unavailable = True
            continue
        code = m.get("code")
        val = m.get("value")
        dims = m.get("dimensions") if isinstance(m.get("dimensions"), dict) else {}
        st = str(dims.get("status") or "").upper()
        if code == "defectsByStatus" and st in {"OPEN", "PENDING", "IN_PROGRESS"} and isinstance(val, (int, float)):
            open_count = (open_count or 0) + int(val)
        elif code == "repairItemsByStatus" and st in {"PENDING_INSPECTION", "PENDING_APPROVAL"} and isinstance(val, (int, float)):
            pending_inspection += int(val)

    if pending_inspection > 0 and len(priorities) < 3:
        priorities.append(
            f"{len(priorities) + 1}. **Kiểm tra {pending_inspection} hạng mục chờ nghiệm thu/duyệt**: giải tỏa điểm nghẽn đóng gói sửa chữa."
        )
        facts.append({"priority": len(priorities), "kind": "pending_inspection", "count": pending_inspection})

    if open_count is not None and open_count > 0 and len(priorities) < 3:
        no_due_note = (
            f" (trong đó có {len(no_due)} mục chưa có hạn hoàn thành — cần bổ sung hạn thay vì tự đặt)."
            if no_due
            else "."
        )
        priorities.append(
            f"{len(priorities) + 1}. **Theo dõi {open_count} lỗi mặt đường đang mở**{no_due_note}"
        )
        facts.append({"priority": len(priorities), "kind": "open_defects", "count": open_count})

    if not priorities:
        if open_count == 0:
            text = f"Trên các nguồn báo cáo đã kiểm tra (lúc {read_at}), hiện chưa ghi nhận lỗi mở hay hạng mục quá hạn nào cần xử lý gấp."
        else:
            limitations.append("insufficient_priority_signals")
            text = f"Hiện chưa đủ dữ liệu chi tiết về hạn xử lý và mức độ nghiêm trọng (đọc lúc {read_at}) để xếp hạng ưu tiên tự động."
    else:
        text = (
            f"**Các việc nên ưu tiên hôm nay** (căn cứ báo cáo lúc {read_at}):\n"
            + "\n".join(priorities[:3])
        )
        if not defect_items:
            limitations.append("ranked_from_summary_only_without_item_deadlines")
            text += "\n\n*Lưu ý*: Xếp hạng dựa trên số liệu tổng hợp; chưa có danh sách hạn xử lý chi tiết từng hạng mục nên không tự đặt hạn."
        elif has_unavailable:
            limitations.append("partial_summary_metrics_unavailable")
            text += "\n\n*Lưu ý*: Một số chỉ số báo cáo tổng hợp hiện chưa đủ dữ liệu khả dụng (UNAVAILABLE)."
    return text, facts, limitations


def render_completion_check(summary_data: dict[str, Any]) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Verify whether project is finished and politely counter false assumptions with data (D08)."""
    read_at = str(summary_data.get("readAt") or "không rõ thời điểm")
    metrics = summary_data.get("metrics") if isinstance(summary_data.get("metrics"), list) else []
    total: int | None = None
    open_cnt = 0
    has_open = False
    pending_insp = 0
    for m in metrics:
        if not isinstance(m, dict) or m.get("availability") != "AVAILABLE":
            continue
        code = m.get("code")
        val = m.get("value")
        dims = m.get("dimensions") if isinstance(m.get("dimensions"), dict) else {}
        st = str(dims.get("status") or "").upper()
        if code == "projectDistinctDefects" and isinstance(val, (int, float)):
            total = int(val)
        elif code == "defectsByStatus" and st in {"OPEN", "PENDING", "IN_PROGRESS", "NEW", "ASSIGNED"} and isinstance(val, (int, float)):
            open_cnt += int(val)
            has_open = True
        elif code == "repairItemsByStatus" and st in {"PENDING_INSPECTION", "PENDING_APPROVAL"} and isinstance(val, (int, float)):
            pending_insp += int(val)

    if has_open and open_cnt > 0:
        extra = f" và **{pending_insp}** hạng mục đang chờ nghiệm thu" if pending_insp > 0 else ""
        total_note = f" (trên tổng {total} lỗi)" if total is not None else ""
        text = (
            f"Dự án **chưa xong hết** theo số liệu báo cáo lúc {read_at}: hiện vẫn còn **{open_cnt} lỗi đang mở**{total_note}{extra}.\n"
            "*Giới hạn kiểm tra*: Đánh giá này dựa trên thống kê lỗi/hạng mục sửa chữa từ báo cáo tổng hợp; các điều kiện đóng dự án khác (hồ sơ nghiệm thu, ký số) cần đối chiếu thêm tại màn hình Nghiệm thu."
        )
        return text, [{"open_defects": open_cnt, "total_defects": total, "pending_inspection": pending_insp}], ["summary_scope_only"]
    if total == 0:
        return (
            f"Theo báo cáo tổng hợp lúc {read_at}, hiện ghi nhận **0 lỗi mặt đường** đang mở. "
            "Tuy nhiên, để khẳng định dự án đã hoàn tất toàn bộ vẫn cần xác nhận hồ sơ nghiệm thu và đóng gói tại màn hình Nghiệm thu.",
            [{"total_defects": 0}],
            ["summary_scope_only"],
        )
    return (
        f"Hiện chưa đủ dữ liệu trạng thái lỗi/nghiệm thu tại thời điểm {read_at} để khẳng định dự án đã xong hết hay chưa.",
        [],
        ["incomplete_completion_data"],
    )


def build_live_trace(
    *,
    trace_id: str,
    requested_mode: str,
    effective_mode: str,
    source_types: list[str],
    stages: list[str],
    tool_decision_reason: str,
    model_decision_reason: str,
    model_attempted_calls: int,
    model_completed_calls: int,
    result_code: str,
    data_coverage: str,
    final_response_origin: str,
    latency_ms: float,
    cost_vnd: float | None,
    cost_status: str,
) -> dict[str, Any]:
    """Redacted developer trace (Section 3.4): zero raw prompts, tokens, PII, or raw payloads."""
    return {
        "trace_id": trace_id,
        "version": f"{CONTRACT_VERSION}-level3",
        "requested_mode": requested_mode,
        "effective_mode": effective_mode,
        "source_types": source_types,
        "stages": stages,
        "tool_decision_reason": tool_decision_reason,
        "model_decision_reason": model_decision_reason,
        "model_attempted_calls": model_attempted_calls,
        "model_completed_calls": model_completed_calls,
        "result_code": result_code,
        "data_coverage": data_coverage,
        "final_response_origin": final_response_origin,
        "latency_ms": latency_ms,
        "cost_vnd": cost_vnd,
        "cost_status": cost_status,
    }
