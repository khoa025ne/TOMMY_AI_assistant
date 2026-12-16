from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock
from uuid import uuid4

from .contracts.common import ActorContext, Role
from .contracts.http import DemoSessionRequest, DemoSessionResponse


@dataclass(frozen=True)
class DemoEntry:
    actor: ActorContext
    expires_at: datetime


class LocalDemoSessions:
    """Ephemeral server-side identity for the two synthetic presets."""

    def __init__(self) -> None:
        self._sessions: dict[bytes, DemoEntry] = {}
        self._lock = Lock()

    def create(self, request: DemoSessionRequest) -> DemoSessionResponse | None:
        now = datetime.now(UTC)
        actor = ActorContext(
            actor_id=f"demo-{request.preset}",
            display_name="PM Demo" if request.preset == "pm" else "SUP Demo",
            role=Role.PM if request.preset == "pm" else Role.SUP,
            permitted_project_ids=("demo-project",),
            session_id=uuid4().hex,
            demo=True,
        )
        token = token_urlsafe(32)
        expires = now + timedelta(minutes=30)
        with self._lock:
            self._sessions = {
                key: session for key, session in self._sessions.items() if session.expires_at > now
            }
            if len(self._sessions) >= 64:
                return None
            self._sessions[sha256(token.encode()).digest()] = DemoEntry(actor, expires)
        return DemoSessionResponse(actor=actor, session_token=token, expires_at=expires)

    def resolve(self, token: str) -> ActorContext | None:
        if not 32 <= len(token) <= 128 or not token.isascii():
            return None
        with self._lock:
            entry = self._sessions.get(sha256(token.encode()).digest())
            if entry is not None and entry.expires_at > datetime.now(UTC):
                return entry.actor
        return None
