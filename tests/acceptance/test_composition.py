import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from tommy.app import create_app
from tommy.config import Settings
from tommy.knowledge.retrieval import SQLiteRetriever
from tommy.tools.authorization import parse_tool_call

BASE_URL = "http://127.0.0.1:8010"


def session(api, role="pm"):
    response = api.post("/v1/demo/session", json={"preset": role}, headers={"Origin": BASE_URL})
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["session_token"]}


def test_assembled_http_has_history_replay_and_typed_errors(tmp_path):
    with TestClient(create_app(Settings(demo_enabled=True, storage_dir=tmp_path)),
                    base_url="http://127.0.0.1:8010", client=("127.0.0.1", 41000)) as api:
        assert api.get("/healthz").json()["stage"] == "integration"
        origin = {"Origin": "http://127.0.0.1:8010"}
        demo = api.post("/v1/demo/session", json={"preset": "pm"}, headers=origin)
        assert demo.status_code == 201
        auth = {"Authorization": "Bearer " + demo.json()["session_token"]}
        payload = {"conversation_id": "flow", "client_turn_id": "one", "mode": "assistant",
                   "message": "mở tiến độ", "context": {"project_id": "demo-project", "revision": 0}}
        first = api.post("/v1/turns", json=payload, headers=auth)
        assert first.status_code == 200
        assert first.json()["provenance"] == "DEMO"
        assert first.json()["usage"]["model_attempts"] == 0
        assert first.json()["actions"][0]["data"]["screen_id"] == "timeline"
        replay = api.post("/v1/turns/stream", json=payload, headers=auth)
        assert replay.status_code == 200
        assert first.json()["turn_id"] in replay.text
        assert api.get("/v1/conversations/flow", headers=auth).json()["turns"][0]["response"] == first.json()
        malformed = api.post("/v1/turns", content="{", headers={**auth, "Content-Type": "application/json"})
        assert malformed.status_code == 400
        assert api.post("/v1/turns", json={}, headers=auth).status_code == 422
        assert api.post("/v1/session/revoke", headers=auth).status_code == 204
        assert api.post("/v1/turns", json=payload, headers=auth).status_code == 401
        assert api.get("/v1/conversations/flow", headers=auth).status_code == 401


