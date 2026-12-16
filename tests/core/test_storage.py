import asyncio
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError

from tommy.contracts.actions import ActionDecision, NavigateAction, NavigateData
from tommy.contracts.common import (
    ActorContext,
    ContextInput,
    EntityRef,
    EntityType,
    ErrorCode,
    Mode,
    Provenance,
    Role,
    SafeError,
    Scope,
    ScreenId,
    VerifiedContext,
)
from tommy.contracts.storage import ClaimStatus, TraceEvent, TraceEventKind, TraceMetadata
from tommy.contracts.tools import Capability
from tommy.contracts.turns import (
    GuideEvidence,
    GuideEvidenceKind,
    GuideProgress,
    TurnRequest,
    TurnResponse,
    TurnStatus,
    Usage,
)
from tommy.core.model.provider import ProviderAdapter
from tommy.core.orchestrator.engine import CoreOrchestrator
from tommy.core.storage.repositories import (
    SQLiteConversationStore,
    SQLiteGuideProgressStore,
    SQLiteSessionStore,
    SQLiteUsageStore,
    create_sqlite_engine,
    prune_storage,
)

NOW = datetime(2026, 12, 16, 3, tzinfo=UTC)
REQUEST_MARKER = "synthetic-private-input-marker"


def migrate(engine: Engine, direction: str) -> None:
    paths = ("0001_core.py", "0002_integration.py")
    for name in paths if direction == "upgrade" else reversed(paths):
        path = Path(__file__).resolve().parents[2] / "migrations" / "core" / name
        spec = spec_from_file_location("test_core_revision", path)
        assert spec is not None and spec.loader is not None
        revision = module_from_spec(spec)
        spec.loader.exec_module(revision)
        with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
            getattr(revision, direction)()


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    database = create_sqlite_engine(tmp_path / "tommy.sqlite")
    migrate(database, "upgrade")
    try:
        yield database
    finally:
        database.dispose()


def actor(actor_id: str = "fixture-pm", session_id: str = "session-one") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        display_name="Fixture PM",
        role=Role.PM,
        permitted_project_ids=("A", "B"),
        session_id=session_id,
        demo=True,
        developer=True,
    )


def context(owner: ActorContext, name: str = "conversation-one") -> VerifiedContext:
    return VerifiedContext(
        actor=owner,
        scope=Scope(conversation_id=name, project_id="A", revision=0),
        entity=EntityRef(entity_type=EntityType.INCIDENT, entity_id="fixture-incident"),
        verified_at=NOW,
    )


def request(verified: VerifiedContext, client_id: str = "client-one") -> TurnRequest:
    assert verified.entity is not None
    return TurnRequest(
        conversation_id=verified.scope.conversation_id,
        client_turn_id=client_id,
        mode=Mode.ASSISTANT,
        message=REQUEST_MARKER,
        context=ContextInput(
            project_id=verified.scope.project_id,
            entity_type=verified.entity.entity_type,
            entity_id=verified.entity.entity_id,
            revision=verified.scope.revision,
        ),
    )


def response(verified: VerifiedContext, turn_id: str) -> TurnResponse:
    return TurnResponse(
        turn_id=turn_id,
        status=TurnStatus.OK,
        message="DEMO. Đã kiểm tra hồ sơ mẫu.",
        scope=verified.scope,
        provenance=Provenance.DEMO,
        actions=(
            NavigateAction(
                type="NAVIGATE",
                action_id="fixture-action",
                label="DEMO. Mở trang sự cố",
                scope=verified.scope,
                provenance=Provenance.DEMO,
                expires_at=NOW + timedelta(minutes=1),
                evidence_ids=("fixture-source",),
                data=NavigateData(screen_id=ScreenId.INCIDENTS),
            ),
        ),
        usage=Usage(model_attempts=1, model_successes=1),
        trace_id=uuid4().hex,
        as_of=NOW,
    )


def dump(engine: Engine) -> str:
    assert engine.url.database is not None
    with closing(sqlite3.connect(engine.url.database)) as connection:
        return "\n".join(connection.iterdump())


