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
from .contracts.common import (
    ActorContext,
    Cursor,
    ErrorCode,
    ErrorEnvelope,
    Identifier,
    SafeError,
)
from .contracts.http import Capabilities, DemoSessionRequest, DemoSessionResponse, Health
from .contracts.storage import (
    CancelResult,
    ConversationDetail,
    ConversationPage,
    EvalReport,
    KnowledgeStatus,
    TraceReport,
    UsageReport,
)
from .contracts.tools import Capability, CapabilityId, ToolName
from .contracts.turns import TurnRequest, TurnResponse
from .local_demo import LocalDemoSessions


def error_body(code: ErrorCode, message: str, retryable: bool = False) -> ErrorEnvelope:
    return ErrorEnvelope(error=SafeError(code=code, safe_message=message, retryable=retryable))


def refuse(status: int, code: ErrorCode, message: str, retryable: bool = False) -> NoReturn:
    raise HTTPException(status, detail=error_body(code, message, retryable))


def unavailable() -> NoReturn:
    refuse(503, ErrorCode.UNCONFIGURED, "Tommy chưa cấu hình chức năng này.")


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings if settings is not None else Settings.from_environment()
    demo = LocalDemoSessions()
    bearer = HTTPBearer(scheme_name="TommySession", auto_error=False)
    app = FastAPI(
        title="RoadGuard Tommy",
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        responses={code: {"model": ErrorEnvelope} for code in (401, 403, 422, 429, 503)},
    )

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
        return JSONResponse(error.model_dump(mode="json"), status_code=422)

    def require_actor(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> ActorContext:
        actor = demo.resolve(credentials.credentials) if config.demo_enabled and credentials else None
        if actor is None:
            raise HTTPException(
                401,
                detail=error_body(ErrorCode.UNAUTHENTICATED, "Tommy chưa xác thực được phiên."),
                headers={"WWW-Authenticate": "Bearer"},
            )
        return actor

    def require_developer(actor: Annotated[ActorContext, Depends(require_actor)]) -> ActorContext:
        if not actor.developer:
            refuse(403, ErrorCode.FORBIDDEN, "Phiên này không có quyền Developer Lab.")
        return actor

    @app.get("/healthz", response_model=Health)
    def health() -> Health:
        return Health(status="ok", stage="setup")

    @app.get("/v1/capabilities", response_model=Capabilities)
    def capabilities() -> Capabilities:
        return Capabilities(
            items=tuple(
                Capability(
                    capability_id=item,
                    configured=False,
                    verified=False,
                    available=False,
                    reason="unconfigured",
                )
                for item in [*CapabilityId, *ToolName]
            )
        )

    @app.post("/v1/demo/session", status_code=201, response_model=DemoSessionResponse)
    def create_demo(payload: DemoSessionRequest, request: Request) -> DemoSessionResponse:
        if not config.demo_enabled or request.headers.get("origin") not in config.allowed_origins:
            refuse(403, ErrorCode.FORBIDDEN, "Phiên DEMO cần cấu hình và origin local.")
        session = demo.create(payload)
        if session is None:
            refuse(429, ErrorCode.RATE_LIMITED, "Đã đạt giới hạn phiên DEMO.", retryable=True)
        return session

    @app.post("/v1/turns", response_model=TurnResponse)
    def submit(
        payload: TurnRequest, actor: Annotated[ActorContext, Depends(require_actor)]
    ) -> NoReturn:
        unavailable()

    @app.post("/v1/turns/stream", response_class=StreamingResponse, response_model=None)
    def stream(
        payload: TurnRequest, actor: Annotated[ActorContext, Depends(require_actor)]
    ) -> NoReturn:
        unavailable()

    @app.post("/v1/turns/{turn_id}/cancel", response_model=CancelResult)
    def cancel(
        turn_id: Identifier, actor: Annotated[ActorContext, Depends(require_actor)]
    ) -> NoReturn:
        unavailable()

    @app.get("/v1/conversations", response_model=ConversationPage)
    def conversations(
        actor: Annotated[ActorContext, Depends(require_actor)],
        cursor: Annotated[Cursor | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> NoReturn:
        unavailable()

    @app.get("/v1/conversations/{conversation_id}", response_model=ConversationDetail)
    def conversation(
        conversation_id: Identifier,
        actor: Annotated[ActorContext, Depends(require_actor)],
        cursor: Annotated[Cursor | None, Query()] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> NoReturn:
        unavailable()

    @app.get("/v1/lab/usage", response_model=UsageReport)
    def usage(actor: Annotated[ActorContext, Depends(require_developer)]) -> NoReturn:
        unavailable()

    @app.get("/v1/lab/traces/{trace_id}", response_model=TraceReport)
    def trace(
        trace_id: Identifier, actor: Annotated[ActorContext, Depends(require_developer)]
    ) -> NoReturn:
        unavailable()

    @app.get("/v1/lab/knowledge", response_model=KnowledgeStatus)
    def knowledge(actor: Annotated[ActorContext, Depends(require_developer)]) -> NoReturn:
        unavailable()

    @app.get("/v1/lab/evaluation", response_model=EvalReport)
    def evaluation(actor: Annotated[ActorContext, Depends(require_developer)]) -> NoReturn:
        unavailable()

    return app
