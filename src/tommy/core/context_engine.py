"""Unified Context Engine & Scoped Read Cache built on top of VerifiedContext.

Strictly separates untrusted client hints from server-verified authority, enforces
authorization & live session checks BEFORE cache reads and BEFORE returning cached values,
and invalidates automatically on session revocation, actor switch, or revision increment.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

from pydantic import Field

from tommy.contracts.common import (
    ActorContext,
    ContextInput,
    EntityRef,
    Identifier,
    Provenance,
    Role,
    Scope,
    ScreenId,
    VerifiedContext,
    WireModel,
)


class KnowledgeContext(WireModel):
    catalog_digest: str | None = None
    approved_source_ids: tuple[Identifier, ...] = ()
    source_version: str | None = None
    freshness_at: datetime | None = None


class ReportingContext(WireModel):
    be_sha_reference: str = "9cfadaa06eb9d9be4b5575a1d91d89b9259f0ea9"
    available_endpoints: tuple[str, ...] = (
        "GET /projects/{projectId}/reports/summary",
        "GET /projects/{projectId}/reports/items",
        "GET /projects/{projectId}/reports/timeline",
    )
    last_read_at: datetime | None = None
    availability: str | None = None
    reason_codes: tuple[str, ...] = ()


class ContextSnapshot(WireModel):
    """Canonical server-verified context snapshot across all Tommy subsystems."""

    verified_actor: ActorContext
    scope: Scope
    project_id: Identifier | None = None
    screen_id: ScreenId | None = None
    entity: EntityRef | None = None
    conversation_id: Identifier
    revision: int = Field(ge=0)
    provenance: Provenance
    verified_at: datetime
    knowledge: KnowledgeContext = Field(default_factory=KnowledgeContext)
    reporting: ReportingContext = Field(default_factory=ReportingContext)

    @classmethod
    def from_verified(
        cls,
        verified: VerifiedContext,
        *,
        knowledge: KnowledgeContext | None = None,
        reporting: ReportingContext | None = None,
    ) -> ContextSnapshot:
        return cls(
            verified_actor=verified.actor,
            scope=verified.scope,
            project_id=verified.scope.project_id,
            screen_id=verified.screen_id,
            entity=verified.entity,
            conversation_id=verified.scope.conversation_id,
            revision=verified.scope.revision,
            provenance=Provenance.DEMO if verified.actor.demo else Provenance.VERIFIED,
            verified_at=verified.verified_at,
            knowledge=knowledge or KnowledgeContext(),
            reporting=reporting or ReportingContext(),
        )


def sanitize_client_hints(hints: ContextInput | None) -> ContextInput:
    """Client hints are untrusted suggestions only; authority always comes from server session."""
    return hints if hints is not None else ContextInput()


@dataclass(frozen=True, slots=True)
class _CacheKey:
    actor_id: str
    session_id: str
    role: Role
    project_id: str | None
    revision: int
    item_key: str


@dataclass(frozen=True, slots=True)
class _CacheEntry[T]:
    value: T
    expires_at: float
    stored_at: datetime
    project_id: str | None


class ScopedContextCache[T]:
    """Bounded, TTL-enforced, actor/session/project/revision-scoped read cache."""

    def __init__(
        self,
        *,
        max_entries: int = 256,
        ttl_s: float = 60.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if max_entries < 1 or ttl_s <= 0:
            raise ValueError("cache requires positive max_entries and ttl_s")
        self._max_entries = max_entries
        self._ttl_s = ttl_s
        self._clock = clock
        self._entries: OrderedDict[_CacheKey, _CacheEntry[T]] = OrderedDict()

    @staticmethod
    def _authorized(context: VerifiedContext, is_session_active: Callable[[str], bool]) -> bool:
        if not is_session_active(context.actor.session_id):
            return False
        project_id = context.scope.project_id
        if project_id is not None and project_id not in context.actor.permitted_project_ids:
            return False
        return True

    @staticmethod
    def _key(context: VerifiedContext, item_key: str) -> _CacheKey:
        return _CacheKey(
            actor_id=context.actor.actor_id,
            session_id=context.actor.session_id,
            role=context.actor.role,
            project_id=context.scope.project_id,
            revision=context.scope.revision,
            item_key=item_key,
        )

    def put(
        self,
        context: VerifiedContext,
        item_key: str,
        value: T,
        *,
        is_session_active: Callable[[str], bool],
    ) -> bool:
        if not self._authorized(context, is_session_active):
            return False
        key = self._key(context, item_key)
        self._entries[key] = _CacheEntry(
            value=value,
            expires_at=self._clock() + self._ttl_s,
            stored_at=datetime.now(UTC),
            project_id=context.scope.project_id,
        )
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return True

    def get(
        self,
        context: VerifiedContext,
        item_key: str,
        *,
        is_session_active: Callable[[str], bool],
    ) -> T | None:
        # 1. Authorize BEFORE reading cache.
        if not self._authorized(context, is_session_active):
            self.invalidate_session(context.actor.session_id)
            return None
        key = self._key(context, item_key)
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self._clock() > entry.expires_at or entry.project_id != context.scope.project_id:
            self._entries.pop(key, None)
            return None
        # 2. Re-verify authorization & live session BEFORE returning value.
        if not self._authorized(context, is_session_active):
            self.invalidate_session(context.actor.session_id)
            return None
        self._entries.move_to_end(key)
        return entry.value

    def invalidate_session(self, session_id: str) -> int:
        victims = [k for k in self._entries if k.session_id == session_id]
        for key in victims:
            self._entries.pop(key, None)
        return len(victims)

    def __len__(self) -> int:
        return len(self._entries)
