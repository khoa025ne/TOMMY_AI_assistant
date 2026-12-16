from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .contracts.common import ErrorCode, ErrorEnvelope, SafeError

MAX_POST_BODY_BYTES = 16 * 1024


class PostBodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        body = bytearray()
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

        buffered: Message | None = {"type": "http.request", "body": bytes(body), "more_body": False}

        async def replay() -> Message:
            nonlocal buffered
            if buffered is None:
                return await receive()
            message, buffered = buffered, None
            return message

        await self.app(scope, replay, send)