@pytest.mark.parametrize("status, wording", [
    ("conflict", "mâu thuẫn"),
    ("unavailable", "không khả dụng"),
])
def test_assembled_retrieval_abstains_on_typed_failure(tmp_path, monkeypatch, status, wording):
    from tommy.knowledge.retrieval import SearchResult

    async def search(self, query):
        assert query.source_ids == ("demo.policy.coverage",)
        assert query.context.scope.project_id == "demo-project"
        return SearchResult(status=status)

    monkeypatch.setattr(SQLiteRetriever, "search", search)
    settings = Settings(demo_enabled=True, storage_dir=tmp_path)
    with TestClient(create_app(settings), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        result = api.post("/v1/turns", json={
            "conversation_id": "rag", "client_turn_id": "read", "mode": "assistant",
            "message": "Độ phủ là gì?", "context": {"project_id": "demo-project", "revision": 0},
        }, headers=session(api, "sup"))
    assert result.status_code == 200
    answer = result.json()
    assert answer["status"] == "partial" and wording in answer["message"]
    assert not answer["sources"] and not answer["actions"]
    assert answer["usage"]["model_attempts"] == 0 and answer["usage"]["tool_calls"] == 0


def test_disabling_developer_mode_blocks_persisted_lab_grants(tmp_path):
    enabled = Settings(demo_enabled=True, developer_enabled=True, storage_dir=tmp_path)
    with TestClient(create_app(enabled), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        auth = session(api)
        assert api.get("/v1/lab/usage", headers=auth).status_code == 200
    disabled = Settings(demo_enabled=True, storage_dir=tmp_path)
    with TestClient(create_app(disabled), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        lab_status = api.get("/v1/lab/usage", headers=auth).status_code
        assert lab_status == 403
        capabilities = api.get("/v1/capabilities", headers=auth).json()["items"]
        assert not next(item for item in capabilities if item["capability_id"] == "lab")["available"]


def test_guide_check_requires_server_readback_and_resumes_within_scope(tmp_path):
    settings = Settings(demo_enabled=True, storage_dir=tmp_path)
    payload = {
        "conversation_id": "guide-flow", "client_turn_id": "one", "mode": "guide",
        "message": "Hướng dẫn vận hành dự án", "context": {"project_id": "demo-project", "revision": 0},
    }
    with TestClient(create_app(settings), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        auth = session(api)
        first = api.post("/v1/turns", json=payload, headers=auth).json()
        guide = first["guide"]
        step = guide["step"]
        assert guide["completed_step_ids"] == []
        claim = {
            "scope": first["scope"], "course_id": guide["course_id"],
            "version": guide["version"], "step_id": step["step_id"],
        }
        click = {"scope": first["scope"], "turn_id": first["turn_id"],
                 "action_id": step["target_action"]["action_id"], "confirmed": True}
        assert api.post("/v1/actions/resolve", json=click, headers=auth).status_code == 200
        after_click = api.post("/v1/turns", json={**payload, "client_turn_id": "two"}, headers=auth)
        assert after_click.json()["guide"]["completed_step_ids"] == []
        forged = api.post("/v1/guide/check", json={**claim, "evidence": {"source_ids": []}}, headers=auth)
        assert forged.status_code == 422
        assert api.post("/v1/guide/check", json=claim, headers=session(api, "sup")).status_code == 404
        checked = api.post("/v1/guide/check", json=claim, headers=auth)
        assert checked.status_code == 200
        assert checked.json()["completed"][0]["readback"]["locator"] == "fixture:list_projects"
        assert api.post("/v1/guide/check", json=claim, headers=auth).json()["revision"] == 1
    with TestClient(create_app(settings), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        resumed = api.post("/v1/turns", json={**payload, "client_turn_id": "three"}, headers=auth)
        assert resumed.json()["guide"]["completed_step_ids"] == [step["step_id"]]
        switched = api.post("/v1/conversations/guide-flow/scope", json={
            "revision": 0, "entity": {"entity_type": "field_task", "entity_id": "demo-task"},
        }, headers=auth)
        assert switched.json()["revision"] == 1
        assert api.post("/v1/guide/check", json=claim, headers=auth).status_code == 409


def test_cancellation_between_workers_fences_dispatch_and_sse(tmp_path, monkeypatch):
    async def exercise():
        config = Settings(demo_enabled=True, storage_dir=tmp_path)
        first, second = create_app(config), create_app(config)
        async with (
            first.router.lifespan_context(first), second.router.lifespan_context(second),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=first), base_url=BASE_URL) as reader,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=second), base_url=BASE_URL) as canceller,
        ):
            demo = await reader.post("/v1/demo/session", json={"preset": "pm"}, headers={"Origin": BASE_URL})
            auth = {"Authorization": "Bearer " + demo.json()["session_token"]}
            runtime = first.state.runtime
            held, release = asyncio.Event(), asyncio.Event()
            dispatches = []
            reserve = runtime.conversations.reserve_operation
            execute = runtime.tools.execute

            async def pause_reserve(context, turn_id, kind, key, limit):
                if kind == "tool" and key == "next":
                    held.set()
                    await release.wait()
                return await reserve(context, turn_id, kind, key, limit)

            async def count_dispatch(call, context, budget):
                dispatches.append(call.call_id)
                return await execute(call, context, budget)

            def calls(context, plan, message):
                return tuple(parse_tool_call({
                    "name": name, "call_id": key, "context_revision": 0, "arguments": {},
                }) for key, name in (("first", "get_project_timeline"), ("next", "get_pending_tasks")))

            monkeypatch.setattr(runtime.conversations, "reserve_operation", pause_reserve)
            monkeypatch.setattr(runtime.tools, "execute", count_dispatch)
            monkeypatch.setattr(runtime.core, "_deterministic_calls", calls)
            payload = {
                "conversation_id": "cancel-flow", "client_turn_id": "one", "mode": "assistant",
                "message": "Báo cáo tiến độ dự án", "context": {"project_id": "demo-project", "revision": 0},
            }
            task = asyncio.create_task(reader.post("/v1/turns/stream", json=payload, headers=auth))
            try:
                await asyncio.wait_for(held.wait(), 3)
                cancel = {
                    "scope": {"conversation_id": "cancel-flow", "project_id": "demo-project", "revision": 0},
                    "client_turn_id": "one",
                }
                ack = await canceller.post("/v1/turns/cancel-by-client", json=cancel, headers=auth)
                assert ack.status_code == 200 and ack.json()["status"] == "cancelled"
            finally:
                release.set()
                streamed = await task
            assert "next" not in dispatches
            assert streamed.status_code == 200
            assert "event: final" in streamed.text and '"status":"cancelled"' in streamed.text
            assert "event: done" in streamed.text
            replay = await canceller.post("/v1/turns", json=payload, headers=auth)
            assert replay.json()["status"] == "cancelled"
            assert replay.json()["usage"]["tool_calls"] == dispatches.count("first")
            early = await canceller.post("/v1/turns/cancel-by-client", json={
                **cancel, "client_turn_id": "early",
            }, headers=auth)
            assert early.json()["status"] == "cancelled"
            result = await reader.post("/v1/turns", json={**payload, "client_turn_id": "early"}, headers=auth)
            assert result.json()["status"] == "cancelled"
            assert result.json()["usage"]["tool_calls"] == 0

    asyncio.run(exercise())


def test_sup_guide_check_is_bound_to_assigned_repair_package(tmp_path):
    settings = Settings(demo_enabled=True, storage_dir=tmp_path)
    with TestClient(create_app(settings), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        auth = session(api, "sup")
        first = api.post("/v1/turns", json={
            "conversation_id": "sup-guide", "client_turn_id": "one", "mode": "guide",
            "message": "Hướng dẫn vận hành dự án",
            "context": {"project_id": "demo-project", "revision": 0,
                        "entity_type": "repair_package", "entity_id": "demo-package"},
        }, headers=auth).json()
        guide = first["guide"]
        claim = {
            "scope": first["scope"], "course_id": guide["course_id"],
            "version": guide["version"], "step_id": guide["step"]["step_id"],
        }
        assert api.post("/v1/guide/check", json=claim, headers=auth).status_code == 409
        switched = api.post("/v1/conversations/sup-guide/scope", json={
            "revision": 0, "entity": {"entity_type": "repair_package", "entity_id": "demo-package-review"},
        }, headers=auth)
        assert switched.status_code == 200
        checked = api.post("/v1/guide/check", json={**claim, "scope": switched.json()}, headers=auth)
        assert checked.status_code == 200
        completed, = checked.json()["completed"]
        assert completed["entity"]["entity_id"] == "demo-package-review"
        assert completed["readback"]["locator"] == "fixture:get_repair_status"


def test_assistant_emits_only_confirmable_local_draft(tmp_path):
    settings = Settings(demo_enabled=True, storage_dir=tmp_path)
    with TestClient(create_app(settings), base_url=BASE_URL, client=("127.0.0.1", 41000)) as api:
        auth = session(api)
        result = api.post("/v1/turns", json={
            "conversation_id": "draft-flow", "client_turn_id": "one", "mode": "assistant",
            "message": "Soạn nháp công việc hiện trường",
            "context": {"project_id": "demo-project", "revision": 0},
        }, headers=auth).json()
        draft, = result["actions"]
        assert draft["type"] == "PREFILL_FORM" and draft["data"]["draft_only"] is True
        confirmed = api.post("/v1/actions/resolve", json={
            "turn_id": result["turn_id"], "scope": result["scope"], "action_id": draft["action_id"],
            "confirmed": True,
        }, headers=auth)
        assert confirmed.status_code == 200
