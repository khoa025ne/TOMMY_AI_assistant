import asyncio
import json
import re
import sqlite3
from base64 import urlsafe_b64decode, urlsafe_b64encode
from binascii import Error as Base64Error
from collections.abc import Callable, Coroutine, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import wraps
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from typing import Any
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import (
    URL,
    ColumnClause,
    ColumnElement,
    Connection,
    Engine,
    RowMapping,
    Select,
    column,
    create_engine,
    delete,
    event,
    literal,
    select,
    table,
    tuple_,
    update,
)
from sqlalchemy.dialects.sqlite import insert

from tommy.contracts.common import (
    ActorContext,
    EntityRef,
    EntityType,
    ErrorCode,
    Provenance,
    SafeError,
    Scope,
    VerifiedContext,
)
from tommy.contracts.storage import (
    AggregateUsage,
    CancelResult,
    ClaimStatus,
    ConversationDetail,
    ConversationPage,
    ConversationSummary,
    StoredTurn,
    TraceEvent,
    TraceReport,
    TurnClaim,
    UsageReport,
)
from tommy.contracts.turns import (
    GuideEvidence,
    GuideEvidenceKind,
    GuideProgress,
    TurnRequest,
    TurnResponse,
    TurnStatus,
    Usage,
)
from tommy.core.telemetry.trace import sanitize_event

Clock = Callable[[], datetime]
SESSION_TTL = timedelta(minutes=30)
ABANDONED_TURN_AFTER = timedelta(minutes=2)
HISTORY_RETENTION = timedelta(days=30)
TELEMETRY_RETENTION = timedelta(days=7)
MAX_REVISION = 10**12
MAX_TRACE_EVENTS = 100
REQUEST_PLACEHOLDER = "Nội dung yêu cầu đã được tối thiểu hóa."
CONVERSATION_TITLE = "Cuộc hội thoại Tommy"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")

sessions = table(
    "core_sessions",
    *(
        column(name)
        for name in (
            "session_id",
            "token_hash",
            "actor_json",
            "expires_at",
        )
    ),
)
conversations = table(
    "core_conversations",
    *(
        column(name)
        for name in (
            "conversation_id",
            "session_id",
            "actor_id",
            "project_id",
            "revision",
            "entity_type",
            "entity_id",
            "updated_at",
            "retired",
        )
    ),
)
turns = table(
    "core_turns",
    *(
        column(name)
        for name in (
            "turn_id",
            "conversation_id",
            "client_turn_id",
            "revision",
            "fingerprint",
            "mode",
            "created_at",
            "state",
            "response_json",
        )
    ),
)
operations = table("core_operations", column("turn_id"), column("kind"), column("operation_key"))
early_cancellations = table(
    "core_early_cancellations", column("session_id"), column("conversation_id"),
    column("client_turn_id"), column("revision"), column("project_id"), column("turn_id"),
)
guide_receipts = table(
    "core_guide_receipts", column("evidence_id"), column("session_id"), column("conversation_id"),
    column("binding"), column("observed_at"),
)
progresses = table(
    "core_guide_progress",
    *(
        column(name)
        for name in (
            "conversation_id",
            "scope_revision",
            "course_id",
            "version",
            "progress_revision",
            "progress_json",
            "updated_at",
        )
    ),
)
usage_entries = table(
    "core_usage",
    *(
        column(name)
        for name in (
            "turn_id",
            "usage_json",
            "created_at",
        )
    ),
)
trace_events = table(
    "core_trace_events",
    *(
        column(name)
        for name in (
            "event_id",
            "trace_id",
            "conversation_id",
            "revision",
            "event_json",
            "created_at",
        )
    ),
)


def create_sqlite_engine(path: Path) -> Engine:
    """Open an explicit local database path. Apply migrations before creating stores."""
    engine = create_engine(
        URL.create("sqlite+pysqlite", database=str(path.resolve())), hide_parameters=True
    )

    @event.listens_for(engine, "connect")
    def configure(connection: sqlite3.Connection, _: object) -> None:
        with closing(connection.cursor()) as cursor:
            cursor.execute("PRAGMA busy_timeout = 5000")
            cursor.execute("PRAGMA journal_mode = WAL")
            cursor.execute("PRAGMA foreign_keys = ON")

    return engine


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("storage clock must return an aware datetime")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _in_worker[**P, T](operation: Callable[P, T]) -> Callable[P, Coroutine[Any, Any, T]]:
    @wraps(operation)
    async def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
        return await asyncio.to_thread(operation, *args, **kwargs)

    return wrapped


@contextmanager
def _transaction(engine: Engine, *, write: bool = False) -> Iterator[Connection]:
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
        connection.commit()


def _have_actor(connection: Connection, actor: ActorContext, now: str) -> bool:
    stored = connection.execute(
        select(sessions.c.actor_json).where(
            sessions.c.session_id == actor.session_id, sessions.c.expires_at > now
        )
    ).scalar_one_or_none()
    return stored is not None and ActorContext.model_validate_json(stored) == actor