def test_session_scope(engine: Engine) -> None:
    async def exercise() -> None:
        sessions = SQLiteSessionStore(engine, clock=lambda: NOW)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        owner, other = actor(), actor("other-pm", "other-session")
        rotated = actor(session_id="rotated-session")
        verified = context(owner)
        first = request(verified)
        token = await sessions.issue(owner)
        assert token is not None and await sessions.resolve(token) == owner
        assert await sessions.issue(other)
        assert await sessions.issue(rotated)
        assert token not in dump(engine)
        claim = await conversations.claim(verified, first)
        assert claim.status == ClaimStatus.NEW and claim.turn_id
        assert await conversations.finalize(verified, first, response(verified, claim.turn_id))
        detail = await conversations.get(owner, first.conversation_id, None, 20)
        assert detail is not None and len(detail.turns) == 1
        assert detail.turns[0].response.actions
        assert REQUEST_MARKER not in detail.model_dump_json() and REQUEST_MARKER not in dump(engine)
        other_actor_detail = await conversations.get(other, first.conversation_id, None, 20)
        assert await conversations.get(rotated, first.conversation_id, None, 20) is None
        assert (await conversations.claim(context(rotated), first)).status == ClaimStatus.FORBIDDEN

        pending = request(verified, "pending")
        pending_claim = await conversations.claim(verified, pending)
        assert pending_claim.status == ClaimStatus.NEW and pending_claim.turn_id
        expected = Scope(conversation_id=first.conversation_id, project_id="B", revision=1)
        switched = await conversations.switch_scope(owner, verified.scope, project_id="B")
        assert switched == expected
        assert await conversations.switch_scope(owner, verified.scope, project_id="A") is None
        assert not await conversations.finalize(
            verified, pending, response(verified, pending_claim.turn_id)
        )
        assert (await conversations.claim(verified, first)).status == ClaimStatus.CONFLICT
        new_detail = await conversations.get(owner, first.conversation_id, None, 20)
        assert new_detail is not None and new_detail.conversation.scope == expected
        assert not new_detail.turns
        await sessions.revoke(owner.session_id)
        revoked_actor = await sessions.resolve(token)
        assert other_actor_detail is None and revoked_actor is None
        assert await sessions.issue(owner) is None
        assert await conversations.get(owner, first.conversation_id, None, 20) is None
        assert not (await conversations.list(owner, None, 20)).items

    asyncio.run(exercise())


