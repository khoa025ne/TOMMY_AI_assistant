import asyncio
from collections import deque
from collections.abc import Callable
from hashlib import sha256
from time import monotonic

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .contracts.common import ErrorCode, ErrorEnvelope, SafeError

MAX_POST_BODY_BYTES = 16 * 1024
DEFAULT_READ_TIMEOUT_S = 10.0
MAX_RATE_BUCKETS = 2048


class SlidingWindowRateLimiter:
    """Bounded in-memory per-session and global rate limiter (sliding window)."""

    def __init__(
        self,
        *,
        per_session_limit: int = 120,
        global_limit: int = 600,
        window_s: float = 60.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._per_session = max(1, per_session_limit)
        self._global = max(1, global_limit)
        self._window_s = max(0.1, window_s)
        self._clock = clock
        self._global_hits: deque[float] = deque()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, queue: deque[float], cutoff: float) -> None:
        while queue and queue[0] <= cutoff:
            queue.popleft()

    def allow(self, session_key: str) -> bool:
        now = self._clock()
        cutoff = now - self._window_s
        self._prune(self._global_hits, cutoff)
        if len(self._global_hits) >= self._global:
            return False

        bucket = self._buckets.get(session_key)
        if bucket is None:
            if len(self._buckets) >= MAX_RATE_BUCKETS:
                # Evict expired buckets first, then oldest key to keep memory strictly bounded.
                expired = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
                for key in expired:
                    self._buckets.pop(key, None)
                if len(self._buckets) >= MAX_RATE_BUCKETS:
                    oldest = next(iter(self._buckets))
                    self._buckets.pop(oldest, None)
            bucket = deque()
            self._buckets[session_key] = bucket
        self._prune(bucket, cutoff)
        if len(bucket) >= self._per_session:
            return False

        bucket.append(now)
        self._global_hits.append(now)
        return True


class SecurityGatewayMiddleware:
    """Enforces per-session/global rate limits and bounded concurrency on HTTP requests."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        rate_limiter: SlidingWindowRateLimiter,
        max_concurrent: int = 16,
    ) -> None:
        self.app = app
        self._limiter = rate_limiter
        self._max_concurrent = max(1, max_concurrent)
        self._active = 0

    @staticmethod
    def _session_key(scope: Scope) -> str:
        for name, value in scope.get("headers", ()):
            if name.lower() == b"authorization":
                return "auth:" + sha256(value).hexdigest()[:24]
        client = scope.get("client")
        host = client[0] if client else "unknown"
        return f"peer:{host}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == "/healthz":
            await self.app(scope, receive, send)
            return

        if not self._limiter.allow(self._session_key(scope)):
            error = ErrorEnvelope(
                error=SafeError(
                    code=ErrorCode.RATE_LIMITED,
                    safe_message="Vượt giới hạn tần suất yêu cầu.",
                    retryable=True,
                )
            )
            response = JSONResponse(error.model_dump(mode="json"), status_code=429)
            await response(scope, receive, send)
            return

        if self._active >= self._max_concurrent:
            error = ErrorEnvelope(
                error=SafeError(
                    code=ErrorCode.RATE_LIMITED,
                    safe_message="Hệ thống đang đạt giới hạn xử lý đồng thời.",
                    retryable=True,
                )
            )
            response = JSONResponse(error.model_dump(mode="json"), status_code=429)
            await response(scope, receive, send)
            return

        self._active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self._active -= 1


class PostBodyLimit:
    def __init__(self, app: ASGIApp, *, read_timeout_s: float = DEFAULT_READ_TIMEOUT_S) -> None:
        self.app = app
        self._read_timeout_s = read_timeout_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        body = bytearray()
        try:
            async with asyncio.timeout(self._read_timeout_s):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk: bytes = message.get("body", b"")
                    if len(body) + len(chunk) > MAX_POST_BODY_BYTES:
                        error = ErrorEnvelope(
                            error=SafeError(
                                code=ErrorCode.PAYLOAD_TOO_LARGE,
                                safe_message="Nội dung yêu cầu vượt giới hạn 16 KiB.",
                                retryable=False,
                            )
                        )
                        response = JSONResponse(error.model_dump(mode="json"), status_code=413)
                        await response(scope, receive, send)
                        return
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            error = ErrorEnvelope(
                error=SafeError(
                    code=ErrorCode.TIMEOUT,
                    safe_message="Hết thời gian đọc nội dung yêu cầu.",
                    retryable=True,
                )
            )
            response = JSONResponse(error.model_dump(mode="json"), status_code=408)
            await response(scope, receive, send)
            return

        buffered: Message | None = {"type": "http.request", "body": bytes(body), "more_body": False}

        async def replay() -> Message:
            nonlocal buffered
            if buffered is None:
                return await receive()
            message, buffered = buffered, None
            return message

        await self.app(scope, replay, send)
