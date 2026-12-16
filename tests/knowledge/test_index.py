import asyncio
import socket
import sqlite3

import pytest
from test_catalog import source_entry, write_manifest

from tommy.contracts.model import EmbeddingBatch
from tommy.knowledge.catalog import load_catalog
from tommy.knowledge.embedding import (
    DisabledEmbedding,
    EmbeddingError,
    FixtureEmbedding,
    VectorConfig,
    checked_vectors,
)
from tommy.knowledge.index import IndexError, SQLiteKnowledgeIndex, make_fts


def demo_catalog(root, **sources):
    entries = []
    for source_id, text in sources.items():
        path = root / f"{source_id}.md"
        path.write_text(text, encoding="utf-8")
        entries.append(source_entry(path, source_id=source_id))
    manifest, expected = write_manifest(root, entries)
    return load_catalog(manifest, root, expected, demo=True)


class RecordingFixture(FixtureEmbedding):
    def __init__(self, config=VectorConfig()):
        super().__init__(config)
        self.calls = []

    async def embed(self, texts):
        self.calls.extend(texts)
        return await super().embed(texts)


def test_incremental(tmp_path):
    index = SQLiteKnowledgeIndex(tmp_path / "index.sqlite")
    embedding = RecordingFixture()
    catalog = demo_catalog(tmp_path, kept="# Kept\nBaseline", retired="# Retired\nObsolete")
    first = asyncio.run(index.rebuild(catalog, embedding=embedding))
    unchanged = asyncio.run(index.rebuild(catalog, embedding=embedding))
    replacement = demo_catalog(tmp_path, kept="# Kept\nBaseline", new="# New\nChanged content")
    changed = asyncio.run(index.rebuild(replacement, embedding=embedding))
    assert first.generation == unchanged.generation and first.generation != changed.generation
    assert first.updated_sources == 2 and unchanged.updated_sources == 0
    assert changed.updated_sources == 1 and changed.retired_sources == 1
    assert len(embedding.calls) == 3
    with sqlite3.connect(index.path) as conn:
        assert conn.execute("SELECT count(*) FROM vector_cache").fetchone()[0] == 2
    bumped = RecordingFixture(VectorConfig(version="fixture-v2"))
    rebuilt = asyncio.run(index.rebuild(replacement, embedding=bumped))
    assert rebuilt.generation != changed.generation and len(bumped.calls) == 2


def test_keyword_fallback(tmp_path):
    disabled_vectors = asyncio.run(DisabledEmbedding().embed(["độ phủ"])).vectors
    index = SQLiteKnowledgeIndex(tmp_path / "index.sqlite", use_fts=False)
    result = asyncio.run(index.rebuild(demo_catalog(tmp_path, keyword="Độ phủ")))
    assert result and disabled_vectors == ()
    assert index.status().vector_model is None
    assert index.status().indexed_chunks == 1


def test_missing_fts_has_logged_fallback(caplog):
    class SQLiteWithoutFTS:
        def execute(self, sql):
            assert sql.startswith("CREATE VIRTUAL TABLE")
            raise sqlite3.OperationalError("no such module: fts5")

    assert not make_fts(SQLiteWithoutFTS(), True)
    assert "FTS5 unavailable" in caplog.text


@pytest.mark.parametrize("changes", [
    {"dimension": 3},
    {"vectors": ((1.0, 2.0, 3.0),)},
    {"vectors": ((0.0, 0.0),)},
    {"model_id": "other"},
    {"version": "other"},
    {"provenance": "VERIFIED"},
    {"vectors": ((1e300, 1.0),)},
    {"vectors": ()},
])
def test_vector_batch_validation(changes):
    config = VectorConfig(dimension=2)
    fields = {
        "status": "ok", "dimension": 2, "model_id": config.model_id,
        "version": config.version, "provenance": "DEMO", "vectors": ((1.0, 1.0),),
    }
    batch = EmbeddingBatch(**(fields | changes))
    with pytest.raises(EmbeddingError):
        checked_vectors(batch, config, 1)


def test_rollback(tmp_path):
    index = SQLiteKnowledgeIndex(tmp_path / "index.sqlite")
    last_good_generation = asyncio.run(index.rebuild(demo_catalog(tmp_path, old="Old data"))).generation
    with sqlite3.connect(index.path) as conn:
        conn.executescript("""
            CREATE TRIGGER fail_chunk BEFORE INSERT ON chunks
            WHEN NEW.text = 'fail marker'
            BEGIN SELECT RAISE(ABORT, 'test failure'); END;
        """)
    with pytest.raises(IndexError, match="index write failed"):
        asyncio.run(index.rebuild(demo_catalog(tmp_path, new="fail marker")))
    current_generation = index.status().generation
    assert current_generation == last_good_generation
    with sqlite3.connect(index.path) as conn:
        assert conn.execute("SELECT text FROM chunks").fetchall() == [("Old data",)]


def test_zero_network(tmp_path, monkeypatch):
    network_attempts = 0

    def reject(*args, **kwargs):
        nonlocal network_attempts
        network_attempts += 1
        raise AssertionError("unexpected network call")

    async def run():
        from test_retrieval import query

        from tommy.knowledge.retrieval import SQLiteRetriever

        # Windows initializes asyncio's loopback socket pair before entering this coroutine.
        monkeypatch.setattr(socket.socket, "connect", reject)
        monkeypatch.setattr(socket.socket, "connect_ex", reject)
        monkeypatch.setattr(socket, "getaddrinfo", reject)
        index = SQLiteKnowledgeIndex(tmp_path / "index.sqlite")
        catalog = demo_catalog(tmp_path, source="Fixture")
        embedding = FixtureEmbedding()
        await index.rebuild(catalog, embedding=embedding)
        assert await SQLiteRetriever(index, embedding=embedding).retrieve(query("Fixture"))
        await index.rebuild(catalog)

    asyncio.run(run())
    assert network_attempts == 0
