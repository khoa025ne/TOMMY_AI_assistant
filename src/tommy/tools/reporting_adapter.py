"""Fail-closed Reporting Adapter V1 for RoadGuard BE commit 9cfadaa06.

Locks HTTP method (GET), hostname, base path, path templates, metrics, and cursor syntax
in server code. Live network execution is disabled by default; offline tests use MockTransport.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from time import monotonic
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
from pydantic import Field, ValidationError

from tommy.config import APPROVED_BE_BASE_URL, IntegrationProfile
from tommy.contracts.common import (
    ErrorCode,
    Identifier,
    Provenance,
    Role,
    SafeError,
    Scope,
    VerifiedContext,
    WireModel,
)
from tommy.contracts.tools import OperationStatus

ALLOWED_HOST = "roadguardsystem.tail79aea8.ts.net"
ALLOWED_BASE_PATH = "/api/v1"
ALLOWED_METHOD = "GET"
DEFAULT_PAGE_SIZE = 20
MAX_REPORT_BYTES = 262_144
DEFAULT_TIMEOUT_S = 5.0

ALLOWED_METRICS = frozenset(
    {
        "defects_total",
        "defects_open",
        "defects_repaired",
        "repair_packages_pending",
        "repair_packages_accepted",
        "coverage_ratio",
        "field_tasks_pending",
        "drone_missions_completed",
    }
)
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_CURSOR_RE = re.compile(r"^[A-Za-z0-9_.:=-]{1,256}$")


class ReportAvailability(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNAVAILABLE = "UNAVAILABLE"


class ReportSourceRef(WireModel):
    source_id: Identifier
    locator: str = Field(min_length=1, max_length=256)
    definition_version: str = Field(min_length=1, max_length=64)


class ReportMetric(WireModel):
    metric: str = Field(min_length=1, max_length=64)
    value: float | int | None = None
    unit: str | None = Field(default=None, max_length=32)
    numerator: float | int | None = None
    denominator: float | int | None = None
    availability: ReportAvailability = ReportAvailability.COMPLETE
    reason_codes: tuple[str, ...] = ()


class ReportSummary(WireModel):
    project_id: Identifier
    availability: ReportAvailability
    reason_codes: tuple[str, ...] = ()
    metrics: tuple[ReportMetric, ...] = ()
    source_references: tuple[ReportSourceRef, ...] = ()
    read_timestamp: datetime
    scope: Scope
    provenance: Provenance


class ReportItem(WireModel):
    item_id: Identifier
    entity_type: str = Field(min_length=1, max_length=64)
    status: str = Field(min_length=1, max_length=64)
    value: float | int | None = None
    unit: str | None = Field(default=None, max_length=32)


class ReportItemsPage(WireModel):
    project_id: Identifier
    metric: str = Field(min_length=1, max_length=64)
    availability: ReportAvailability
    reason_codes: tuple[str, ...] = ()
    items: tuple[ReportItem, ...] = ()
    observed_count: int = Field(ge=0)
    total_count: int | None = Field(default=None, ge=0)
    page_size: int = Field(ge=1, le=100)
    has_more: bool = False
    next_cursor: str | None = Field(default=None, max_length=256)
    source_references: tuple[ReportSourceRef, ...] = ()
    read_timestamp: datetime
    scope: Scope
    provenance: Provenance


class TimelineEventItem(WireModel):
    event_id: Identifier
    event_type: str = Field(min_length=1, max_length=64)
    occurred_at: datetime
    summary: str = Field(min_length=1, max_length=256)


class ReportTimelinePage(WireModel):
    project_id: Identifier
    aggregate_type: str = "Project"
    aggregate_id: Identifier
    availability: ReportAvailability
    reason_codes: tuple[str, ...] = ()
    events: tuple[TimelineEventItem, ...] = ()
    observed_count: int = Field(ge=0)
    total_count: int | None = Field(default=None, ge=0)
    page_size: int = Field(ge=1, le=100)
    has_more: bool = False
    next_cursor: str | None = Field(default=None, max_length=256)
    source_references: tuple[ReportSourceRef, ...] = ()
    read_timestamp: datetime
    scope: Scope
    provenance: Provenance


class ReportingResult(WireModel):
    status: OperationStatus
    summary: ReportSummary | None = None
    items_page: ReportItemsPage | None = None
    timeline_page: ReportTimelinePage | None = None
    error: SafeError | None = None


def validate_egress_url(url: str, *, allowed_host: str = ALLOWED_HOST) -> str:
    """SSRF prevention & strict egress allowlist: HTTPS, exact hostname, no IP/userinfo/path escape."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError("egress requires HTTPS")
    if parts.username or parts.password:
        raise ValueError("egress URL must not contain userinfo")
    host = (parts.hostname or "").lower()
    if not host or host != allowed_host.lower():
        raise ValueError("egress host is not on allowlist")
    try:
        ipaddress.ip_address(host)
        raise ValueError("literal IP egress is forbidden")
    except ValueError as exc:
        if "literal IP" in str(exc):
            raise
    if ".." in parts.path or not parts.path.startswith(ALLOWED_BASE_PATH + "/"):
        raise ValueError("egress path outside allowlisted base path")
    return url


