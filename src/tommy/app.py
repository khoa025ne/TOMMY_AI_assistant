import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Annotated, NoReturn

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from .config import Settings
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
from .http_boundary import PostBodyLimit
from .runtime import LocalRuntime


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
    # CORS must also pass the local boundary, including preflight.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def local_boundary(request: Request, call_next: RequestResponseEndpoint) -> Response:
        peer = request.client.host if request.client else None
        origin = request.headers.get("origin")
        if (
            peer != "127.0.0.1"
            or request.url.hostname != "127.0.0.1"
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

    return app
