import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tommy.contracts.common import ActorContext, ErrorCode, Mode, Role, Scope, VerifiedContext
from tommy.contracts.storage import ClaimStatus
from tommy.contracts.turns import TurnRequest
from tommy.core.storage.migration import migrate
from tommy.core.storage.repositories import (
    SQLiteConversationStore,
    SQLiteSessionStore,
    create_sqlite_engine,
    prune_storage,
)


def test_revoke_and_prune_with_reserved_operation(tmp_path: Path) -> None:
    async def exercise() -> None:
        engine = create_sqlite_engine(tmp_path / "retention.db")
        try:
            migrate(engine)
            actor = ActorContext(
                actor_id="demo-pm", display_name="PM DEMO", role=Role.PM,
                permitted_project_ids=("demo-project",), session_id="local-test", demo=True,
            )
            scope = Scope(conversation_id="retention", project_id="demo-project", revision=0)
            ctx = VerifiedContext(actor=actor, scope=scope, verified_at=datetime.now(UTC))
            request = TurnRequest(
                conversation_id=scope.conversation_id, client_turn_id="one",
                mode=Mode.ASSISTANT, message="Đọc hồ sơ mẫu",
            )
            sessions = SQLiteSessionStore(engine)
            turns = SQLiteConversationStore(engine)
            token = await sessions.issue(actor)
            assert token is not None
            claim = await turns.claim(ctx, request)
            assert claim.status == ClaimStatus.NEW and claim.turn_id is not None
            assert await turns.reserve_operation(ctx, claim.turn_id, "retrieval", "lookup", 1)
            await sessions.revoke(actor.session_id)
            await prune_storage(engine)
            assert await sessions.resolve(token) is None
            with engine.connect() as db:
                assert db.exec_driver_sql("SELECT COUNT(*) FROM core_turns").scalar_one() == 0
                assert db.exec_driver_sql("SELECT COUNT(*) FROM core_operations").scalar_one() == 0
                assert db.exec_driver_sql("PRAGMA foreign_key_check").fetchall() == []
        finally:
            engine.dispose()

    asyncio.run(exercise())


def test_retry_after_worker_loss_recovers_timeout_without_dispatch(tmp_path: Path) -> None:
    async def exercise() -> None:
        instant = datetime.now(UTC)
        engine = create_sqlite_engine(tmp_path / "restart.db")
        try:
            migrate(engine)
            actor = ActorContext(
                actor_id="demo-pm", display_name="PM DEMO", role=Role.PM,
                permitted_project_ids=("demo-project",), session_id="local-test", demo=True,
            )
            scope = Scope(conversation_id="restart", project_id="demo-project", revision=0)
            ctx = VerifiedContext(actor=actor, scope=scope, verified_at=instant)
            request = TurnRequest(
                conversation_id=scope.conversation_id, client_turn_id="one",
                mode=Mode.ASSISTANT, message="Đọc hồ sơ mẫu",
            )
            sessions = SQLiteSessionStore(engine, clock=lambda: instant)
            assert await sessions.issue(actor)
            first = SQLiteConversationStore(engine, clock=lambda: instant)
            claim = await first.claim(ctx, request)
            assert claim.status == ClaimStatus.NEW and claim.turn_id is not None
            assert await first.reserve_operation(ctx, claim.turn_id, "model", "one", 3)
            second = SQLiteConversationStore(engine, clock=lambda: instant)
            assert (await second.claim(ctx, request)).status == ClaimStatus.IN_FLIGHT
            instant += timedelta(minutes=2)
            recovered = await second.claim(ctx, request)
            assert recovered.status == ClaimStatus.REPLAY and recovered.turn_id == claim.turn_id
            assert recovered.response is not None and recovered.response.error is not None
            assert recovered.response.error.code == ErrorCode.TIMEOUT
            assert recovered.response.usage.model_attempts == 1
            assert recovered.response.usage.reported_vnd is None
            assert await second.claim(ctx, request) == recovered
            assert not await first.reserve_operation(ctx, claim.turn_id, "model", "two", 3)
        finally:
            engine.dispose()

    asyncio.run(exercise())
