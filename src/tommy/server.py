"""Production ASGI entrypoint for Linux Docker / Uvicorn (single worker).

Usage:
    uvicorn tommy.server:app --host 0.0.0.0 --port 18010 --workers 1
"""

from __future__ import annotations

from .app import create_app

app = create_app()
