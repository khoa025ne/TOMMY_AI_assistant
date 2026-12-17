import asyncio
import ipaddress
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, NoReturn

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from .config import DeployProfile, Settings
from .storage_guard import server_storage_guard
from .contracts import CONTRACT_VERSION
from .contracts.common import (
    ActorContext,
    ContextInput,
    Cursor,
    ErrorCode,
    ErrorEnvelope,
    Identifier,
    SafeError,
    Scope,
    VerifiedContext,
)
from .contracts.http import (
    ActionConfirmation,
    ActionPreview,
    Capabilities,
    ClientCancellation,
    ContextSwitch,
    DemoSessionRequest,
    DemoSessionResponse,
    GuideCheck,
    Health,
)
from .contracts.storage import (
    CancelResult,
    ConversationDetail,
    ConversationPage,
    EvalReport,
    KnowledgeStatus,
    TraceReport,
    UsageReport,
)
from .contracts.tools import CapabilityId, ToolName
from .contracts.turns import (
    GuideProgress,
    StreamError,
    StreamEvent,
    TurnRequest,
    TurnResponse,
    TurnStatus,
)
from .core.storage.repositories import prune_storage
from .http_boundary import PostBodyLimit, SecurityGatewayMiddleware, SlidingWindowRateLimiter
from .runtime import LocalRuntime
from .standalone_ui import STANDALONE_BETA_HTML
from .tools.live_be_client import LiveBEError


def error_body(code: ErrorCode, message: str, retryable: bool = False) -> ErrorEnvelope:
    return ErrorEnvelope(error=SafeError(code=code, safe_message=message, retryable=retryable))


def refuse(status: int, code: ErrorCode, message: str, retryable: bool = False) -> NoReturn:
    raise HTTPException(status, detail=error_body(code, message, retryable))


def unavailable() -> NoReturn:
    refuse(503, ErrorCode.UNCONFIGURED, "Tommy chưa cấu hình chức năng này.")


ERROR_STATUS = {
    ErrorCode.INVALID_REQUEST: 400, ErrorCode.UNAUTHENTICATED: 401, ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404, ErrorCode.CONFLICT: 409, ErrorCode.STALE_CONTEXT: 409,
    ErrorCode.PAYLOAD_TOO_LARGE: 413, ErrorCode.BUDGET_EXHAUSTED: 429, ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL: 500, ErrorCode.UNCONFIGURED: 503, ErrorCode.UPSTREAM_UNAVAILABLE: 503,
    ErrorCode.TIMEOUT: 504,
}


