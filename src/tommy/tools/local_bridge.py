"""Web-to-Tommy Local Bridge Contract & Offline Mock Implementation.

No FE Web integration or real production auth tokens are created here.
Enforces caller authentication, origin validation, short-lived expiring grants,
single-use nonce replay prevention, revision binding, session revocation,
field-level projection (stripping RoadGuard cookies/JWTs), and fail-closed defaults.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_hex

from pydantic import Field

from tommy.contracts.common import (
    ActorContext,
    ErrorCode,
    Identifier,
    Role,
    SafeError,
    Scope,
    WireModel,
)

FORBIDDEN_BRIDGE_FIELDS = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "roadguard_jwt",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "api_key",
    }
)


class BridgeGrant(WireModel):
    grant_id: Identifier
    caller_id: Identifier
    origin: str = Field(min_length=1, max_length=256)
    nonce: str = Field(min_length=16, max_length=128)
    actor_id: Identifier
    session_id: Identifier
    role: Role
    permitted_project_ids: tuple[Identifier, ...]
    scope: Scope
    issued_at: datetime
    expires_at: datetime
    signature: str = Field(min_length=64, max_length=64)


class BridgeVerificationResult(WireModel):
    allowed: bool
    actor: ActorContext | None = None
    scope: Scope | None = None
    error: SafeError | None = None


def project_bridge_payload(raw_payload: dict[str, object]) -> dict[str, object]:
    """Field-level projection: strip cookies, RoadGuard JWTs, and sensitive credentials."""
    projected: dict[str, object] = {}
    for key, value in raw_payload.items():
        if key.lower() in FORBIDDEN_BRIDGE_FIELDS:
            continue
        if isinstance(value, dict):
            projected[key] = project_bridge_payload(value)
        else:
            projected[key] = value
    return projected


@dataclass
class MockLocalBridge:
    """Offline contract-verifying mock bridge (fail-closed; never issues live prod grants)."""

    allowed_origins: tuple[str, ...]
    caller_secrets: dict[str, str]
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    max_ttl_s: int = 120
    be_delegation_approved: bool = False

    def __post_init__(self) -> None:
        self._used_nonces: set[str] = set()
        self._revoked_sessions: set[str] = set()

    def _sign(self, secret: str, payload: str) -> str:
        return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), sha256).hexdigest()

    @staticmethod
    def _canonical(
        caller_id: str,
        origin: str,
        nonce: str,
        actor_id: str,
        session_id: str,
        role: Role,
        projects: tuple[str, ...],
        scope: Scope,
        expires_at: datetime,
    ) -> str:
        return "|".join(
            (
                caller_id,
                origin,
                nonce,
                actor_id,
                session_id,
                role.value,
                ",".join(projects),
                scope.conversation_id,
                scope.project_id or "",
                str(scope.revision),
                expires_at.isoformat(),
            )
        )

    def revoke_session(self, session_id: str) -> None:
        self._revoked_sessions.add(session_id)

    def issue_mock_grant(
        self,
        *,
        caller_id: str,
        origin: str,
        actor: ActorContext,
        scope: Scope,
        ttl_s: int = 60,
    ) -> BridgeGrant:
        if not actor.demo and not self.be_delegation_approved:
            raise PermissionError("Production bridge delegation is not approved by BE")
        secret = self.caller_secrets.get(caller_id)
        if secret is None:
            raise PermissionError("Unregistered bridge caller")
        if origin not in self.allowed_origins:
            raise PermissionError("Bridge origin not on allowlist")
        if not 1 <= ttl_s <= self.max_ttl_s:
            raise ValueError("Grant TTL out of bounds")
        now = self.clock()
        expires = now + timedelta(seconds=ttl_s)
        nonce = token_hex(16)
        canonical = self._canonical(
            caller_id,
            origin,
            nonce,
            actor.actor_id,
            actor.session_id,
            actor.role,
            actor.permitted_project_ids,
            scope,
            expires,
        )
        return BridgeGrant(
            grant_id=f"bridge-{token_hex(8)}",
            caller_id=caller_id,
            origin=origin,
            nonce=nonce,
            actor_id=actor.actor_id,
            session_id=actor.session_id,
            role=actor.role,
            permitted_project_ids=actor.permitted_project_ids,
            scope=scope,
            issued_at=now,
            expires_at=expires,
            signature=self._sign(secret, canonical),
        )

    def verify_grant(
        self,
        grant: BridgeGrant,
        *,
        request_origin: str,
        expected_revision: int,
        demo_only: bool = True,
    ) -> BridgeVerificationResult:
        def deny(code: ErrorCode, msg: str) -> BridgeVerificationResult:
            return BridgeVerificationResult(
                allowed=False,
                error=SafeError(code=code, safe_message=msg, retryable=False),
            )

        if not demo_only and not self.be_delegation_approved:
            return deny(ErrorCode.UNCONFIGURED, "Cầu nối ủy quyền BE chưa được phê duyệt.")
        secret = self.caller_secrets.get(grant.caller_id)
        if secret is None:
            return deny(ErrorCode.UNAUTHENTICATED, "Caller cầu nối không hợp lệ.")
        if request_origin not in self.allowed_origins or request_origin != grant.origin:
            return deny(ErrorCode.FORBIDDEN, "Origin cầu nối không nằm trong allowlist.")
        if grant.session_id in self._revoked_sessions:
            return deny(ErrorCode.UNAUTHENTICATED, "Phiên làm việc đã bị thu hồi.")
        if self.clock() > grant.expires_at:
            return deny(ErrorCode.UNAUTHENTICATED, "Bridge grant đã hết hạn.")
        if grant.nonce in self._used_nonces:
            return deny(ErrorCode.CONFLICT, "Phát hiện replay bridge grant.")
        if grant.scope.revision != expected_revision:
            return deny(ErrorCode.STALE_CONTEXT, "Ngữ cảnh bridge grant đã cũ.")
        if (
            grant.scope.project_id is not None
            and grant.scope.project_id not in grant.permitted_project_ids
        ):
            return deny(ErrorCode.FORBIDDEN, "Dự án nằm ngoài phạm vi bridge grant.")

        canonical = self._canonical(
            grant.caller_id,
            grant.origin,
            grant.nonce,
            grant.actor_id,
            grant.session_id,
            grant.role,
            grant.permitted_project_ids,
            grant.scope,
            grant.expires_at,
        )
        expected_sig = self._sign(secret, canonical)
        if not hmac.compare_digest(grant.signature, expected_sig):
            return deny(ErrorCode.UNAUTHENTICATED, "Chữ ký bridge grant không hợp lệ.")

        self._used_nonces.add(grant.nonce)
        actor = ActorContext(
            actor_id=grant.actor_id,
            display_name=grant.actor_id,
            session_id=grant.session_id,
            role=grant.role,
            permitted_project_ids=grant.permitted_project_ids,
            demo=demo_only,
        )
        return BridgeVerificationResult(allowed=True, actor=actor, scope=grant.scope)