def test_sqlite_race(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        verified = context(owner)
        same = request(verified)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        assert await SQLiteSessionStore(engine, clock=lambda: NOW).issue(owner)
        claims = await asyncio.gather(*(conversations.claim(verified, same) for _ in range(8)))
        assert sum(claim.status == ClaimStatus.NEW for claim in claims) == 1
        assert sum(claim.status == ClaimStatus.IN_FLIGHT for claim in claims) == 7
        ids = {claim.turn_id for claim in claims}
        assert len(ids) == 1
        turn_id = ids.pop()
        assert turn_id is not None
        for conflict in (
            same.model_copy(update={"message": "different"}),
            same.model_copy(update={"mode": Mode.GUIDE}),
        ):
            assert (await conversations.claim(verified, conflict)).status == ClaimStatus.CONFLICT
            assert not await conversations.finalize(verified, conflict, response(verified, turn_id))
        safe_output = response(verified, turn_id)
        assert await conversations.finalize(verified, same, safe_output)
        replay = await conversations.claim(verified, same)
        assert replay.status == ClaimStatus.REPLAY and replay.response == safe_output
        assert not await conversations.finalize(verified, same, safe_output)
        result = await conversations.cancel(owner, turn_id)
        assert result is not None and result.status == "already_final"

    asyncio.run(exercise())


def test_claim_rejects_inconsistent_verified_project(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        original = context(owner)
        corrupted = original.model_copy(
            update={
                "scope": Scope(
                    conversation_id="conversation-one", project_id="outside", revision=0
                ),
            }
        )
        assert await SQLiteSessionStore(engine, clock=lambda: NOW).issue(owner)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        no_hint = request(original).model_copy(update={"context": None})
        assert (await conversations.claim(corrupted, no_hint)).status == ClaimStatus.FORBIDDEN
        assert (await conversations.claim(original, no_hint)).status == ClaimStatus.NEW

    asyncio.run(exercise())


def test_cancel_and_expired_scope_never_resurrect(engine: Engine) -> None:
    async def exercise() -> None:
        current = NOW
        owner = actor()
        verified = context(owner)
        first = request(verified)
        sessions = SQLiteSessionStore(engine, clock=lambda: current)
        conversations = SQLiteConversationStore(engine, clock=lambda: current)
        token = await sessions.issue(owner, ttl=timedelta(minutes=2))
        assert token is not None
        first_claim = await conversations.claim(verified, first)
        assert first_claim.turn_id is not None
        turns = await asyncio.gather(
            conversations.cancel(owner, first_claim.turn_id),
            conversations.cancel(owner, first_claim.turn_id),
        )
        assert all(turn is not None and turn.status == "cancelled" for turn in turns)
        assert not await conversations.finalize(
            verified, first, response(verified, first_claim.turn_id)
        )
        replay = await conversations.claim(verified, first)
        assert replay.status == ClaimStatus.REPLAY and replay.response
        assert replay.response.status == TurnStatus.CANCELLED
        assert (
            replay.response.error is not None and replay.response.error.code == ErrorCode.CANCELLED
        )
        accounted = TurnResponse(
            turn_id=first_claim.turn_id,
            status=TurnStatus.CANCELLED,
            message="Lượt trao đổi đã được hủy.",
            scope=verified.scope,
            provenance=Provenance.DEMO,
            usage=Usage(model_attempts=1),
            trace_id=uuid4().hex,
            as_of=NOW,
            error=SafeError(
                code=ErrorCode.CANCELLED,
                safe_message="Lượt trao đổi đã được hủy.",
                retryable=False,
            ),
        )
        assert await conversations.finalize(verified, first, accounted)
        assert not await conversations.finalize(verified, first, accounted)
        assert (await conversations.claim(verified, first)).response == accounted
        second = request(verified, "client-two")
        second_claim = await conversations.claim(verified, second)
        assert second_claim.turn_id is not None
        current += timedelta(minutes=2)
        assert await sessions.resolve(token) is None
        assert await sessions.issue(owner) is None
        assert await conversations.cancel(owner, second_claim.turn_id) is None
        assert not await conversations.finalize(
            verified, second, response(verified, second_claim.turn_id)
        )
        assert (await conversations.claim(verified, first)).status == ClaimStatus.FORBIDDEN

    asyncio.run(exercise())


def test_entity_scope_and_pagination(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        other = actor("foreign", "foreign-session")
        sessions = SQLiteSessionStore(engine, clock=lambda: NOW)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        assert await sessions.issue(owner) and await sessions.issue(other)
        first = context(owner, "a")
        second = context(owner, "b")
        outside = context(other, "outside")
        for verified in (first, second, outside):
            for client_id in ("one", "two"):
                supplied = request(verified, client_id)
                claim = await conversations.claim(verified, supplied)
                assert claim.turn_id is not None
                assert await conversations.finalize(
                    verified, supplied, response(verified, claim.turn_id)
                )
        shifted = first.model_copy(
            update={
                "entity": EntityRef(entity_type=EntityType.INCIDENT, entity_id="other-incident")
            }
        )
        assert (await conversations.claim(shifted, request(shifted, "three"))).status == (
            ClaimStatus.CONFLICT
        )
        first_page = await conversations.list(owner, None, 1)
        assert len(first_page.items) == 1 and first_page.next_cursor is not None
        second_page = await conversations.list(owner, first_page.next_cursor, 1)
        assert len(second_page.items) == 1 and second_page.next_cursor is None
        assert {
            first_page.items[0].scope.conversation_id,
            second_page.items[0].scope.conversation_id,
        } == {"a", "b"}
        assert not (await conversations.list(other, first_page.next_cursor, 1)).items
        detail = await conversations.get(owner, "a", None, 1)
        assert detail is not None and detail.next_cursor is not None
        next_detail = await conversations.get(owner, "a", detail.next_cursor, 1)
        assert next_detail is not None and not next_detail.next_cursor
        assert {
            detail.turns[0].request.client_turn_id,
            next_detail.turns[0].request.client_turn_id,
        } == {
            "one",
            "two",
        }
        assert await conversations.get(owner, "b", detail.next_cursor, 1) is None

    asyncio.run(exercise())


def test_guide_progress_requires_current_scope_provenance_and_version(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        verified = context(owner)
        assert await SQLiteSessionStore(engine, clock=lambda: NOW).issue(owner)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        assert (await conversations.claim(verified, request(verified))).status == ClaimStatus.NEW
        guide = SQLiteGuideProgressStore(engine, verified.scope, clock=lambda: NOW)
        evidence = GuideEvidence(
            evidence_id="fixture-event",
            step_id="fixture-step",
            kind=GuideEvidenceKind.DEMO_EVENT,
            scope=verified.scope,
            observed_at=NOW,
            source_ids=("fixture-document",),
        )
        saved = GuideProgress(
            actor_id=owner.actor_id,
            course_id="fixture-course",
            version="v1",
            provenance=Provenance.DEMO,
            revision=1,
            completed=(evidence,),
        )
        assert not await guide.save(
            owner, saved.model_copy(update={"provenance": Provenance.VERIFIED}), 0
        )
        assert await guide.save(owner, saved, 0)
        assert not await guide.save(owner, saved, 0)
        assert await guide.get(owner, "fixture-course", "v1") == saved
        assert await guide.get(owner, "fixture-course", "v2") is None
        assert await guide.get(actor("foreign", "other"), "fixture-course", "v1") is None
        switched = await conversations.switch_scope(owner, verified.scope, project_id="B")
        assert switched is not None
        new_store = SQLiteGuideProgressStore(engine, switched, clock=lambda: NOW)
        assert await new_store.get(owner, "fixture-course", "v1") is None
        assert not await new_store.save(owner, saved, 0)
        assert await guide.get(owner, "fixture-course", "v1") is None

    asyncio.run(exercise())


def test_usage_trace_and_retention_are_scoped_and_minimal(engine: Engine) -> None:
    async def exercise() -> None:
        current = NOW
        owner = actor()
        other = actor("other-pm", "other-session")
        verified = context(owner)
        supplied = request(verified)
        sessions = SQLiteSessionStore(engine, clock=lambda: current)
        conversations = SQLiteConversationStore(engine, clock=lambda: current)
        usage_store = SQLiteUsageStore(engine, clock=lambda: current)
        assert await sessions.issue(owner, ttl=timedelta(days=10))
        assert await sessions.issue(other, ttl=timedelta(days=10))
        claim = await conversations.claim(verified, supplied)
        assert claim.turn_id is not None
        safe_output = response(verified, claim.turn_id)
        assert await conversations.finalize(verified, supplied, safe_output)
        usage = safe_output.usage
        await usage_store.record(other, verified.scope, claim.turn_id, Usage(model_attempts=3))
        assert await usage_store.read(owner, verified.scope, claim.turn_id) is None
        await usage_store.record(owner, verified.scope, claim.turn_id, usage)
        await usage_store.record(owner, verified.scope, claim.turn_id, Usage(model_attempts=2))
        assert await usage_store.read(owner, verified.scope, claim.turn_id) == usage
        assert await usage_store.read(other, verified.scope, claim.turn_id) is None
        event = TraceEvent(
            trace_id=safe_output.trace_id,
            kind=TraceEventKind.MODEL,
            timestamp=NOW,
            duration_ms=3,
            status="partial",
            metadata=TraceMetadata(
                reason_code="synthetic-token-marker",
                capability_id="synthetic-identifier-marker",
                attempt=1,
            ),
        )
        await usage_store.record_trace(owner, verified.scope, event)
        report = await usage_store.read_trace(owner, event.trace_id)
        assert report is not None and len(report.events) == 1
        assert report.events[0].metadata.attempt == 1
        assert await usage_store.read_trace(other, event.trace_id) is None
        assert "synthetic-token-marker" not in dump(engine)
        assert "synthetic-identifier-marker" not in report.model_dump_json()

        current += timedelta(days=8)
        await prune_storage(engine, clock=lambda: current, history_retention=timedelta(days=7))
        assert await usage_store.read_trace(owner, event.trace_id) is None
        assert await usage_store.read(owner, verified.scope, claim.turn_id) is None
        assert safe_output.message not in dump(engine)
        assert (await conversations.claim(verified, supplied)).status == ClaimStatus.CONFLICT

    asyncio.run(exercise())


def test_developer_usage_aggregates_beyond_single_turn_limit(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        other = actor("other-pm", "other-session")
        sessions = SQLiteSessionStore(engine, clock=lambda: NOW)
        conversations = SQLiteConversationStore(engine, clock=lambda: NOW)
        usage_store = SQLiteUsageStore(engine, clock=lambda: NOW)
        for member, size in ((owner, 4), (other, 1)):
            assert await sessions.issue(member)
            verified = context(member, member.session_id)
            for sequence in range(size):
                supplied = request(verified, f"turn-{sequence}")
                claim = await conversations.claim(verified, supplied)
                assert claim.turn_id
                assert await conversations.finalize(verified, supplied, response(verified, claim.turn_id))
                await usage_store.record(member, verified.scope, claim.turn_id, Usage(
                    model_attempts=1,
                    input_tokens=4 if sequence else None,
                    estimated_vnd="1.25",
                ))
        report = await usage_store.aggregate(owner)
        assert report is not None
        assert report.usage.model_attempts == 4
        assert report.usage.input_tokens is None and report.usage.reported_vnd is None
        assert str(report.usage.estimated_vnd) == "5.00"
        await sessions.revoke(owner.session_id)
        assert await usage_store.aggregate(owner) is None

    asyncio.run(exercise())


def test_migration_up_and_down(engine: Engine) -> None:
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
    assert {
        "core_conversations",
        "core_early_cancellations",
        "core_guide_progress",
        "core_guide_receipts",
        "core_sessions",
        "core_operations",
        "core_trace_events",
        "core_turns",
        "core_usage",
    } == set(inspect(engine).get_table_names())
    migrate(engine, "downgrade")
    assert not inspect(engine).get_table_names()
    migrate(engine, "upgrade")
    assert "core_turns" in inspect(engine).get_table_names()


def test_storage_errors_hide_bound_values(engine: Engine) -> None:
    with engine.begin() as connection, pytest.raises(IntegrityError) as error:
        connection.exec_driver_sql(
            "INSERT INTO core_sessions (session_id, actor_json) VALUES (?, ?)",
            ("fixture-invalid-session", REQUEST_MARKER),
        )
    assert REQUEST_MARKER not in str(error.value)


def test_persisted_cancel_fences_next_tool_in_another_worker(engine: Engine) -> None:
    async def exercise() -> None:
        owner = actor()
        verified = context(owner)
        supplied = request(verified)
        assert await SQLiteSessionStore(engine).issue(owner)
        first = SQLiteConversationStore(engine)
        second = SQLiteConversationStore(engine)
        claimed = await first.claim(verified, supplied)
        assert claimed.turn_id is not None
        assert await first.reserve_operation(verified, claimed.turn_id, "tool", "read-one", 8)
        assert await second.cancel(owner, claimed.turn_id)
        assert not await first.reserve_operation(verified, claimed.turn_id, "tool", "read-two", 8)
        assert not await first.reserve_operation(verified, claimed.turn_id, "model", "retry", 3)

    asyncio.run(exercise())


def test_post_and_stream_share_sqlite_claim_and_revision(engine: Engine) -> None:
    class FixtureContext:
        async def verify(self, supplied, owner):
            if await sessions.resolve(token) != owner:
                raise PermissionError
            return VerifiedContext(actor=owner, scope=self.scope, verified_at=datetime.now(UTC))

        def get(self, capability_id, owner):
            return Capability(
                capability_id=capability_id,
                configured=True,
                verified=False,
                available=True,
                provenance=Provenance.DEMO,
                reason="fixture",
            )

        def validate(self, action, verified):
            return ActionDecision(allowed=True, action=action, reason="fixture")

        def plan(self, verified, message, mode):
            raise AssertionError("exact navigation must not need a plan")

        async def retrieve(self, query):
            raise AssertionError("exact navigation must not retrieve data")

        async def execute(self, call, verified, budget):
            raise AssertionError("exact navigation must not execute tools")

    async def exercise():
        nonlocal token
        owner = actor()
        token = await sessions.issue(owner)
        conversations = SQLiteConversationStore(engine)
        usage = SQLiteUsageStore(engine)
        services = FixtureContext()
        services.scope = Scope(conversation_id="sql-conversation", project_id="A", revision=0)
        core = CoreOrchestrator(
            context=services,
            intelligence=services,
            retrieval=services,
            model=ProviderAdapter(),
            tools=services,
            navigation=services,
            capabilities=services,
            conversations=conversations,
            usage=usage,
        )
        original = TurnRequest(
            conversation_id=services.scope.conversation_id,
            client_turn_id="sql-client",
            mode=Mode.ASSISTANT,
            message="mở tổng quan",
            context=ContextInput(project_id="A", revision=0),
        )
        first = await core.run(original, owner)
        events = [event async for event in core.stream(original, owner)]
        assert [event.event for event in events] == ["start", "final", "done"]
        assert events[1].response == first and first.usage.model_attempts == 0
        assert first.sources[0].source_id in first.actions[0].evidence_ids
        assert (await usage.read_trace(owner, first.trace_id)) is not None
        services.scope = await conversations.switch_scope(owner, services.scope, project_id="B")
        assert services.scope is not None
        denied = await core.run(original, owner)
        assert denied.error.code == ErrorCode.STALE_CONTEXT and not denied.actions
        detail = await conversations.get(owner, original.conversation_id, None, 10)
        assert detail is not None and not detail.turns

    sessions = SQLiteSessionStore(engine)
    token = None
    asyncio.run(exercise())
