import httpx
import pytest
from fastapi.testclient import TestClient

from tommy.app import create_app
from tommy.config import Settings
from tommy.knowledge.retrieval import SQLiteRetriever

BASE_URL = "http://127.0.0.1:8010"


@pytest.mark.parametrize("foreign_metadata", [
    {"project_id": "synthetic-outside-project"},
    {"entity": {"entity_type": "defect", "entity_id": "synthetic-outside-defect"}},
])
def test_foreign_citation_does_not_contribute_even_with_current_chunk_scope(
    tmp_path, monkeypatch, foreign_metadata,
):
    original = SQLiteRetriever.search

    async def conflicting_metadata(self, query):
        result = await original(self, query)
        assert result.status == "found" and len(result.evidence) == 1
        chunk = result.evidence[0]
        values = chunk.source.model_dump() | foreign_metadata
        changed = type(chunk.source).model_validate(values)
        chunk = chunk.model_copy(update={"source": changed, "text": "SYNTHETIC_OUTSIDE_TEXT"})
        return type(result)(status="found", evidence=(chunk,))

    monkeypatch.setattr(SQLiteRetriever, "search", conflicting_metadata)
    with TestClient(
        create_app(Settings(demo_enabled=True, storage_dir=tmp_path)),
        base_url=BASE_URL, client=("127.0.0.1", 41000),
    ) as api:
        session = api.post("/v1/demo/session", json={"preset": "pm"}, headers={"Origin": BASE_URL})
        assert session.status_code == httpx.codes.CREATED
        result = api.post("/v1/turns", json={
            "conversation_id": "rag-provenance", "client_turn_id": "read", "mode": "assistant",
            "message": "Độ phủ là gì?", "context": {"project_id": "demo-project", "revision": 0},
        }, headers={"Authorization": "Bearer " + session.json()["session_token"]})
    assert result.status_code == httpx.codes.OK
    assert result.json()["status"] == "partial"
    assert result.json()["sources"] == []
    assert "SYNTHETIC_OUTSIDE_TEXT" not in result.text
