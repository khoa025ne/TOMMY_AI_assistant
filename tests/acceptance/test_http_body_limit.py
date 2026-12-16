import asyncio
from pathlib import Path

import httpx

from tommy.app import create_app
from tommy.config import Settings


def test_streamed_oversize_json_is_rejected_before_parsing(tmp_path: Path) -> None:
    async def exercise() -> None:
        app = create_app(Settings(demo_enabled=True, storage_dir=tmp_path))
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:8010",
                trust_env=False,
            ) as client,
        ):
            async def chunks():
                yield b"{" + b" " * 8191
                yield b" " * 8192
                yield b" "

            for path in ("/v1/turns", "/v1/turns/stream"):
                response = await client.post(
                    path, content=chunks(), headers={"Content-Type": "application/json"}
                )
                assert response.status_code == 413
                assert response.json()["error"]["code"] == "payload_too_large"
            exact = await client.post(
                "/v1/turns/stream", content=b"{" + b" " * 16383,
                headers={"Content-Type": "application/json"},
            )
            assert exact.status_code == 400

    asyncio.run(exercise())