def _owned_conversations(actor: ActorContext) -> Select[Any]:
    return select(conversations).where(
        conversations.c.actor_id == actor.actor_id,
        conversations.c.session_id == actor.session_id,
        conversations.c.retired == 0,
        conversations.c.project_id.is_(None)
        | conversations.c.project_id.in_(actor.permitted_project_ids),
    )


def _owned_conversation(
    connection: Connection, actor: ActorContext, conversation_id: str
) -> RowMapping | None:
    return (
        connection.execute(
            _owned_conversations(actor).where(conversations.c.conversation_id == conversation_id)
        )
        .mappings()
        .one_or_none()
    )


def _scope_of(row: RowMapping) -> Scope:
    return Scope(
        conversation_id=row["conversation_id"],
        project_id=row["project_id"],
        revision=row["revision"],
    )


def _is_current_scope(connection: Connection, actor: ActorContext, scope: Scope, now: str) -> bool:
    if not _have_actor(connection, actor, now):
        return False
    row = _owned_conversation(connection, actor, scope.conversation_id)
    return row is not None and _scope_of(row) == scope


def _entity_fields(entity: EntityRef | None) -> tuple[str | None, str | None]:
    if entity is None:
        return None, None
    return entity.entity_type.value, entity.entity_id


def _entity_in_project(entity: EntityRef | None, project_id: str | None) -> bool:
    return entity is None or (
        project_id is not None
        and (entity.entity_type != EntityType.PROJECT or entity.entity_id == project_id)
    )


