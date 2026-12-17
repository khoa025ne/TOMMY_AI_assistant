"""Real RoadGuard BE Authentication Subsystem (3 POST) & 8 Approved Read-Only GET Tools.

- Auth POSTs (/auth/login, /auth/refresh with single-flight, /auth/logout) belong strictly
  to the authentication subsystem, never exposed as model tools.
- Business operations are strictly locked to the 8 leader-approved GET endpoints.
- JWTs remain strictly server-side in memory; browser UI receives an opaque session ID only.
- Integrates ScopedContextCache + ConversationWorkingContext with full invalidation on
  logout, 401 final, account switch, or project switch.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from secrets import token_urlsafe
from typing import Any
from uuid import UUID, uuid4

import httpx

from tommy.config import APPROVED_BE_BASE_URL
from tommy.contracts.common import ActorContext, Role, Scope, VerifiedContext
from tommy.core.context_engine import ScopedContextCache
from tommy.intelligence.semantic_metrics import ConversationWorkingContext
from tommy.tools.reporting_adapter import CircuitBreaker, validate_egress_url

MAX_BE_RESPONSE_BYTES = 2 * 1024 * 1024
APPROVED_GET_ROUTES: dict[str, str] = {
    "projects": "/projects",
    "overviews": "/projects/overviews",
    "summary": "/projects/{p}/reports/summary",
    "items": "/projects/{p}/reports/items",
    "timeline": "/projects/{p}/reports/timeline",
    "defects": "/projects/{p}/defects",
    "defect": "/projects/{p}/defects/{d}",
    "eligibility": "/projects/{p}/repair-packages/eligibility",
}
APPROVED_GET_PARAMS: dict[str, frozenset[str]] = {
    "projects": frozenset({"limit", "cursor"}),
    "overviews": frozenset({"ids"}),
    "summary": frozenset({"from", "to", "routeVersionId", "segmentSetId", "segmentIds"}),
    "items": frozenset({"metric", "pageSize", "cursor", "from", "to", "routeVersionId", "segmentSetId", "segmentIds"}),
    "timeline": frozenset({"aggregateType", "aggregateId", "pageSize", "cursor"}),
    "defects": frozenset({"pageSize", "cursor", "status", "type", "segmentId"}),
    "defect": frozenset(),
    "eligibility": frozenset({"defectId"}),
}
PM_ONLY_OPERATIONS = frozenset({"defects", "defect"})


class LiveBEError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.safe_message = message


def _valid_uuid(raw: object) -> str:
    try:
        parsed = UUID(str(raw))
        if parsed.int == 0:
            raise ValueError
        return str(parsed)
    except (ValueError, TypeError, AttributeError):
        raise LiveBEError(400, "invalid_request", "Mã định danh UUID không hợp lệ.") from None


def _role_from_be(raw_role: object) -> Role:
    val = str(raw_role or "").upper()
    if val in {"PM", "PROJECT_MANAGER"}:
        return Role.PM
    if val in {"SUP", "SUPERVISOR"}:
        return Role.SUP
    raise LiveBEError(403, "forbidden", "Vai trò tài khoản không thuộc phạm vi PM/SUP của Tommy.")


@dataclass
class LiveSessionRecord:
    opaque_token: str
    actor_id: str
    display_name: str
    role: Role
    access_token: str
    refresh_token: str
    permitted_projects: dict[str, str] = field(default_factory=dict)  # uuid -> name
    selected_project_id: str | None = None
    revision: int = 0
    revoked: bool = False
    expires_at: datetime | None = None
    refresh_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    working_context: ConversationWorkingContext | None = None

    def to_verified_context(self, conversation_id: str) -> VerifiedContext:
        actor = ActorContext(
            actor_id=self.actor_id,
            display_name=self.display_name,
            role=self.role,
            permitted_project_ids=tuple(sorted(self.permitted_projects.keys())),
            session_id=self.opaque_token[:24],
            demo=False,
        )
        scope = Scope(
            conversation_id=conversation_id,
            project_id=self.selected_project_id,
            revision=self.revision,
        )
        return VerifiedContext(actor=actor, scope=scope, verified_at=datetime.now(UTC))


class LiveRoadGuardGateway:
    """Server-side JWT session authority + 8 approved GET tools with single-flight refresh."""

    def __init__(
        self,
        *,
        base_url: str = APPROVED_BE_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout_s = timeout_s
        self._sessions: dict[str, LiveSessionRecord] = {}
        self._cache: ScopedContextCache[dict[str, Any]] = ScopedContextCache(max_entries=256, ttl_s=45.0)
        self._cb = CircuitBreaker(failure_threshold=4, recovery_timeout_s=30.0)

    def register_delegated_session(
        self,
        *,
        actor_id: str,
        display_name: str,
        raw_role: object,
        projects: list[dict[str, Any]],
        delegated_access_token: str = "",
        selected_project_id: str | None = None,
        expires_at: datetime | None = None,
    ) -> LiveSessionRecord:
        """Register a server-to-server SSO session issued by RoadGuard BE (never accepts client-asserted roles)."""
        role = _role_from_be(raw_role)
        clean_actor = str(actor_id or "").strip()
        if not clean_actor or len(clean_actor) > 128 or any(ord(ch) < 32 for ch in clean_actor):
            raise LiveBEError(400, "invalid_request", "actor_id từ phiên RoadGuard không hợp lệ.")
        clean_name = str(display_name or clean_actor).strip()
        if len(clean_name) > 128 or any(ord(ch) < 32 for ch in clean_name):
            raise LiveBEError(400, "invalid_request", "display_name từ phiên RoadGuard không hợp lệ.")
        permitted: dict[str, str] = {}
        for item in projects:
            pid = _valid_uuid(item.get("projectId") or item.get("id"))
            pname = str(item.get("name") or pid).strip()
            permitted[pid] = pname
        chosen: str | None = None
        if selected_project_id:
            valid_sel = _valid_uuid(selected_project_id)
            if valid_sel not in permitted:
                raise LiveBEError(403, "forbidden", "Dự án được chọn không nằm trong phạm vi quyền của tài khoản.")
            chosen = valid_sel
        opaque = f"rg_{token_urlsafe(32)}"
        rec = LiveSessionRecord(
            opaque_token=opaque,
            actor_id=clean_actor,
            display_name=clean_name,
            role=role,
            access_token=str(delegated_access_token or ""),
            refresh_token="",
            permitted_projects=permitted,
            selected_project_id=chosen,
            expires_at=expires_at,
        )
        self._sessions[opaque] = rec
        return rec

    def revoke_delegated_session(self, opaque_token: str) -> bool:
        """Immediately revoke a registered Tommy SSO session and invalidate its cache."""
        rec = self._sessions.pop(opaque_token, None)
        if rec is None:
            return False
        rec.revoked = True
        rec.access_token = ""
        rec.refresh_token = ""
        self._cache.invalidate_session(rec.opaque_token[:24])
        return True

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self._timeout_s, connect=10.0),
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        )

    async def _wire(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        bearer: str | None = None,
        idem: str | None = None,
    ) -> tuple[int, Any]:
        if method not in {"GET", "POST"} or not path.startswith("/") or ".." in path or "?" in path or "#" in path:
            raise LiveBEError(403, "forbidden", "Đường dẫn BE không hợp lệ.")
        if method == "POST" and path not in {"/auth/login", "/auth/refresh", "/auth/logout"}:
            raise LiveBEError(403, "forbidden", "Tommy V1 chỉ cho phép 3 POST xác thực, cấm mọi mutation nghiệp vụ.")
        url = f"{self._base_url}{path}"
        try:
            validate_egress_url(url)
        except ValueError:
            raise LiveBEError(403, "forbidden", "URL bị chặn bởi egress allowlist.") from None
        if not self._cb.allow() and path != "/auth/logout":
            raise LiveBEError(503, "upstream_unavailable", "Circuit breaker đang mở do BE lỗi liên tiếp.")

        headers: dict[str, str] = {}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if idem:
            headers["Idempotency-Key"] = idem

        try:
            async with self._client() as client:
                async with client.stream(method, url, params=params, json=body, headers=headers) as resp:
                    status = resp.status_code
                    if status in {301, 302, 303, 307, 308}:
                        self._cb.record_failure()
                        raise LiveBEError(403, "forbidden", "Chặn redirect từ BE.")
                    if status == 204:
                        self._cb.record_success()
                        return 204, None
                    if status != 200:
                        if status >= 500:
                            self._cb.record_failure()
                        err_buf = bytearray()
                        async for chunk in resp.aiter_bytes(chunk_size=4096):
                            err_buf.extend(chunk)
                            if len(err_buf) >= 4096:
                                break
                        err_meta: dict[str, str] = {}
                        try:
                            raw_err = json.loads(bytes(err_buf).decode("utf-8"))
                            if isinstance(raw_err, dict):
                                for key in ("code", "title", "correlationId"):
                                    val = raw_err.get(key)
                                    if isinstance(val, str) and val.strip():
                                        err_meta[key] = "".join(c for c in val.strip() if c.isprintable())[:80]
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            pass
                        return status, (err_meta or None)
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes(chunk_size=16_384):
                        buf.extend(chunk)
                        if len(buf) > MAX_BE_RESPONSE_BYTES:
                            raise LiveBEError(502, "payload_too_large", "Phản hồi BE vượt giới hạn 2 MiB.")
                    self._cb.record_success()
                    return 200, json.loads(bytes(buf).decode("utf-8"))
        except LiveBEError:
            raise
        except (TimeoutError, httpx.TimeoutException):
            self._cb.record_failure()
            raise LiveBEError(504, "timeout", "Hết thời gian chờ RoadGuard BE.") from None
        except (httpx.HTTPError, UnicodeDecodeError, json.JSONDecodeError):
            self._cb.record_failure()
            raise LiveBEError(502, "upstream_unavailable", "Không thể đọc dữ liệu hợp lệ từ RoadGuard BE.") from None

    async def login(self, email: str, password: str) -> LiveSessionRecord:
        status, obj = await self._wire("POST", "/auth/login", body={"email": email.strip(), "password": password})
        if status != 200 or not isinstance(obj, dict):
            be_code = str(obj.get("code") or "") if isinstance(obj, dict) else ""
            suffix = f" — {be_code}" if be_code else ""
            if status == 401:
                raise LiveBEError(
                    401,
                    "unauthenticated",
                    f"RoadGuard BE từ chối đăng nhập: sai email/mật khẩu hoặc tài khoản không tồn tại (HTTP 401{suffix}).",
                )
            if status in {400, 422}:
                raise LiveBEError(400, "invalid_request", f"Thông tin đăng nhập không hợp lệ (HTTP {status}{suffix}).")
            if status == 403:
                raise LiveBEError(403, "forbidden", f"Tài khoản không có quyền truy cập RoadGuard BE (HTTP 403{suffix}).")
            if status == 429:
                raise LiveBEError(
                    429, "rate_limited", f"Thử đăng nhập quá nhiều lần, vui lòng đợi một lát (HTTP 429{suffix})."
                )
            raise LiveBEError(502, "upstream_unavailable", f"RoadGuard BE gặp sự cố khi đăng nhập (HTTP {status}{suffix}).")
        if obj.get("mustChangePassword") is not False:
            raise LiveBEError(403, "forbidden", "Tài khoản yêu cầu đổi mật khẩu trước khi sử dụng.")
        if obj.get("tokenType") != "Bearer":
            raise LiveBEError(502, "upstream_unavailable", "Hợp đồng token không hợp lệ.")
        user = obj.get("user")
        if not isinstance(user, dict):
            raise LiveBEError(502, "upstream_unavailable", "Thiếu thông tin người dùng từ BE.")
        actor_id = _valid_uuid(user.get("id"))
        role = _role_from_be(user.get("role"))
        access, refresh = obj.get("accessToken"), obj.get("refreshToken")
        if not (isinstance(access, str) and access and isinstance(refresh, str) and refresh):
            raise LiveBEError(502, "upstream_unavailable", "Token trả về từ BE không hợp lệ.")

        opaque = "rg_" + token_urlsafe(32)
        display_name = str(user.get("displayName") or user.get("fullName") or user.get("email") or role.value)
        rec = LiveSessionRecord(
            opaque_token=opaque,
            actor_id=actor_id,
            display_name=display_name,
            role=role,
            access_token=access,
            refresh_token=refresh,
        )
        self._sessions[opaque] = rec
        # Load initial permitted project list from BE
        await self.call_get(opaque, "projects")
        return rec

    def get_session(self, opaque_token: str) -> LiveSessionRecord:
        rec = self._sessions.get(opaque_token)
        if rec is None or rec.revoked:
            raise LiveBEError(401, "unauthenticated", "Phiên làm việc không hợp lệ hoặc đã đăng xuất.")
        if rec.expires_at is not None and datetime.now(UTC) >= rec.expires_at:
            self._sessions.pop(opaque_token, None)
            self._clear_session(rec)
            self._cache.invalidate_session(rec.opaque_token[:24])
            raise LiveBEError(401, "unauthenticated", "Phiên làm việc đã hết hạn.")
        return rec

    async def _single_flight_refresh(self, rec: LiveSessionRecord, failed_access: str) -> None:
        async with rec.refresh_lock:
            if rec.revoked:
                raise LiveBEError(401, "unauthenticated", "Phiên đã bị thu hồi.")
            # If another concurrent coroutine already refreshed the token, reuse it.
            if rec.access_token != failed_access:
                return
            status, obj = await self._wire(
                "POST",
                "/auth/refresh",
                body={"refreshToken": rec.refresh_token},
                idem=str(uuid4()),
            )
            if status != 200 or not isinstance(obj, dict) or obj.get("mustChangePassword") is not False:
                self._clear_session(rec)
                raise LiveBEError(401, "unauthenticated", "Không thể làm mới phiên đăng nhập.")
            user = obj.get("user")
            if not isinstance(user, dict) or _valid_uuid(user.get("id")) != rec.actor_id:
                self._clear_session(rec)
                raise LiveBEError(401, "unauthenticated", "Phiên làm mới không khớp tài khoản.")
            rec.access_token = str(obj["accessToken"])
            rec.refresh_token = str(obj["refreshToken"])

    def _clear_session(self, rec: LiveSessionRecord) -> None:
        rec.revoked = True
        rec.access_token = ""
        rec.refresh_token = ""
        rec.permitted_projects.clear()
        rec.selected_project_id = None
        rec.working_context = None
        self._cache.invalidate_session(rec.opaque_token[:24])
        self._sessions.pop(rec.opaque_token, None)

    async def logout(self, opaque_token: str) -> None:
        rec = self._sessions.get(opaque_token)
        if rec is None:
            return
        try:
            if rec.access_token:
                await self._wire("POST", "/auth/logout", bearer=rec.access_token, idem=str(uuid4()))
        finally:
            self._clear_session(rec)

    def select_project(self, opaque_token: str, project_id: str) -> LiveSessionRecord:
        rec = self.get_session(opaque_token)
        pid = _valid_uuid(project_id)
        if pid not in rec.permitted_projects:
            raise LiveBEError(403, "forbidden", "Dự án không thuộc phạm vi được phép đọc của tài khoản.")
        if rec.selected_project_id != pid:
            rec.selected_project_id = pid
            rec.revision += 1
            rec.working_context = None
        return rec

    async def call_get(
        self,
        opaque_token: str,
        operation: str,
        *,
        params: dict[str, str] | None = None,
        defect_id: str | None = None,
        use_cache: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Execute one of the 8 approved GET operations. Returns (payload, cache_hit)."""
        rec = self.get_session(opaque_token)
        if operation not in APPROVED_GET_ROUTES:
            raise LiveBEError(403, "forbidden", f"Thao tác {operation} không nằm trong 8 GET được duyệt.")
        if operation in PM_ONLY_OPERATIONS and rec.role != Role.PM:
            raise LiveBEError(403, "forbidden", "Thao tác hồ sơ lỗi chỉ dành cho vai trò PM.")

        clean_params = dict(params or {})
        if set(clean_params) - APPROVED_GET_PARAMS[operation]:
            raise LiveBEError(400, "invalid_request", "Tham số truy vấn không nằm trong allowlist.")

        if operation == "projects":
            clean_params.setdefault("limit", "20")
            path = APPROVED_GET_ROUTES["projects"]
        else:
            if not rec.selected_project_id or rec.selected_project_id not in rec.permitted_projects:
                raise LiveBEError(400, "invalid_request", "Chưa chọn dự án hợp lệ.")
            p = rec.selected_project_id
            if operation == "overviews":
                clean_params = {"ids": p}
            elif operation in {"items", "timeline", "defects"}:
                clean_params.setdefault("pageSize", "20")
            if operation == "timeline":
                clean_params["aggregateType"] = "Project"
                clean_params["aggregateId"] = p
            d = ""
            if operation in {"defect", "eligibility"}:
                d = _valid_uuid(defect_id)
                if operation == "eligibility":
                    clean_params["defectId"] = d
            path = APPROVED_GET_ROUTES[operation].format(p=p, d=d)

        # Check ScopedContextCache before calling BE
        ctx = rec.to_verified_context("live-get")
        cache_key = f"{operation}:{path}:{sorted(clean_params.items())}"

        def active_fn(sid: str) -> bool:
            return (
                opaque_token in self._sessions
                and not self._sessions[opaque_token].revoked
                and sid == opaque_token[:24]
            )

        if use_cache and operation != "projects":
            cached = self._cache.get(ctx, cache_key, is_session_active=active_fn)
            if cached is not None:
                return cached, True

        used_access = rec.access_token
        status, obj = await self._wire("GET", path, params=clean_params, bearer=used_access)
        if status == 401:
            await self._single_flight_refresh(rec, used_access)
            status, obj = await self._wire("GET", path, params=clean_params, bearer=rec.access_token)
            if status == 401:
                self._clear_session(rec)
                raise LiveBEError(401, "unauthenticated", "Phiên hết hạn sau khi làm mới.")
        if status in {403, 404}:
            self._cache.invalidate_session(rec.opaque_token[:24])
            raise LiveBEError(status, "forbidden" if status == 403 else "not_found", f"BE từ chối truy cập (HTTP {status}).")
        if status != 200 or not isinstance(obj, dict):
            raise LiveBEError(502, "upstream_unavailable", f"BE trả về HTTP {status}.")

        if operation == "projects":
            items = obj.get("items")
            if not isinstance(items, list):
                raise LiveBEError(502, "upstream_unavailable", "Hợp đồng danh sách dự án không hợp lệ.")
            for row in items:
                if isinstance(row, dict) and row.get("projectId"):
                    rec.permitted_projects[_valid_uuid(row["projectId"])] = str(row.get("name") or row["projectId"])
        elif use_cache:
            self._cache.put(ctx, cache_key, obj, is_session_active=active_fn)
        return obj, False

    async def call_catalog_get(
        self,
        opaque_token: str,
        rel_path: str,
        *,
        requires_project_scope: bool = True,
        project_id: str | None = None,
        params: dict[str, str] | None = None,
        use_cache: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Execute an owner-approved read-only catalog GET bound to the authenticated session & project scope."""
        rec = self.get_session(opaque_token)
        if not rel_path.startswith("/") or ".." in rel_path or "?" in rel_path or "#" in rel_path:
            raise LiveBEError(403, "forbidden", "Đường dẫn GET không hợp lệ.")
        path = rel_path
        target_pid = project_id or rec.selected_project_id
        if "{projectId}" in path or "{p}" in path or requires_project_scope:
            if not target_pid or target_pid not in rec.permitted_projects:
                raise LiveBEError(400, "invalid_request", "Chưa chọn dự án hợp lệ để truy xuất dữ liệu.")
            path = path.replace("{projectId}", target_pid).replace("{p}", target_pid)
        if "{" in path or "}" in path:
            raise LiveBEError(400, "missing_entity_id", "Endpoint yêu cầu mã định danh đối tượng cụ thể.")

        clean_params = {k: str(v) for k, v in (params or {}).items() if k.isalnum() or k in {"pageSize", "page_size"}}
        ctx = rec.to_verified_context("live-catalog-get")
        cache_key = f"catalog:{path}:{sorted(clean_params.items())}"

        def active_fn(sid: str) -> bool:
            return (
                opaque_token in self._sessions
                and not self._sessions[opaque_token].revoked
                and sid == opaque_token[:24]
            )

        if use_cache:
            cached = self._cache.get(ctx, cache_key, is_session_active=active_fn)
            if cached is not None:
                return cached, True

        used_access = rec.access_token
        status, obj = await self._wire("GET", path, params=clean_params or None, bearer=used_access)
        if status == 401:
            await self._single_flight_refresh(rec, used_access)
            status, obj = await self._wire("GET", path, params=clean_params or None, bearer=rec.access_token)
            if status == 401:
                self._clear_session(rec)
                raise LiveBEError(401, "unauthenticated", "Phiên hết hạn sau khi làm mới.")
        if status in {403, 404}:
            self._cache.invalidate_session(rec.opaque_token[:24])
            raise LiveBEError(
                status,
                "forbidden" if status == 403 else "not_found",
                f"RoadGuard BE từ chối truy cập (HTTP {status}).",
            )
        if status != 200:
            raise LiveBEError(502, "upstream_unavailable", f"RoadGuard BE trả về HTTP {status}.")
        normalized: dict[str, Any] = obj if isinstance(obj, dict) else {"items": obj if isinstance(obj, list) else []}
        if use_cache:
            self._cache.put(ctx, cache_key, normalized, is_session_active=active_fn)
        return normalized, False