@dataclass
class CircuitBreaker:
    """Fail-fast circuit breaker protecting Tommy from cascading upstream failures."""

    failure_threshold: int = 3
    recovery_timeout_s: float = 30.0
    clock: Callable[[], float] = monotonic
    _consecutive_failures: int = 0
    _opened_at: float | None = None

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self.clock() - self._opened_at >= self.recovery_timeout_s:
            return "half_open"
        return "open"

    def allow(self) -> bool:
        return self.state != "open"

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.failure_threshold:
            self._opened_at = self.clock()


def _fail(code: ErrorCode, message: str, *, retryable: bool = False) -> ReportingResult:
    status = OperationStatus.UNAVAILABLE if code in {
        ErrorCode.UNCONFIGURED, ErrorCode.UPSTREAM_UNAVAILABLE, ErrorCode.TIMEOUT, ErrorCode.RATE_LIMITED,
    } else OperationStatus.ERROR
    return ReportingResult(
        status=status,
        error=SafeError(code=code, safe_message=message, retryable=retryable),
    )


def _authorize(context: VerifiedContext, project_id: str) -> ReportingResult | None:
    if context.actor.role not in {Role.PM, Role.SUP}:
        return _fail(ErrorCode.FORBIDDEN, "Vai trò không được phép đọc báo cáo.")
    if not _PROJECT_ID_RE.fullmatch(project_id):
        return _fail(ErrorCode.INVALID_REQUEST, "Mã dự án không hợp lệ.")
    if context.scope.project_id != project_id or project_id not in context.actor.permitted_project_ids:
        return _fail(ErrorCode.FORBIDDEN, "Dự án nằm ngoài phạm vi phiên đã xác minh.")
    return None


def _parse_sources(raw: object) -> tuple[ReportSourceRef, ...]:
    if not isinstance(raw, list):
        return ()
    refs = []
    for item in raw[:20]:
        if isinstance(item, dict):
            refs.append(
                ReportSourceRef(
                    source_id=str(item.get("sourceId") or item.get("source_id") or "be-reporting"),
                    locator=str(item.get("locator") or "/api/v1/projects/reports"),
                    definition_version=str(item.get("definitionVersion") or item.get("definition_version") or "9cfadaa06"),
                )
            )
    return tuple(refs)


def _parse_datetime(raw: object) -> datetime:
    if isinstance(raw, str):
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return datetime.now(UTC)