def turn_error(error: SafeError, trace_id: str | None = None) -> NoReturn:
    raise HTTPException(ERROR_STATUS.get(error.code, 500), detail=ErrorEnvelope(error=error, trace_id=trace_id))


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings.from_environment()
    bearer = HTTPBearer(scheme_name="TommySession", auto_error=False)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        guard = server_storage_guard(config.storage_dir) if config.deploy_profile == DeployProfile.SERVER else nullcontext()
        with guard:
            runtime = LocalRuntime(config)
            async def maintain() -> None:
                while True:
                    await asyncio.sleep(3600)
                    await prune_storage(runtime.engine)

            try:
                await runtime.initialize()
                app.state.runtime = runtime
                maintenance = asyncio.create_task(maintain())
                try:
                    yield
                finally:
                    maintenance.cancel()
                    with suppress(asyncio.CancelledError):
                        await maintenance
            finally:
                runtime.engine.dispose()

    app = FastAPI(
        title="RoadGuard Tommy",
        version=CONTRACT_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        responses={code: {"model": ErrorEnvelope} for code in sorted({422, *ERROR_STATUS.values()})},
    )

    app.add_middleware(PostBodyLimit)
    app.add_middleware(
        SecurityGatewayMiddleware,
        rate_limiter=SlidingWindowRateLimiter(
            per_session_limit=config.rate_limit_per_session,
            global_limit=config.rate_limit_global,
            window_s=config.rate_limit_window_s,
        ),
        max_concurrent=config.max_concurrent_turns,
    )
    # CORS must also pass the local boundary, including preflight.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    def _peer_is_trusted_proxy(peer: str | None) -> bool:
        if not peer:
            return False
        if peer in config.trusted_proxies:
            return True
        try:
            addr = ipaddress.ip_address(peer)
        except ValueError:
            return False
        for item in config.trusted_proxies:
            try:
                if "/" in item:
                    if addr in ipaddress.ip_network(item, strict=False):
                        return True
                elif addr == ipaddress.ip_address(item):
                    return True
            except ValueError:
                continue
        return False

    @app.middleware("http")
    async def local_boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        peer = request.client.host if request.client else None
        origin = request.headers.get("origin")
        req_host = (request.url.hostname or "").lower()

        if config.deploy_profile == DeployProfile.SERVER:
            # Allow minimal container loopback liveness check without Origin
            if request.url.path == "/healthz" and peer in {"127.0.0.1", "::1"} and origin is None:
                response = await call_next(request)
                response.headers["Cache-Control"] = "no-store"
                return response
            # Reject spoofed forwarded headers from untrusted peers
            has_forwarded = bool(
                request.headers.get("x-forwarded-host") or request.headers.get("x-forwarded-for")
            )
            if has_forwarded and not _peer_is_trusted_proxy(peer):
                error = error_body(ErrorCode.FORBIDDEN, "Proxy chuyển tiếp không nằm trong danh sách tin cậy.")
                return JSONResponse(error.model_dump(mode="json"), status_code=403)
            if req_host not in config.trusted_hosts:
                error = error_body(ErrorCode.FORBIDDEN, "Host không nằm trong danh sách được phép.")
                return JSONResponse(error.model_dump(mode="json"), status_code=403)
            if origin is not None and origin not in config.allowed_origins:
                error = error_body(ErrorCode.FORBIDDEN, "Origin không nằm trong danh sách được phép.")
                return JSONResponse(error.model_dump(mode="json"), status_code=403)
        else:
            if (
                peer != "127.0.0.1"
                or req_host != "127.0.0.1"
                or (origin is not None and origin not in config.allowed_origins)
            ):
                error = error_body(ErrorCode.FORBIDDEN, "Yêu cầu nằm ngoài phạm vi local.")
                return JSONResponse(error.model_dump(mode="json"), status_code=403)

        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    def services(request: Request) -> LocalRuntime:
        runtime: LocalRuntime | None = getattr(request.app.state, "runtime", None)
        if runtime is None:
            unavailable()
        return runtime

    Runtime = Annotated[LocalRuntime, Depends(services)]

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        raw: object = exc.detail
        if isinstance(raw, ErrorEnvelope):
            detail = raw
        elif exc.status_code == 404:
            detail = error_body(ErrorCode.NOT_FOUND, "Tommy không tìm thấy tài nguyên.")
        else:
            detail = error_body(ErrorCode.UNSUPPORTED, "Tommy không hỗ trợ yêu cầu này.")
        return JSONResponse(
            detail.model_dump(mode="json"), status_code=exc.status_code, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        error = error_body(ErrorCode.INVALID_REQUEST, "Yêu cầu không đúng hợp đồng Tommy.")
        malformed = any(item["type"] == "json_invalid" for item in exc.errors())
        return JSONResponse(error.model_dump(mode="json"), status_code=400 if malformed else 422)

    async def actor_for(request: Request, credentials: HTTPAuthorizationCredentials | None) -> ActorContext | None:
        if not config.demo_enabled or credentials is None:
            return None
        return await services(request).sessions.resolve(credentials.credentials)

    async def require_actor(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> ActorContext:
        actor = await actor_for(request, credentials)
        if actor is None:
            raise HTTPException(
                401,
                detail=error_body(ErrorCode.UNAUTHENTICATED, "Tommy chưa xác thực được phiên."),
                headers={"WWW-Authenticate": "Bearer"},
            )
        return actor

    def require_developer(actor: Annotated[ActorContext, Depends(require_actor)]) -> ActorContext:
        if not config.developer_enabled or not actor.developer:
            refuse(403, ErrorCode.FORBIDDEN, "Phiên này không có quyền Developer Lab.")
        return actor

    @app.get("/healthz", response_model=Health)
    def health(runtime: Runtime) -> Health:
        return Health(status="ok", stage="integration")

    @app.get("/v1/capabilities", response_model=Capabilities)
    async def capabilities(
        request: Request, runtime: Runtime,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Capabilities:
        actor = await actor_for(request, credentials)
        return Capabilities(
            items=tuple(
                runtime.capabilities.get(item, actor)
                for item in [*CapabilityId, *ToolName]
            )
        )

    @app.post("/v1/demo/session", status_code=201, response_model=DemoSessionResponse)
    async def create_demo(payload: DemoSessionRequest, request: Request, runtime: Runtime) -> DemoSessionResponse:
        if not config.demo_enabled or request.headers.get("origin") not in config.allowed_origins:
            refuse(403, ErrorCode.FORBIDDEN, "Phiên DEMO cần cấu hình và origin local.")
        session = await runtime.demo_session(payload)
        if session is None:
            refuse(429, ErrorCode.RATE_LIMITED, "Đã đạt giới hạn phiên DEMO.", retryable=True)
        return session

    @app.post("/v1/turns", response_model=TurnResponse)
    async def submit(
        payload: TurnRequest, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> TurnResponse:
        result = await runtime.core.run(payload, actor)
        if result.status == TurnStatus.ERROR and result.error is not None:
            turn_error(result.error, result.trace_id)
        return result

    @app.post("/v1/turns/stream", response_class=StreamingResponse, response_model=None)
    async def stream(
        payload: TurnRequest, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> StreamingResponse:
        events = runtime.core.stream(payload, actor)
        first = await anext(events, None)
        if first is None or isinstance(first, StreamError):
            await events.aclose()
            if isinstance(first, StreamError):
                turn_error(first.error)
            refuse(500, ErrorCode.INTERNAL, "Tommy chưa xử lý được lượt này.")

        def frame(event: StreamEvent) -> str:
            return f"event: {event.event}\ndata: {event.model_dump_json()}\n\n"

        async def body(initial: StreamEvent) -> AsyncIterator[str]:
            try:
                yield frame(initial)
                async for event in events:
                    yield frame(event)
            finally:
                await events.aclose()

        return StreamingResponse(body(first), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.post("/v1/turns/{turn_id}/cancel", response_model=CancelResult)
    async def cancel(
        turn_id: Identifier, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> CancelResult:
        result = await runtime.core.cancel(actor, turn_id)
        if result is None:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy lượt trao đổi.")
        return result

    @app.post("/v1/turns/cancel-by-client", response_model=CancelResult)
    async def cancel_by_client(
        payload: ClientCancellation, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> CancelResult:
        result = await runtime.conversations.cancel_client(actor, payload.scope, payload.client_turn_id)
        if result is None:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy lượt trao đổi.")
        if result.status == "cancelled":
            await runtime.core.cancel(actor, result.turn_id)
        return result

    @app.get("/v1/conversations", response_model=ConversationPage)
    async def conversations(
        actor: Annotated[ActorContext, Depends(require_actor)],
        runtime: Runtime,
        cursor: Annotated[Cursor | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ConversationPage:
        try:
            return await runtime.conversations.list(actor, cursor, limit)
        except ValueError:
            refuse(400, ErrorCode.INVALID_REQUEST, "Con trỏ không hợp lệ.")

    @app.get("/v1/conversations/{conversation_id}", response_model=ConversationDetail)
    async def conversation(
        conversation_id: Identifier,
        actor: Annotated[ActorContext, Depends(require_actor)],
        runtime: Runtime,
        cursor: Annotated[Cursor | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ConversationDetail:
        try:
            result = await runtime.conversations.get(actor, conversation_id, cursor, limit)
        except ValueError:
            refuse(400, ErrorCode.INVALID_REQUEST, "Con trỏ không hợp lệ.")
        if result is None:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy cuộc hội thoại.")
        return result

    async def current(runtime: LocalRuntime, actor: ActorContext, conversation_id: str) -> VerifiedContext:
        try:
            context = await runtime.authority.existing(actor, conversation_id)
        except (LookupError, PermissionError):
            context = None
        if context is None:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy cuộc hội thoại.")
        return context

    @app.post("/v1/conversations/{conversation_id}/scope", response_model=Scope)
    async def switch_scope(
        conversation_id: Identifier, payload: ContextSwitch,
        actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> Scope:
        context = await current(runtime, actor, conversation_id)
        if payload.revision != context.scope.revision:
            refuse(409, ErrorCode.STALE_CONTEXT, "Ngữ cảnh đã thay đổi.")
        try:
            if payload.entity is not None:
                runtime.authority.selection(actor, ContextInput(
                    entity_id=payload.entity.entity_id, entity_type=payload.entity.entity_type,
                ))
        except LookupError:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy hồ sơ.")
        switched = await runtime.conversations.switch_scope(
            actor, context.scope, project_id=context.scope.project_id, entity=payload.entity,
        )
        if switched is None:
            refuse(409, ErrorCode.STALE_CONTEXT, "Ngữ cảnh đã thay đổi.")
        return switched

    @app.post("/v1/session/revoke", status_code=204)
    async def revoke(actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime) -> Response:
        await runtime.sessions.revoke(actor.session_id)
        return Response(status_code=204)

    @app.post("/v1/actions/resolve", response_model=ActionPreview)
    async def action_preview(
        payload: ActionConfirmation, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> ActionPreview:
        context = await current(runtime, actor, payload.scope.conversation_id)
        if context.scope != payload.scope:
            refuse(409, ErrorCode.STALE_CONTEXT, "Ngữ cảnh đã thay đổi.")
        response = await runtime.conversations.response_for_action(actor, context.scope, payload.turn_id)
        if response is not None:
            actions = list(response.actions)
            if response.guide and response.guide.step and response.guide.step.target_action:
                actions.append(response.guide.step.target_action)
            for action in actions:
                if action.action_id == payload.action_id:
                    result = runtime.navigation.resolve(action, context)
                    if result.decision.allowed:
                        return ActionPreview(decision=result.decision, preview_path=result.preview_path)
                    if result.decision.reason == "stale_context":
                        refuse(409, ErrorCode.STALE_CONTEXT, "Điều hướng đã hết hạn hoặc ngữ cảnh đã thay đổi.")
        refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy điều hướng đã cấp.")

    @app.post("/v1/guide/check", response_model=GuideProgress)
    async def check_guide(
        payload: GuideCheck, actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> GuideProgress:
        context = await current(runtime, actor, payload.scope.conversation_id)
        if context.scope != payload.scope:
            refuse(409, ErrorCode.STALE_CONTEXT, "Ngữ cảnh đã thay đổi.")
        updated = await runtime.check_guide(context, payload.course_id, payload.version, payload.step_id)
        if updated is None:
            refuse(409, ErrorCode.CONFLICT, "Chưa có kết quả đọc đúng điều kiện của bước.")
        return updated

    @app.get("/v1/lab/usage", response_model=UsageReport)
    async def usage(actor: Annotated[ActorContext, Depends(require_developer)], runtime: Runtime) -> UsageReport:
        result = await runtime.usage.aggregate(actor)
        if result is None:
            refuse(403, ErrorCode.FORBIDDEN, "Phiên Developer Lab không còn hiệu lực.")
        return result

    @app.get("/v1/lab/traces/{trace_id}", response_model=TraceReport)
    async def trace(
        trace_id: Identifier, actor: Annotated[ActorContext, Depends(require_developer)], runtime: Runtime,
    ) -> TraceReport:
        result = await runtime.usage.read_trace(actor, trace_id)
        if result is None:
            refuse(404, ErrorCode.NOT_FOUND, "Tommy không tìm thấy trace.")
        return result

    @app.get("/v1/lab/knowledge", response_model=KnowledgeStatus)
    async def knowledge(actor: Annotated[ActorContext, Depends(require_developer)], runtime: Runtime) -> KnowledgeStatus:
        from .knowledge.local_cli import DEMO_CATALOG_SHA256

        state = await asyncio.to_thread(runtime.demo_knowledge.status, DEMO_CATALOG_SHA256)
        return KnowledgeStatus(
            status=state.status, generation=state.generation, approved_sources=state.approved_sources,
            indexed_chunks=state.indexed_chunks,
            as_of=datetime.fromisoformat(state.as_of) if state.as_of else datetime.now(UTC),
        )

    @app.get("/v1/lab/evaluation", response_model=EvalReport)
    def evaluation(actor: Annotated[ActorContext, Depends(require_developer)]) -> NoReturn:
        unavailable()

    _WEB_APP_DIR = Path(__file__).resolve().parent / "web_app"
    _ALLOWED_ASSETS: dict[str, str] = {
        "styles.css": "text/css; charset=utf-8",
        "icons.js": "application/javascript; charset=utf-8",
        "markdown.js": "application/javascript; charset=utf-8",
        "components.js": "application/javascript; charset=utf-8",
        "app.js": "application/javascript; charset=utf-8",
    }

    @app.get("/", include_in_schema=False)
    def product_app_ui() -> HTMLResponse:
        index_path = _WEB_APP_DIR / "index.html"
        return HTMLResponse(index_path.read_text(encoding="utf-8"))

    @app.get("/assets/{filename}", include_in_schema=False)
    def product_app_asset(filename: str) -> FileResponse:
        media_type = _ALLOWED_ASSETS.get(filename)
        if media_type is None:
            refuse(404, ErrorCode.NOT_FOUND, "Không tìm thấy tài nguyên giao diện.")
        asset_path = _WEB_APP_DIR / filename
        if not asset_path.is_file():
            refuse(404, ErrorCode.NOT_FOUND, "Không tìm thấy tài nguyên giao diện.")
        return FileResponse(asset_path, media_type=media_type)

    @app.get("/dev/qa", include_in_schema=False)
    def developer_qa_console() -> HTMLResponse:
        if not config.developer_enabled:
            refuse(403, ErrorCode.FORBIDDEN, "Developer Console chỉ dành cho chế độ developer local.")
        return HTMLResponse(STANDALONE_BETA_HTML)

    @app.get("/v1/beta/status", include_in_schema=False)
    async def beta_status(
        actor: Annotated[ActorContext, Depends(require_actor)], runtime: Runtime,
    ) -> dict[str, object]:
        return await runtime.beta_status(actor)

    @app.get("/v1/beta/tool-catalog", include_in_schema=False)
    async def beta_tool_catalog(
        actor: Annotated[ActorContext, Depends(require_developer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        _ = actor
        return runtime.tool_catalog.stats()

    @app.post("/v1/beta/be-test", include_in_schema=False)
    async def beta_be_test(
        payload: dict[str, str | None],
        actor: Annotated[ActorContext, Depends(require_actor)],
        runtime: Runtime,
    ) -> dict[str, object]:
        return await runtime.run_be_connection_test(actor, payload.get("project_id"))

    def _live_token(credentials: HTTPAuthorizationCredentials | None) -> str:
        if credentials is None or not credentials.credentials.startswith("rg_"):
            raise HTTPException(
                401,
                detail=error_body(ErrorCode.UNAUTHENTICATED, "Chưa đăng nhập phiên RoadGuard Live."),
                headers={"WWW-Authenticate": "Bearer"},
            )
        return credentials.credentials

    def _raise_live(exc: LiveBEError) -> NoReturn:
        code_map = {
            "unauthenticated": ErrorCode.UNAUTHENTICATED,
            "forbidden": ErrorCode.FORBIDDEN,
            "not_found": ErrorCode.NOT_FOUND,
            "invalid_request": ErrorCode.INVALID_REQUEST,
            "rate_limited": ErrorCode.RATE_LIMITED,
            "budget_exhausted": ErrorCode.BUDGET_EXHAUSTED,
            "upstream_unavailable": ErrorCode.UPSTREAM_UNAVAILABLE,
        }
        refuse(exc.status_code, code_map.get(exc.code, ErrorCode.UPSTREAM_UNAVAILABLE), exc.safe_message)

    @app.get("/readyz", include_in_schema=False)
    async def readiness_check(runtime: Runtime) -> JSONResponse:
        """Capability-aware readiness probe (zero paid AI calls, zero secret leaks)."""
        storage_dir = runtime.settings.storage_dir
        storage_ok = storage_dir.is_dir() and os.access(storage_dir, os.W_OK)
        restore_journal_pending = (storage_dir / ".tommy-restore-journal").exists() or (storage_dir / "restore.journal.json").is_file()
        usable_key, cred_source, _ = runtime.ai_executor.credential_status()
        kb_approved = False
        try:
            kb_stat = await asyncio.to_thread(runtime.knowledge.status, "")
            kb_approved = getattr(kb_stat, "chunk_count", 0) > 0
        except Exception:
            kb_approved = False

        if not storage_ok or restore_journal_pending:
            overall = "BLOCKED"
            http_status = 503
        elif (runtime.settings.model_live_approved and not usable_key) or not kb_approved:
            overall = "DEGRADED"
            http_status = 200
        else:
            overall = "READY"
            http_status = 200

        body = {
            "status": overall,
            "deploy_profile": runtime.settings.deploy_profile.value,
            "integration_profile": runtime.settings.profile.value,
            "capabilities": {
                "storage_writable": storage_ok,
                "restore_journal_pending": restore_journal_pending,
                "be_configured": bool(runtime.settings.be_base_url),
                "knowledge_approved": kb_approved,
                "demo_knowledge_blocked": runtime.settings.deploy_profile == DeployProfile.SERVER or not runtime.settings.demo_enabled,
                "model_live_approved": runtime.settings.model_live_approved,
                "model_credential_ready": usable_key,
                "model_credential_source": cred_source if usable_key else "none",
                "nlu_egress_approved": runtime.ai_executor.nlu_egress_approved,
                "live_egress_approved": runtime.settings.live_egress_approved,
            },
        }
        return JSONResponse(body, status_code=http_status)

    def _verify_internal_sso_secret(request: Request) -> None:
        import hmac as _hmac
        from pathlib import Path as _Path

        expected = ""
        secret_file = os.environ.get("TOMMY_INTERNAL_SSO_SECRET_FILE", "").strip()
        if secret_file:
            p = _Path(secret_file)
            if p.is_file():
                expected = p.read_text(encoding="utf-8").strip()
        if not expected:
            expected = os.environ.get("TOMMY_INTERNAL_SSO_SECRET", "").strip()
        if not expected:
            refuse(503, ErrorCode.UNCONFIGURED, "Kênh SSO nội bộ chưa được cấu hình bí mật xác thực.")
        provided = (request.headers.get("X-Tommy-Internal-Secret") or "").strip()
        if not provided or not _hmac.compare_digest(provided, expected):
            refuse(401, ErrorCode.UNAUTHENTICATED, "Xác thực kênh SSO nội bộ không hợp lệ.")

    @app.post("/v1/internal/sso/sessions", include_in_schema=False)
    async def internal_sso_register(
        payload: dict[str, object],
        request: Request,
        runtime: Runtime,
    ) -> dict[str, object]:
        """Server-to-server SSO session registration adapter for RoadGuard BE (never exposed publicly)."""
        from datetime import UTC as _UTC, datetime as _dt, timedelta as _td

        _verify_internal_sso_secret(request)
        if bool(payload.get("must_change_password")):
            refuse(403, ErrorCode.FORBIDDEN, "Tài khoản cần đổi mật khẩu trên RoadGuard trước khi dùng Tommy.")
        raw_projects = payload.get("projects")
        if not isinstance(raw_projects, list):
            raw_projects = []
        raw_ttl = payload.get("ttl_seconds")
        if raw_ttl is None:
            ttl_sec = 900
        elif isinstance(raw_ttl, bool) or not isinstance(raw_ttl, int):
            refuse(400, ErrorCode.INVALID_REQUEST, "ttl_seconds phải là số nguyên dương (60..3600).")
        else:
            ttl_sec = max(60, min(3600, raw_ttl))
        expires_dt = _dt.now(_UTC) + _td(seconds=ttl_sec)
        try:
            rec = runtime.live_gateway.register_delegated_session(
                actor_id=str(payload.get("actor_id") or ""),
                display_name=str(payload.get("display_name") or ""),
                raw_role=payload.get("role"),
                projects=[p for p in raw_projects if isinstance(p, dict)],
                delegated_access_token=str(payload.get("delegated_access_token") or ""),
                selected_project_id=(str(payload["selected_project_id"]) if payload.get("selected_project_id") else None),
                expires_at=expires_dt,
            )
        except LiveBEError as exc:
            _raise_live(exc)
        expires_at = expires_dt.isoformat()
        projects = [{"projectId": pid, "name": pname} for pid, pname in rec.permitted_projects.items()]
        used = runtime.actor_quota.count_today(rec.actor_id)
        return {
            "status": "authenticated",
            "session_token": rec.opaque_token,
            "display_name": rec.display_name,
            "role": rec.role.value,
            "projects": projects,
            "selected_project_id": rec.selected_project_id,
            "expires_at": expires_at,
            "quota": {
                "used_today": used,
                "daily_limit": runtime.actor_quota.daily_limit,
                "remaining": max(0, runtime.actor_quota.daily_limit - used),
            },
        }

    @app.post("/v1/internal/sso/sessions/revoke", include_in_schema=False)
    async def internal_sso_revoke(
        payload: dict[str, object],
        request: Request,
        runtime: Runtime,
    ) -> dict[str, object]:
        """Server-to-server SSO session revocation called by RoadGuard BE on web logout."""
        _verify_internal_sso_secret(request)
        token = str(payload.get("session_token") or "").strip()
        revoked = runtime.live_gateway.revoke_delegated_session(token) if token else False
        runtime.security_events["cache_invalidations"] += 1
        return {"status": "revoked" if revoked else "not_found"}

    @app.post("/v1/live/auth/login", include_in_schema=False)
    async def live_login(payload: dict[str, str], runtime: Runtime) -> dict[str, object]:
        if not config.allow_standalone_login or config.deploy_profile == DeployProfile.SERVER:
            refuse(
                403,
                ErrorCode.FORBIDDEN,
                "Đăng nhập trực tiếp bằng mật khẩu bị tắt trên bản server; sử dụng phiên tích hợp RoadGuard.",
            )
        email = str(payload.get("email") or "").strip()
        password = str(payload.get("password") or "")
        if not email or not password:
            refuse(400, ErrorCode.INVALID_REQUEST, "Vui lòng nhập email và mật khẩu tài khoản RoadGuard.")
        try:
            rec = await runtime.live_gateway.login(email, password)
        except LiveBEError as exc:
            _raise_live(exc)
        projects = [
            {"projectId": pid, "name": pname}
            for pid, pname in rec.permitted_projects.items()
        ]
        used = runtime.actor_quota.count_today(rec.actor_id)
        return {
            "session_token": rec.opaque_token,
            "role": rec.role.value,
            "display_name": rec.display_name,
            "projects": projects,
            "selected_project_id": rec.selected_project_id,
            "revision": rec.revision,
            "quota": {
                "used_today": used,
                "daily_limit": runtime.actor_quota.daily_limit,
                "remaining": max(0, runtime.actor_quota.daily_limit - used),
            },
        }

    @app.post("/v1/live/auth/logout", include_in_schema=False)
    async def live_logout(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        await runtime.live_gateway.logout(token)
        runtime.security_events["cache_invalidations"] += 1
        return {"status": "logged_out"}

    @app.get("/v1/live/projects", include_in_schema=False)
    async def live_projects(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.get_session(token)
            data, _ = await runtime.live_gateway.call_get(token, "projects")
        except LiveBEError as exc:
            _raise_live(exc)
        raw_p_items = data.get("items")
        p_items: list[object] = raw_p_items if isinstance(raw_p_items, list) else []
        return {
            "role": rec.role.value,
            "selected_project_id": rec.selected_project_id,
            "projects": [
                {"projectId": str(r.get("projectId")), "name": str(r.get("name") or r.get("projectId"))}
                for r in p_items
                if isinstance(r, dict) and r.get("projectId")
            ],
        }

    @app.post("/v1/live/project", include_in_schema=False)
    async def live_select_project(
        payload: dict[str, str],
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.select_project(token, str(payload.get("project_id") or ""))
        except LiveBEError as exc:
            _raise_live(exc)
        return {
            "selected_project_id": rec.selected_project_id,
            "revision": rec.revision,
            "role": rec.role.value,
        }

    @app.get("/v1/live/status", include_in_schema=False)
    async def live_status(runtime: Runtime) -> dict[str, object]:
        from hashlib import sha256
        from .contracts.common import Role
        from .intelligence.entity_graph import classify_catalog_permissions

        usable, cred_source, _ = runtime.ai_executor.credential_status()
        integrity = runtime.tool_catalog.integrity_report()
        src_dir = Path(__file__).resolve().parent
        fp_hash = sha256()
        for rel in ("app.py", "runtime.py", "intelligence/goal_engine.py", "core/answer_gate.py"):
            p = src_dir / rel
            if p.is_file():
                fp_hash.update(p.read_bytes())
        return {
            "status": "ok",
            "runtime_version": f"{CONTRACT_VERSION}-level3-arch2",
            "source_fingerprint": fp_hash.hexdigest()[:12],
            "profile": runtime.settings.profile.value,
            "execution_mode": runtime.settings.execution_mode.value,
            "model_live_approved": runtime.settings.model_live_approved,
            "live_egress_approved": runtime.settings.live_egress_approved,
            "nlu_egress_approved": runtime.ai_executor.nlu_egress_approved,
            "dpapi_ready": usable and cred_source == "windows_dpapi",
            "credential_ready": usable,
            "catalog_integrity_ok": integrity["metadata_consistent"],
            "catalog_empty_roles_blocked": integrity["empty_roles_blocked_count"],
            "permissions_pm": classify_catalog_permissions(runtime.tool_catalog, role=Role.PM, has_project=True),
            "permissions_sup": classify_catalog_permissions(runtime.tool_catalog, role=Role.SUP, has_project=True),
        }

    @app.post("/v1/live/ask", include_in_schema=False)
    async def live_ask(
        payload: dict[str, object],
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        message = str(payload.get("message") or "").strip()
        if not message:
            refuse(400, ErrorCode.INVALID_REQUEST, "Nội dung câu hỏi không được để trống.")
        try:
            return await runtime.unified_live_ask(
                token,
                message=message,
                conversation_id=str(payload.get("conversation_id") or "") or None,
                client_turn_id=str(payload.get("client_turn_id") or "") or None,
                mode=str(payload.get("mode") or "ASSISTANT"),
                execution_mode=str(payload.get("execution_mode") or "AI_FIRST"),
                model_enabled=bool(payload.get("model_enabled", False)),
                screen_context=payload.get("screen_context"),
            )
        except LiveBEError as exc:
            _raise_live(exc)

    @app.get("/v1/live/conversations", include_in_schema=False)
    async def live_list_conversations(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
        project_id: Annotated[str | None, Query()] = None,
        q: Annotated[str | None, Query()] = None,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.get_session(token)
        except LiveBEError as exc:
            _raise_live(exc)
        items = runtime.live_history.list_conversations(
            rec.actor_id,
            project_id=project_id,
            query=q,
        )
        return {"items": items}

    @app.get("/v1/live/conversations/{conversation_id}", include_in_schema=False)
    async def live_get_conversation(
        conversation_id: str,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.get_session(token)
        except LiveBEError as exc:
            _raise_live(exc)
        detail = runtime.live_history.get_conversation(rec.actor_id, conversation_id)
        if detail is None:
            refuse(404, ErrorCode.NOT_FOUND, "Không tìm thấy cuộc hội thoại.")
        return detail

    @app.post("/v1/live/conversations/{conversation_id}/rename", include_in_schema=False)
    async def live_rename_conversation(
        conversation_id: str,
        payload: dict[str, str],
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.get_session(token)
        except LiveBEError as exc:
            _raise_live(exc)
        ok = runtime.live_history.rename_conversation(rec.actor_id, conversation_id, str(payload.get("title") or ""))
        if not ok:
            refuse(404, ErrorCode.NOT_FOUND, "Không thể đổi tên cuộc hội thoại.")
        return {"status": "renamed"}

    @app.delete("/v1/live/conversations/{conversation_id}", include_in_schema=False)
    async def live_delete_conversation(
        conversation_id: str,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
        runtime: Runtime,
    ) -> dict[str, object]:
        token = _live_token(credentials)
        try:
            rec = runtime.live_gateway.get_session(token)
        except LiveBEError as exc:
            _raise_live(exc)
        ok = runtime.live_history.delete_conversation(rec.actor_id, conversation_id)
        if not ok:
            refuse(404, ErrorCode.NOT_FOUND, "Không tìm thấy cuộc hội thoại để xóa.")
        return {"status": "deleted"}

    @app.post("/v1/live/ai-smoke", include_in_schema=False)
    async def live_ai_smoke(
        actor: Annotated[ActorContext, Depends(require_actor)],
        runtime: Runtime,
    ) -> dict[str, object]:
        _ = actor
        return await runtime.run_ai_smoke_test()

    return app