def _fingerprint(request: TurnRequest) -> str:
    payload = json.dumps(
        request.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return sha256(payload.encode()).hexdigest()


def _request_status(context: VerifiedContext, request: TurnRequest) -> ClaimStatus | None:
    project_id = context.scope.project_id
    if (
        context.scope.conversation_id != request.conversation_id
        or (project_id is not None and project_id not in context.actor.permitted_project_ids)
        or not _entity_in_project(context.entity, project_id)
    ):
        return ClaimStatus.FORBIDDEN
    hint = request.context
    if hint is None:
        return None
    if hint.project_id is not None and hint.project_id not in context.actor.permitted_project_ids:
        return ClaimStatus.FORBIDDEN
    if (
        (hint.project_id is not None and hint.project_id != project_id)
        or (hint.revision is not None and hint.revision != context.scope.revision)
        or (
            hint.entity_id is not None
            and (hint.entity_type, hint.entity_id) != _entity_fields(context.entity)
        )
    ):
        return ClaimStatus.CONFLICT
    return None


def _matches_context(row: RowMapping, context: VerifiedContext) -> bool:
    return _scope_of(row) == context.scope and (
        row["entity_type"],
        row["entity_id"],
    ) == _entity_fields(context.entity)


def _find_turn(connection: Connection, request: TurnRequest) -> RowMapping | None:
    return (
        connection.execute(
            select(turns).where(
                turns.c.conversation_id == request.conversation_id,
                turns.c.client_turn_id == request.client_turn_id,
            )
        )
        .mappings()
        .one_or_none()
    )


def _provenance(actor: ActorContext) -> Provenance:
    return Provenance.DEMO if actor.demo else Provenance.VERIFIED


def _cancelled_response(actor: ActorContext, scope: Scope, turn_id: str, now: datetime) -> TurnResponse:
    message = "Lượt trao đổi đã được hủy."
    return TurnResponse(
        turn_id=turn_id, status=TurnStatus.CANCELLED, message=message, scope=scope,
        provenance=_provenance(actor), usage=Usage(), trace_id=turn_id, as_of=now,
        error=SafeError(code=ErrorCode.CANCELLED, safe_message=message, retryable=False),
    )


def _public_response(encoded: str, now: datetime) -> TurnResponse:
    response = TurnResponse.model_validate_json(encoded)
    actions = tuple(action for action in response.actions if action.expires_at > now)
    guide = response.guide
    if (
        guide
        and guide.step
        and guide.step.target_action
        and guide.step.target_action.expires_at <= now
    ):
        guide = guide.model_copy(
            update={"step": guide.step.model_copy(update={"target_action": None})}
        )
    return response.model_copy(update={"actions": actions, "guide": guide})


def _summary(row: RowMapping) -> ConversationSummary:
    return ConversationSummary(
        scope=_scope_of(row),
        title=CONVERSATION_TITLE,
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _encode_cursor(kind: str, identifier: str) -> str:
    return urlsafe_b64encode(f"{kind}:{identifier}".encode()).decode().rstrip("=")


def _decode_cursor(kind: str, cursor: str) -> str | None:
    try:
        prefix, _, identifier = (
            urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().partition(":")
        )
    except (Base64Error, UnicodeDecodeError, ValueError):
        return None
    if prefix != kind or not IDENTIFIER.fullmatch(identifier):
        return None
    return identifier if _encode_cursor(kind, identifier) == cursor else None


def _page(
    connection: Connection,
    query: Select[Any],
    *,
    kind: str,
    ordered_time: ColumnClause[str],
    identity: ColumnClause[str],
    cursor: str | None,
    limit: int,
) -> tuple[list[RowMapping], str | None] | None:
    if cursor is not None:
        identifier = _decode_cursor(kind, cursor)
        if identifier is None:
            return None
        anchor = connection.execute(query.where(identity == identifier)).mappings().one_or_none()
        if anchor is None:
            return None
        query = query.where(
            tuple_(ordered_time, identity)
            < tuple_(literal(anchor[ordered_time.name]), literal(identifier))
        )
    rows = list(
        connection.execute(
            query.order_by(ordered_time.desc(), identity.desc()).limit(limit + 1)
        ).mappings()
    )
    if len(rows) > limit:
        visible = rows[:limit]
        return visible, _encode_cursor(kind, visible[-1][identity.name])
    return rows, None


class _Store:
    def __init__(self, engine: Engine, *, clock: Clock = _utc_now) -> None:
        self._engine = engine
        self._clock = clock


class SQLiteSessionStore(_Store):
    @_in_worker
    def issue(
        self, actor: ActorContext, *, ttl: timedelta = SESSION_TTL, max_active: int | None = None,
    ) -> str | None:
        """Issue an opaque token to the caller for one fresh, server-owned session ID."""
        if ttl <= timedelta(0):
            raise ValueError("session TTL must be positive")
        token = token_urlsafe(32)
        with _transaction(self._engine, write=True) as connection:
            now = self._clock()
            if max_active is not None and len(connection.execute(select(sessions.c.session_id).where(
                sessions.c.expires_at > _timestamp(now),
            ).limit(max_active)).all()) >= max_active:
                return None
            result = connection.execute(
                insert(sessions)
                .values(
                    session_id=actor.session_id,
                    token_hash=sha256(token.encode()).hexdigest(),
                    actor_json=actor.model_dump_json(),
                    expires_at=_timestamp(now + ttl),
                )
                .on_conflict_do_nothing(index_elements=[sessions.c.session_id])
            )
        return token if result.rowcount == 1 else None

    @_in_worker
    def resolve(self, session_token: str) -> ActorContext | None:
        if SESSION_TOKEN.fullmatch(session_token) is None:
            return None
        with _transaction(self._engine) as connection:
            stored = connection.execute(
                select(sessions.c.actor_json).where(
                    sessions.c.token_hash == sha256(session_token.encode()).hexdigest(),
                    sessions.c.expires_at > _timestamp(self._clock()),
                )
            ).scalar_one_or_none()
        return ActorContext.model_validate_json(stored) if stored is not None else None

    @_in_worker
    def revoke(self, session_id: str) -> None:
        with _transaction(self._engine, write=True) as connection:
            connection.execute(
                insert(sessions)
                .values(session_id=session_id)
                .on_conflict_do_update(
                    index_elements=[sessions.c.session_id],
                    set_={"token_hash": None, "actor_json": None, "expires_at": None},
                )
            )


class SQLiteConversationStore(_Store):
    @_in_worker
    def response_for_action(self, actor: ActorContext, scope: Scope, turn_id: str) -> TurnResponse | None:
        with _transaction(self._engine) as connection:
            now = self._clock()
            if not _is_current_scope(connection, actor, scope, _timestamp(now)):
                return None
            encoded = connection.execute(select(turns.c.response_json).where(
                turns.c.turn_id == turn_id, turns.c.conversation_id == scope.conversation_id,
                turns.c.revision == scope.revision, turns.c.state == "final",
                turns.c.created_at > _timestamp(now - HISTORY_RETENTION),
            )).scalar_one_or_none()
            return _public_response(encoded, now) if encoded else None

    @_in_worker
    def verified_scope(
        self, actor: ActorContext, conversation_id: str
    ) -> tuple[Scope, EntityRef | None] | None:
        with _transaction(self._engine) as connection:
            if not _have_actor(connection, actor, _timestamp(self._clock())):
                raise PermissionError("session unavailable")
            row = connection.execute(select(conversations).where(
                conversations.c.conversation_id == conversation_id
            )).mappings().one_or_none()
            if row is None:
                return None
            if (row["retired"] or row["actor_id"] != actor.actor_id or row["session_id"] != actor.session_id
                or (row["project_id"] is not None and row["project_id"] not in actor.permitted_project_ids)):
                raise LookupError("conversation unavailable")
            entity = None if row["entity_id"] is None else EntityRef(
                entity_type=EntityType(row["entity_type"]), entity_id=row["entity_id"],
            )
            return _scope_of(row), entity

    def _in_flight(self, connection: Connection, context: VerifiedContext, turn_id: str) -> bool:
        current = self._clock()
        now = _timestamp(current)
        if not _is_current_scope(connection, context.actor, context.scope, now):
            return False
        return connection.execute(select(turns.c.turn_id).where(
            turns.c.turn_id == turn_id, turns.c.conversation_id == context.scope.conversation_id,
            turns.c.revision == context.scope.revision, turns.c.state == "in_flight",
            turns.c.created_at > _timestamp(current - ABANDONED_TURN_AFTER),
        )).scalar_one_or_none() is not None

    @_in_worker
    def in_flight(self, context: VerifiedContext, turn_id: str) -> bool:
        with _transaction(self._engine) as connection:
            return self._in_flight(connection, context, turn_id)

    @_in_worker
    def reserve_operation(
        self, context: VerifiedContext, turn_id: str, kind: str, operation_key: str, limit: int,
    ) -> bool:
        # BEGIN IMMEDIATE linearizes admission with cancel, revoke, and revision changes.
        with _transaction(self._engine, write=True) as connection:
            if not self._in_flight(connection, context, turn_id):
                return False
            existing = connection.execute(select(operations.c.operation_key).where(
                operations.c.turn_id == turn_id, operations.c.kind == kind,
            )).scalars().all()
            if operation_key in existing or len(existing) >= limit:
                return False
            connection.execute(insert(operations).values(
                turn_id=turn_id, kind=kind, operation_key=operation_key,
            ))
            return True

    @_in_worker
    def claim(self, context: VerifiedContext, request: TurnRequest) -> TurnClaim:
        request_status = _request_status(context, request)
        if request_status is not None:
            return TurnClaim(status=request_status)
        actor = context.actor
        fingerprint = _fingerprint(request)
        with _transaction(self._engine, write=True) as connection:
            current = self._clock()
            now = _timestamp(current)
            if not _have_actor(connection, actor, now):
                return TurnClaim(status=ClaimStatus.FORBIDDEN)
            existing = (
                connection.execute(
                    select(conversations).where(
                        conversations.c.conversation_id == request.conversation_id
                    )
                )
                .mappings()
                .one_or_none()
            )
            if existing is None:
                entity_type, entity_id = _entity_fields(context.entity)
                connection.execute(
                    insert(conversations).values(
                        conversation_id=request.conversation_id,
                        session_id=actor.session_id,
                        actor_id=actor.actor_id,
                        project_id=context.scope.project_id,
                        revision=context.scope.revision,
                        entity_type=entity_type,
                        entity_id=entity_id,
                        updated_at=now,
                    )
                )
            else:
                if (
                    existing["actor_id"] != actor.actor_id
                    or existing["session_id"] != actor.session_id
                ):
                    return TurnClaim(status=ClaimStatus.FORBIDDEN)
                if existing["retired"] or not _matches_context(existing, context):
                    return TurnClaim(status=ClaimStatus.CONFLICT)
            turn = _find_turn(connection, request)
            if turn is not None:
                if turn["fingerprint"] != fingerprint or turn["revision"] != context.scope.revision:
                    return TurnClaim(status=ClaimStatus.CONFLICT)
                turn_id = turn["turn_id"]
                if turn["state"] == "in_flight":
                    if turn["created_at"] > _timestamp(current - ABANDONED_TURN_AFTER):
                        return TurnClaim(status=ClaimStatus.IN_FLIGHT, turn_id=turn_id)
                    recovered = self._recover_turn(connection, context, turn_id, current)
                    return TurnClaim(status=ClaimStatus.REPLAY, turn_id=turn_id, response=recovered)
                result = _public_response(turn["response_json"], current)
                return TurnClaim(status=ClaimStatus.REPLAY, turn_id=turn_id, response=result)
            early = connection.execute(select(early_cancellations.c.turn_id).where(
                early_cancellations.c.session_id == actor.session_id,
                early_cancellations.c.conversation_id == request.conversation_id,
                early_cancellations.c.client_turn_id == request.client_turn_id,
                early_cancellations.c.revision == context.scope.revision,
                early_cancellations.c.project_id == context.scope.project_id,
            )).scalar_one_or_none()
            turn_id = early or uuid4().hex
            response = _cancelled_response(actor, context.scope, turn_id, current) if early else None
            connection.execute(
                insert(turns).values(
                    turn_id=turn_id,
                    conversation_id=request.conversation_id,
                    client_turn_id=request.client_turn_id,
                    revision=context.scope.revision,
                    fingerprint=fingerprint,
                    mode=request.mode.value,
                    created_at=now,
                    state="cancelled" if response else "in_flight",
                    response_json=response.model_dump_json() if response else None,
                )
            )
            connection.execute(
                update(conversations)
                .where(conversations.c.conversation_id == request.conversation_id)
                .values(updated_at=now)
            )
            return TurnClaim(
                status=ClaimStatus.REPLAY if response else ClaimStatus.NEW,
                turn_id=turn_id, response=response,
            )

    @staticmethod
    def _recover_turn(
        connection: Connection, context: VerifiedContext, turn_id: str, current: datetime,
    ) -> TurnResponse:
        # Keep the original identity and reservations. The dead worker's outcomes are unknown.
        booked = list(connection.execute(
            select(operations.c.kind).where(operations.c.turn_id == turn_id)
        ).scalars())
        message = "Lượt trước đã quá hạn. Bạn có thể gửi một lượt mới."
        response = TurnResponse(
            turn_id=turn_id, status=TurnStatus.ERROR, message=message,
            scope=context.scope, provenance=_provenance(context.actor), trace_id=turn_id,
            as_of=current, error=SafeError(code=ErrorCode.TIMEOUT, safe_message=message, retryable=False),
            usage=Usage(
                model_attempts=booked.count("model"),
                tool_calls=booked.count("tool"),
                retrieval_calls=booked.count("retrieval"),
            ),
        )
        connection.execute(
            update(turns).where(turns.c.turn_id == turn_id)
            .values(state="final", response_json=response.model_dump_json())
        )
        return response

    @_in_worker
    def finalize(
        self, context: VerifiedContext, request: TurnRequest, response: TurnResponse
    ) -> bool:
        if (
            _request_status(context, request) is not None
            or response.scope != context.scope
            or response.provenance != _provenance(context.actor)
        ):
            return False
        # The orchestrator supplies only its validated public output. Never store the request text.
        encoded = response.model_dump_json()
        try:
            TurnResponse.model_validate_json(encoded)
        except ValidationError:
            return False
        cancelled = response.status == TurnStatus.CANCELLED
        if cancelled and (response.error is None or response.error.code != ErrorCode.CANCELLED):
            return False
        # A settled cancellation can replace only the provisional cancellation response.
        eligible = ("in_flight", "cancelled_unaccounted") if cancelled else ("in_flight",)
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if not _have_actor(connection, context.actor, now):
                return False
            row = _owned_conversation(connection, context.actor, request.conversation_id)
            if row is None or not _matches_context(row, context):
                return False
            updated = connection.execute(
                update(turns)
                .where(
                    turns.c.turn_id == response.turn_id,
                    turns.c.conversation_id == request.conversation_id,
                    turns.c.client_turn_id == request.client_turn_id,
                    turns.c.revision == context.scope.revision,
                    turns.c.fingerprint == _fingerprint(request),
                    turns.c.state.in_(eligible),
                )
                .values(
                    state="cancelled" if cancelled else "final",
                    response_json=encoded,
                )
            )
            if updated.rowcount != 1:
                return False
            connection.execute(
                update(conversations)
                .where(conversations.c.conversation_id == request.conversation_id)
                .values(updated_at=now)
            )
            return True

    @_in_worker
    def cancel(self, actor: ActorContext, turn_id: str) -> CancelResult | None:
        with _transaction(self._engine, write=True) as connection:
            current = self._clock()
            now = _timestamp(current)
            if not _have_actor(connection, actor, now):
                return None
            turn = (
                connection.execute(select(turns).where(turns.c.turn_id == turn_id))
                .mappings()
                .one_or_none()
            )
            if turn is None or turn["state"] == "expired":
                return None
            row = _owned_conversation(connection, actor, turn["conversation_id"])
            if row is None or row["revision"] != turn["revision"]:
                return None
            return self._cancel_row(connection, actor, row, turn, current)

    @staticmethod
    def _cancel_row(
        connection: Connection, actor: ActorContext, row: RowMapping, turn: RowMapping,
        current: datetime,
    ) -> CancelResult:
        turn_id = turn["turn_id"]
        if turn["state"] == "final":
            return CancelResult(turn_id=turn_id, status="already_final")
        if turn["state"] == "in_flight":
            response = _cancelled_response(actor, _scope_of(row), turn_id, current)
            connection.execute(update(turns).where(turns.c.turn_id == turn_id).values(
                state="cancelled_unaccounted", response_json=response.model_dump_json(),
            ))
            connection.execute(update(conversations).where(
                conversations.c.conversation_id == row["conversation_id"],
            ).values(updated_at=_timestamp(current)))
        return CancelResult(turn_id=turn_id, status="cancelled")

    @_in_worker
    def cancel_client(self, actor: ActorContext, scope: Scope, client_turn_id: str) -> CancelResult | None:
        with _transaction(self._engine, write=True) as connection:
            now = self._clock()
            if not _have_actor(connection, actor, _timestamp(now)):
                return None
            existing = connection.execute(select(conversations).where(
                conversations.c.conversation_id == scope.conversation_id,
            )).mappings().one_or_none()
            if existing is not None:
                row = _owned_conversation(connection, actor, scope.conversation_id)
                if row is None or _scope_of(row) != scope:
                    return None
                turn = connection.execute(select(turns).where(
                    turns.c.conversation_id == scope.conversation_id,
                    turns.c.client_turn_id == client_turn_id,
                )).mappings().one_or_none()
                if turn is not None:
                    if turn["revision"] != scope.revision or turn["state"] == "expired":
                        return None
                    return self._cancel_row(connection, actor, row, turn, now)
            elif scope.revision != 0 or scope.project_id not in actor.permitted_project_ids:
                return None
            keys = dict(session_id=actor.session_id, conversation_id=scope.conversation_id,
                        client_turn_id=client_turn_id, revision=scope.revision)
            prior = connection.execute(select(early_cancellations.c.turn_id).filter_by(**keys)).scalar_one_or_none()
            turn_id = prior or uuid4().hex
            if prior is None:
                connection.execute(insert(early_cancellations).values(
                    **keys, project_id=scope.project_id, turn_id=turn_id,
                ))
            return CancelResult(turn_id=turn_id, status="cancelled")

    @_in_worker
    def switch_scope(
        self,
        actor: ActorContext,
        scope: Scope,
        *,
        project_id: str | None,
        entity: EntityRef | None = None,
    ) -> Scope | None:
        if (
            project_id is not None and project_id not in actor.permitted_project_ids
        ) or not _entity_in_project(entity, project_id):
            return None
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if not _have_actor(connection, actor, now):
                return None
            row = _owned_conversation(connection, actor, scope.conversation_id)
            if row is None or _scope_of(row) != scope:
                return None
            entity_type, entity_id = _entity_fields(entity)
            if (project_id, entity_type, entity_id) == (
                row["project_id"],
                row["entity_type"],
                row["entity_id"],
            ):
                return scope
            if scope.revision >= MAX_REVISION:
                return None
            new_scope = Scope(
                conversation_id=scope.conversation_id,
                project_id=project_id,
                revision=scope.revision + 1,
            )
            connection.execute(
                update(conversations)
                .where(conversations.c.conversation_id == scope.conversation_id)
                .values(
                    project_id=project_id,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    revision=new_scope.revision,
                    updated_at=now,
                )
            )
            return new_scope

    @_in_worker
    def list(self, actor: ActorContext, cursor: str | None, limit: int) -> ConversationPage:
        with _transaction(self._engine) as connection:
            if not _have_actor(connection, actor, _timestamp(self._clock())):
                return ConversationPage(items=())
            page = _page(
                connection,
                _owned_conversations(actor),
                kind="conversation",
                ordered_time=conversations.c.updated_at,
                identity=conversations.c.conversation_id,
                cursor=cursor,
                limit=max(1, min(100, limit)),
            )
            if page is None:
                return ConversationPage(items=())
            rows, next_cursor = page
            return ConversationPage(
                items=tuple(_summary(row) for row in rows), next_cursor=next_cursor
            )

    @_in_worker
    def get(
        self, actor: ActorContext, conversation_id: str, cursor: str | None, limit: int
    ) -> ConversationDetail | None:
        with _transaction(self._engine) as connection:
            current = self._clock()
            if not _have_actor(connection, actor, _timestamp(current)):
                return None
            conversation = _owned_conversation(connection, actor, conversation_id)
            if conversation is None:
                return None
            query = select(turns).where(
                turns.c.conversation_id == conversation_id,
                turns.c.revision == conversation["revision"],
                turns.c.state.in_(("final", "cancelled", "cancelled_unaccounted")),
            )
            page = _page(
                connection,
                query,
                kind="turn",
                ordered_time=turns.c.created_at,
                identity=turns.c.turn_id,
                cursor=cursor,
                limit=max(1, min(100, limit)),
            )
            if page is None:
                return None
            rows, next_cursor = page
            stored = tuple(
                StoredTurn(
                    request=TurnRequest(
                        conversation_id=conversation_id,
                        client_turn_id=row["client_turn_id"],
                        mode=row["mode"],
                        message=REQUEST_PLACEHOLDER,
                    ),
                    response=_public_response(row["response_json"], current),
                )
                for row in rows
            )
            return ConversationDetail(
                conversation=_summary(conversation), turns=stored, next_cursor=next_cursor
            )


class SQLiteGuideProgressStore(_Store):
    def __init__(self, engine: Engine, scope: Scope, *, clock: Clock = _utc_now) -> None:
        """Bind a verified scope because the guide port omits scope from its methods."""
        super().__init__(engine, clock=clock)
        self._scope = scope

    @staticmethod
    def _binding(context: VerifiedContext, course: str, version: str, predicate: str, evidence: GuideEvidence) -> str:
        fields = (
            context.actor.model_dump_json(), context.entity.model_dump_json() if context.entity else "",
            course, version, predicate, evidence.model_dump_json(),
        )
        return sha256("\x00".join(fields).encode()).hexdigest()

    @_in_worker
    def attest(
        self, context: VerifiedContext, course: str, version: str, predicate: str, evidence: GuideEvidence,
    ) -> bool:
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if (context.scope != evidence.scope or evidence.entity != context.entity
                or not _is_current_scope(connection, context.actor, context.scope, now)):
                return False
            connection.execute(insert(guide_receipts).values(
                evidence_id=evidence.evidence_id, session_id=context.actor.session_id,
                conversation_id=context.scope.conversation_id, observed_at=_timestamp(evidence.observed_at),
                binding=self._binding(context, course, version, predicate, evidence),
            ))
            return True

    def has_receipt(
        self, context: VerifiedContext, course: str, version: str, predicate: str, evidence: GuideEvidence,
    ) -> bool:
        with _transaction(self._engine) as connection:
            if not _is_current_scope(connection, context.actor, context.scope, _timestamp(self._clock())):
                return False
            return connection.execute(select(guide_receipts.c.evidence_id).where(
                guide_receipts.c.evidence_id == evidence.evidence_id,
                guide_receipts.c.session_id == context.actor.session_id,
                guide_receipts.c.conversation_id == context.scope.conversation_id,
                guide_receipts.c.binding == self._binding(context, course, version, predicate, evidence),
            )).scalar_one_or_none() is not None

    def _key(self, course_id: str, version: str) -> tuple[ColumnElement[bool], ...]:
        return (
            progresses.c.conversation_id == self._scope.conversation_id,
            progresses.c.scope_revision == self._scope.revision,
            progresses.c.course_id == course_id,
            progresses.c.version == version,
        )

    @_in_worker
    def get(self, actor: ActorContext, course_id: str, version: str) -> GuideProgress | None:
        with _transaction(self._engine) as connection:
            if not _is_current_scope(connection, actor, self._scope, _timestamp(self._clock())):
                return None
            stored = connection.execute(
                select(progresses.c.progress_json).where(*self._key(course_id, version))
            ).scalar_one_or_none()
        return GuideProgress.model_validate_json(stored) if stored is not None else None

    @_in_worker
    def save(self, actor: ActorContext, progress: GuideProgress, expected_revision: int) -> bool:
        if (
            progress.actor_id != actor.actor_id
            or progress.provenance != _provenance(actor)
            or expected_revision < 0
            or progress.revision != expected_revision + 1
            or any(
                item.scope != self._scope
                or (item.kind == GuideEvidenceKind.DEMO_EVENT and not actor.demo)
                for item in progress.completed
            )
        ):
            return False
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if not _is_current_scope(connection, actor, self._scope, now):
                return False
            values = {
                "progress_revision": progress.revision,
                "progress_json": progress.model_dump_json(),
                "updated_at": now,
            }
            if expected_revision == 0:
                result = connection.execute(
                    insert(progresses)
                    .values(
                        conversation_id=self._scope.conversation_id,
                        scope_revision=self._scope.revision,
                        course_id=progress.course_id,
                        version=progress.version,
                        **values,
                    )
                    .on_conflict_do_nothing()
                )
            else:
                result = connection.execute(
                    update(progresses)
                    .where(
                        *self._key(progress.course_id, progress.version),
                        progresses.c.progress_revision == expected_revision,
                    )
                    .values(**values)
                )
            return result.rowcount == 1


class SQLiteUsageStore(_Store):
    @_in_worker
    def aggregate(self, actor: ActorContext) -> UsageReport | None:
        now = self._clock()
        start = now - TELEMETRY_RETENTION
        with _transaction(self._engine) as connection:
            if not actor.developer or not _have_actor(connection, actor, _timestamp(now)):
                return None
            current = _owned_conversations(actor).subquery()
            rows = connection.execute(select(usage_entries.c.usage_json).join_from(
                usage_entries, turns, usage_entries.c.turn_id == turns.c.turn_id,
            ).join(current, (turns.c.conversation_id == current.c.conversation_id) & (
                turns.c.revision == current.c.revision
            )).where(
                turns.c.state != "expired", usage_entries.c.created_at >= _timestamp(start),
            )).scalars().all()
        usage = [Usage.model_validate_json(row) for row in rows]
        nullable = {"input_tokens", "output_tokens", "estimated_vnd", "reported_vnd"}
        totals: dict[str, int | Decimal | None] = {}
        for name in AggregateUsage.model_fields:
            values = [getattr(item, name) for item in usage if name not in nullable or item.model_attempts]
            totals[name] = None if name in nullable and (not values or None in values) else sum(values)
        return UsageReport(from_time=start, to_time=now, usage=AggregateUsage.model_validate(totals))

    @_in_worker
    def record(self, actor: ActorContext, scope: Scope, turn_id: str, usage: Usage) -> None:
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if not _is_current_scope(connection, actor, scope, now):
                return
            target = connection.execute(
                select(turns.c.turn_id).where(
                    turns.c.turn_id == turn_id,
                    turns.c.conversation_id == scope.conversation_id,
                    turns.c.revision == scope.revision,
                    turns.c.state != "expired",
                )
            ).scalar_one_or_none()
            if target is not None:
                connection.execute(
                    insert(usage_entries)
                    .values(
                        turn_id=turn_id,
                        usage_json=usage.model_dump_json(),
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=[usage_entries.c.turn_id])
                )

    @_in_worker
    def read(self, actor: ActorContext, scope: Scope, turn_id: str) -> Usage | None:
        with _transaction(self._engine) as connection:
            if not _is_current_scope(connection, actor, scope, _timestamp(self._clock())):
                return None
            stored = connection.execute(
                select(usage_entries.c.usage_json)
                .join_from(usage_entries, turns, usage_entries.c.turn_id == turns.c.turn_id)
                .where(
                    turns.c.turn_id == turn_id,
                    turns.c.conversation_id == scope.conversation_id,
                    turns.c.revision == scope.revision,
                    turns.c.state != "expired",
                )
            ).scalar_one_or_none()
        return Usage.model_validate_json(stored) if stored is not None else None

    @_in_worker
    def record_trace(self, actor: ActorContext, scope: Scope, event: TraceEvent) -> None:
        sanitized = sanitize_event(event)
        if sanitized is None:
            return
        with _transaction(self._engine, write=True) as connection:
            now = _timestamp(self._clock())
            if not _is_current_scope(connection, actor, scope, now):
                return
            records = connection.execute(
                select(trace_events.c.conversation_id, trace_events.c.revision)
                .where(trace_events.c.trace_id == sanitized.trace_id)
                .limit(MAX_TRACE_EVENTS)
            ).all()
            if len(records) >= MAX_TRACE_EVENTS or (
                records and tuple(records[0]) != (scope.conversation_id, scope.revision)
            ):
                return
            connection.execute(
                insert(trace_events).values(
                    trace_id=sanitized.trace_id,
                    conversation_id=scope.conversation_id,
                    revision=scope.revision,
                    event_json=sanitized.model_dump_json(),
                    created_at=now,
                )
            )

    @_in_worker
    def read_trace(self, actor: ActorContext, trace_id: str) -> TraceReport | None:
        if not actor.developer:
            return None
        with _transaction(self._engine) as connection:
            if not _have_actor(connection, actor, _timestamp(self._clock())):
                return None
            current_scopes = _owned_conversations(actor).subquery()
            records = (
                connection.execute(
                    select(trace_events.c.event_json)
                    .join_from(
                        trace_events,
                        current_scopes,
                        (trace_events.c.conversation_id == current_scopes.c.conversation_id)
                        & (trace_events.c.revision == current_scopes.c.revision),
                    )
                    .where(trace_events.c.trace_id == trace_id)
                    .order_by(trace_events.c.event_id)
                )
                .scalars()
                .all()
            )
        if not records:
            return None
        return TraceReport(
            trace_id=trace_id, events=tuple(TraceEvent.model_validate_json(row) for row in records)
        )


@_in_worker
def prune_storage(
    engine: Engine,
    *,
    clock: Clock = _utc_now,
    history_retention: timedelta = HISTORY_RETENTION,
    telemetry_retention: timedelta = TELEMETRY_RETENTION,
) -> None:
    """Purge local content while preserving ownership and dedup tombstones.

    The composition root schedules this operation. Expired tokens are already
    denied at access. Retired conversations keep IDs/owner/revision, with
    project, entity, messages and linked records removed transactionally.
    Within an active conversation an expired turn ID cannot run again.
    """
    if min(history_retention, telemetry_retention) <= timedelta(0):
        raise ValueError("retention periods must be positive")
    with _transaction(engine, write=True) as connection:
        current = clock()
        now = _timestamp(current)
        history_cutoff = _timestamp(current - history_retention)
        telemetry_cutoff = _timestamp(current - telemetry_retention)
        connection.execute(
            update(sessions)
            .where(sessions.c.expires_at <= now)
            .values(
                token_hash=None,
                actor_json=None,
                expires_at=None,
            )
        )
        inactive_sessions = select(sessions.c.session_id).where(sessions.c.expires_at.is_(None))
        connection.execute(
            update(conversations)
            .where(
                conversations.c.retired == 0,
                (conversations.c.updated_at <= history_cutoff)
                | conversations.c.session_id.in_(inactive_sessions),
            )
            .values(retired=True, project_id=None, entity_type=None, entity_id=None)
        )
        retired = select(conversations.c.conversation_id).where(conversations.c.retired == 1)
        retired_turns = select(turns.c.turn_id).where(turns.c.conversation_id.in_(retired))
        connection.execute(
            delete(usage_entries).where(
                (usage_entries.c.created_at <= telemetry_cutoff)
                | usage_entries.c.turn_id.in_(retired_turns)
            )
        )
        connection.execute(
            delete(trace_events).where(
                (trace_events.c.created_at <= telemetry_cutoff)
                | trace_events.c.conversation_id.in_(retired)
            )
        )
        connection.execute(
            delete(progresses).where(
                (progresses.c.updated_at <= history_cutoff)
                | progresses.c.conversation_id.in_(retired)
            )
        )
        inactive_or_expired_turns = select(turns.c.turn_id).where(
            turns.c.conversation_id.in_(retired) | (turns.c.created_at <= history_cutoff)
        )
        connection.execute(
            delete(operations).where(operations.c.turn_id.in_(inactive_or_expired_turns))
        )
        connection.execute(
            delete(early_cancellations).where(
                early_cancellations.c.session_id.in_(inactive_sessions)
                | early_cancellations.c.conversation_id.in_(retired)
            )
        )
        connection.execute(
            delete(guide_receipts).where(
                (guide_receipts.c.observed_at <= history_cutoff)
                | guide_receipts.c.session_id.in_(inactive_sessions)
                | guide_receipts.c.conversation_id.in_(retired)
            )
        )
        connection.execute(delete(turns).where(turns.c.conversation_id.in_(retired)))
        connection.execute(
            update(turns)
            .where(
                turns.c.created_at <= history_cutoff,
                turns.c.state != "expired",
            )
            .values(state="expired", fingerprint=None, response_json=None)
        )