class ReportingAdapterV1:
    """Server-locked read-only adapter for the 3 RoadGuard BE ReportingController GET endpoints."""

    def __init__(
        self,
        *,
        profile: IntegrationProfile = IntegrationProfile.OFFLINE_DEMO,
        live_enabled: bool = False,
        base_url: str = APPROVED_BE_BASE_URL,
        transport: httpx.MockTransport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        circuit_breaker: CircuitBreaker | None = None,
        is_session_active: Callable[[str], bool] | None = None,
    ) -> None:
        self._profile = profile
        self._live_enabled = live_enabled
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout_s = timeout_s
        self._cb = circuit_breaker or CircuitBreaker()
        self._is_session_active = is_session_active

    def _provenance(self, context: VerifiedContext) -> Provenance:
        return Provenance.DEMO if (context.actor.demo or self._transport is not None) else Provenance.VERIFIED

    async def _fetch_json(
        self, context: VerifiedContext, path: str, query_params: dict[str, str] | None = None
    ) -> tuple[dict[str, Any] | None, ReportingResult | None]:
        # Fail-closed gate: never allow real BE calls unless explicitly approved in BE_QA profile.
        if self._transport is None:
            if self._profile != IntegrationProfile.BE_QA or not self._live_enabled:
                return None, _fail(
                    ErrorCode.UNCONFIGURED,
                    "Reporting adapter đang ở chế độ fail-closed (chưa phê duyệt BE live).",
                )
        if self._is_session_active is not None and not self._is_session_active(context.actor.session_id):
            return None, _fail(ErrorCode.UNAUTHENTICATED, "Phiên làm việc đã bị thu hồi.")
        if not self._cb.allow():
            return None, _fail(
                ErrorCode.UPSTREAM_UNAVAILABLE,
                "Reporting circuit breaker đang mở do lỗi upstream liên tiếp.",
                retryable=True,
            )

        url = f"{self._base_url}{path}"
        if query_params:
            url = f"{url}?{urlencode(query_params)}"
        try:
            validate_egress_url(url)
        except ValueError:
            return None, _fail(ErrorCode.FORBIDDEN, "Đích truy vấn bị chặn bởi egress allowlist.")

        body = bytearray()
        try:
            async with (
                asyncio.timeout(self._timeout_s),
                httpx.AsyncClient(
                    transport=self._transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=self._timeout_s,
                ) as client,
            ):
                async with client.stream(
                    ALLOWED_METHOD,
                    url,
                    headers={"accept": "application/json", "accept-encoding": "identity"},
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        self._cb.record_failure()
                        return None, _fail(ErrorCode.FORBIDDEN, "Chặn redirect không được phép.")
                    if response.status_code == 401:
                        return None, _fail(ErrorCode.UNAUTHENTICATED, "Phiên BE chưa được xác thực.")
                    if response.status_code == 403:
                        return None, _fail(ErrorCode.FORBIDDEN, "Không có quyền đọc báo cáo dự án này.")
                    if response.status_code == 404:
                        return None, _fail(ErrorCode.NOT_FOUND, "Không tìm thấy báo cáo dự án.")
                    if response.status_code == 429:
                        self._cb.record_failure()
                        return None, _fail(ErrorCode.RATE_LIMITED, "BE giới hạn tần suất truy vấn.", retryable=True)
                    if not response.is_success:
                        self._cb.record_failure()
                        return None, _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Dịch vụ báo cáo tạm thời lỗi.", retryable=True)

                    declared = response.headers.get("content-length")
                    if declared is not None:
                        try:
                            if int(declared) > MAX_REPORT_BYTES:
                                return None, _fail(ErrorCode.PAYLOAD_TOO_LARGE, "Phản hồi báo cáo vượt giới hạn.")
                        except ValueError:
                            pass
                    async for chunk in response.aiter_bytes(chunk_size=16_384):
                        if len(body) + len(chunk) > MAX_REPORT_BYTES:
                            return None, _fail(ErrorCode.PAYLOAD_TOO_LARGE, "Phản hồi báo cáo vượt giới hạn.")
                        body.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            self._cb.record_failure()
            return None, _fail(ErrorCode.TIMEOUT, "Hết thời gian chờ báo cáo BE.", retryable=True)
        except httpx.RequestError:
            self._cb.record_failure()
            return None, _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Không kết nối được dịch vụ báo cáo.", retryable=True)

        try:
            parsed = json.loads(bytes(body).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._cb.record_failure()
            return None, _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Dữ liệu báo cáo không đúng định dạng JSON.")
        if not isinstance(parsed, dict):
            self._cb.record_failure()
            return None, _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Phản hồi báo cáo không phải đối tượng JSON.")
        self._cb.record_success()
        return parsed, None

    async def get_summary(self, context: VerifiedContext, project_id: str) -> ReportingResult:
        if denied := _authorize(context, project_id):
            return denied
        safe_id = quote(project_id, safe="")
        data, err = await self._fetch_json(context, f"/projects/{safe_id}/reports/summary")
        if err is not None or data is None:
            return err or _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Thiếu dữ liệu báo cáo.")
        try:
            raw_metrics = data.get("metrics") or []
            metrics = tuple(
                ReportMetric(
                    metric=str(m["metric"]),
                    value=m.get("value"),
                    unit=m.get("unit"),
                    numerator=m.get("numerator"),
                    denominator=m.get("denominator"),
                    availability=ReportAvailability(str(m.get("availability", "COMPLETE"))),
                    reason_codes=tuple(str(r) for r in (m.get("reasonCodes") or m.get("reason_codes") or ())),
                )
                for m in raw_metrics
                if isinstance(m, dict) and "metric" in m
            )
            summary = ReportSummary(
                project_id=project_id,
                availability=ReportAvailability(str(data.get("availability", "COMPLETE"))),
                reason_codes=tuple(str(r) for r in (data.get("reasonCodes") or data.get("reason_codes") or ())),
                metrics=metrics,
                source_references=_parse_sources(data.get("sourceRefs") or data.get("source_references")),
                read_timestamp=_parse_datetime(data.get("readAt") or data.get("read_timestamp")),
                scope=context.scope,
                provenance=self._provenance(context),
            )
        except (KeyError, ValueError, ValidationError):
            return _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Dữ liệu summary không khớp hợp đồng.")
        return ReportingResult(status=OperationStatus.SUCCESS, summary=summary)

    async def get_items(
        self,
        context: VerifiedContext,
        project_id: str,
        metric: str,
        *,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> ReportingResult:
        if denied := _authorize(context, project_id):
            return denied
        if metric not in ALLOWED_METRICS:
            return _fail(ErrorCode.INVALID_REQUEST, "Metric không nằm trong danh mục cho phép.")
        if cursor is not None and not _CURSOR_RE.fullmatch(cursor):
            return _fail(ErrorCode.INVALID_REQUEST, "Con trỏ phân trang không hợp lệ.")
        if not 1 <= page_size <= 100:
            return _fail(ErrorCode.INVALID_REQUEST, "Kích thước trang không hợp lệ.")

        params = {"metric": metric, "pageSize": str(page_size)}
        if cursor is not None:
            params["cursor"] = cursor
        safe_id = quote(project_id, safe="")
        data, err = await self._fetch_json(context, f"/projects/{safe_id}/reports/items", params)
        if err is not None or data is None:
            return err or _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Thiếu dữ liệu danh mục báo cáo.")
        try:
            raw_items = data.get("items") or []
            items = tuple(
                ReportItem(
                    item_id=str(it["itemId"] if "itemId" in it else it["item_id"]),
                    entity_type=str(it.get("entityType") or it.get("entity_type") or "unknown"),
                    status=str(it.get("status") or "unknown"),
                    value=it.get("value"),
                    unit=it.get("unit"),
                )
                for it in raw_items
                if isinstance(it, dict)
            )
            raw_total = data.get("totalCount") if "totalCount" in data else data.get("total_count")
            total_count = int(raw_total) if isinstance(raw_total, int) and not isinstance(raw_total, bool) else None
            page = ReportItemsPage(
                project_id=project_id,
                metric=metric,
                availability=ReportAvailability(str(data.get("availability", "COMPLETE"))),
                reason_codes=tuple(str(r) for r in (data.get("reasonCodes") or data.get("reason_codes") or ())),
                items=items,
                observed_count=len(items),
                total_count=total_count,
                page_size=page_size,
                has_more=bool(data.get("hasMore") if "hasMore" in data else data.get("has_more", False)),
                next_cursor=data.get("nextCursor") if "nextCursor" in data else data.get("next_cursor"),
                source_references=_parse_sources(data.get("sourceRefs") or data.get("source_references")),
                read_timestamp=_parse_datetime(data.get("readAt") or data.get("read_timestamp")),
                scope=context.scope,
                provenance=self._provenance(context),
            )
        except (KeyError, ValueError, ValidationError):
            return _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Dữ liệu items không khớp hợp đồng.")
        return ReportingResult(status=OperationStatus.SUCCESS, items_page=page)

    async def get_timeline(
        self,
        context: VerifiedContext,
        project_id: str,
        *,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> ReportingResult:
        if denied := _authorize(context, project_id):
            return denied
        if cursor is not None and not _CURSOR_RE.fullmatch(cursor):
            return _fail(ErrorCode.INVALID_REQUEST, "Con trỏ phân trang không hợp lệ.")
        if not 1 <= page_size <= 100:
            return _fail(ErrorCode.INVALID_REQUEST, "Kích thước trang không hợp lệ.")

        params = {
            "aggregateType": "Project",
            "aggregateId": project_id,
            "pageSize": str(page_size),
        }
        if cursor is not None:
            params["cursor"] = cursor
        safe_id = quote(project_id, safe="")
        data, err = await self._fetch_json(context, f"/projects/{safe_id}/reports/timeline", params)
        if err is not None or data is None:
            return err or _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Thiếu dữ liệu timeline báo cáo.")
        try:
            raw_events = data.get("events") or data.get("items") or []
            events = tuple(
                TimelineEventItem(
                    event_id=str(ev["eventId"] if "eventId" in ev else ev["event_id"]),
                    event_type=str(ev.get("eventType") or ev.get("event_type") or "event"),
                    occurred_at=_parse_datetime(ev.get("occurredAt") or ev.get("occurred_at")),
                    summary=str(ev.get("summary") or "Sự kiện dự án"),
                )
                for ev in raw_events
                if isinstance(ev, dict)
            )
            raw_total = data.get("totalCount") if "totalCount" in data else data.get("total_count")
            total_count = int(raw_total) if isinstance(raw_total, int) and not isinstance(raw_total, bool) else None
            page = ReportTimelinePage(
                project_id=project_id,
                aggregate_type="Project",
                aggregate_id=project_id,
                availability=ReportAvailability(str(data.get("availability", "PARTIAL"))),
                reason_codes=tuple(str(r) for r in (data.get("reasonCodes") or data.get("reason_codes") or ())),
                events=events,
                observed_count=len(events),
                total_count=total_count,
                page_size=page_size,
                has_more=bool(data.get("hasMore") if "hasMore" in data else data.get("has_more", False)),
                next_cursor=data.get("nextCursor") if "nextCursor" in data else data.get("next_cursor"),
                source_references=_parse_sources(data.get("sourceRefs") or data.get("source_references")),
                read_timestamp=_parse_datetime(data.get("readAt") or data.get("read_timestamp")),
                scope=context.scope,
                provenance=self._provenance(context),
            )
        except (KeyError, ValueError, ValidationError):
            return _fail(ErrorCode.UPSTREAM_UNAVAILABLE, "Dữ liệu timeline không khớp hợp đồng.")
        return ReportingResult(status=OperationStatus.SUCCESS, timeline_page=page)
