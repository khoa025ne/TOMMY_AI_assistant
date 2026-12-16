from collections.abc import Callable
from datetime import UTC, datetime

from tommy.contracts.common import ErrorCode, SafeError, Scope
from tommy.contracts.tools import OperationStatus, ToolName, ToolResult

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


_ERRORS: dict[ErrorCode, tuple[OperationStatus, str, bool]] = {
    ErrorCode.INVALID_REQUEST: (OperationStatus.ERROR, "Yêu cầu công cụ không hợp lệ.", False),
    ErrorCode.FORBIDDEN: (OperationStatus.FORBIDDEN, "Hồ sơ hoặc thao tác ngoài phạm vi.", False),
    ErrorCode.STALE_CONTEXT: (OperationStatus.FORBIDDEN, "Ngữ cảnh đã thay đổi.", False),
    ErrorCode.UNSUPPORTED: (
        OperationStatus.UNAVAILABLE,
        "Thao tác chưa có dữ liệu phù hợp.",
        False,
    ),
    ErrorCode.UNCONFIGURED: (OperationStatus.UNAVAILABLE, "Chức năng chưa được cấu hình.", False),
    ErrorCode.CONFLICT: (OperationStatus.ERROR, "Mã gọi đã dùng cho nội dung khác.", False),
    ErrorCode.BUDGET_EXHAUSTED: (OperationStatus.ERROR, "Đã hết lượt gọi công cụ.", False),
    ErrorCode.CANCELLED: (OperationStatus.ERROR, "Lượt yêu cầu đã hủy.", False),
    ErrorCode.NOT_FOUND: (OperationStatus.ERROR, "Không tìm thấy hồ sơ trong phạm vi.", False),
    ErrorCode.TIMEOUT: (OperationStatus.ERROR, "Nguồn dữ liệu quá thời gian chờ.", True),
    ErrorCode.RATE_LIMITED: (OperationStatus.ERROR, "Nguồn dữ liệu đang giới hạn lượt đọc.", True),
    ErrorCode.UPSTREAM_UNAVAILABLE: (
        OperationStatus.ERROR,
        "Nguồn dữ liệu chưa trả kết quả hợp lệ.",
        True,
    ),
    ErrorCode.INTERNAL: (OperationStatus.ERROR, "Công cụ chưa thể xử lý yêu cầu.", False),
}


def safe_error(code: ErrorCode) -> tuple[OperationStatus, SafeError]:
    status, message, retryable = _ERRORS.get(code, _ERRORS[ErrorCode.INTERNAL])
    return status, SafeError(code=code, safe_message=message, retryable=retryable)


def failure(
    call_id: str, name: ToolName, scope: Scope, now: datetime, code: ErrorCode
) -> ToolResult:
    status, error = safe_error(code)
    return ToolResult(
        call_id=call_id,
        name=name,
        scope=scope,
        as_of=now,
        status=status,
        error=error,
    )
