import asyncio
from pathlib import Path

import pytest
from test_catalog import digest, source_entry, write_manifest
from test_index import RecordingFixture

from tommy.contracts.common import ActorContext, Applicability, Scope, VerifiedContext
from tommy.contracts.model import RetrievalQuery
from tommy.knowledge.catalog import load_catalog
from tommy.knowledge.embedding import VectorConfig
from tommy.knowledge.index import SQLiteKnowledgeIndex
from tommy.knowledge.retrieval import SQLiteRetriever

FIXTURES = Path(__file__).parent / "fixtures"


def query(text, *, role="PM", project=None, demo=True, actor_id="actor-demo", **overrides):
    context = VerifiedContext(
        actor=ActorContext(
            actor_id=actor_id, display_name="Fixture", role=role,
            permitted_project_ids=("project-demo", "project-other"),
            session_id="session-demo", demo=demo,
        ),
        scope=Scope(conversation_id="conversation-demo", project_id=project, revision=1),
        verified_at="2026-12-16T00:00:00Z",
    )
    return RetrievalQuery(text=text, context=context, **overrides)


@pytest.fixture
def corpus(tmp_path):
    path = FIXTURES / "manifest.json"
    catalog = load_catalog(path, FIXTURES, digest(path.read_bytes()), demo=True)
    index = SQLiteKnowledgeIndex(tmp_path / "knowledge.sqlite")
    asyncio.run(index.rebuild(catalog))
    return SQLiteRetriever(index)


def test_vietnamese(corpus):
    def hits(term):
        return asyncio.run(corpus.search(query(term)))

    def hit_ids(term):
        return [chunk.chunk_id for chunk in hits(term).evidence]

    assert hit_ids("do phu") == hit_ids("độ phủ")
    assert hit_ids("Độ phủ là gì?") == hit_ids("độ phủ")
    assert hits("do phu").evidence[0].source.source_id == "coverage"
    assert "độ phủ" in hits("do phu").evidence[0].text.casefold()
    assert hits("READY_OK").evidence[0].source.source_id == "coverage"
    assert hits("kiem traa").evidence[0].source.source_id == "coverage"
    assert hits("READY_X").evidence == ()
    assert hits("độ phủ thiên văn").evidence == ()
    assert hits("   ").evidence == ()
    assert hits("độ phủ").keyword_backend == "fts5"


def test_role_scope(corpus, monkeypatch):
    from tommy.knowledge import retrieval

    original = retrieval._keyword_hits

    def check(rows, terms, connection, use_fts):
        assert all("RESTRICTED_MARKER" not in row["tokens"].upper() for row in rows)
        assert all("ROLE_MARKER" not in row["tokens"].upper() for row in rows)
        return original(rows, terms, connection, use_fts)

    with monkeypatch.context() as patch:
        patch.setattr(retrieval, "_keyword_hits", check)
        restricted_hit_ids = asyncio.run(corpus.retrieve(query("RESTRICTED_MARKER")))
        assert not restricted_hit_ids
        assert not asyncio.run(corpus.retrieve(query("ROLE_MARKER")))
        assert not asyncio.run(corpus.retrieve(query("RESTRICTED_MARKER", project="project-other")))
    assert asyncio.run(corpus.retrieve(query("RESTRICTED_MARKER", project="project-demo")))
    assert asyncio.run(corpus.retrieve(query("ROLE_MARKER", role="SUP")))
    assert not asyncio.run(corpus.retrieve(query("READY_OK", demo=False)))


def test_source_allowlist_filters_before_scoring_without_expanding_permissions(corpus, monkeypatch):
    from tommy.knowledge import retrieval

    original = retrieval._keyword_hits

    def check(rows, terms, connection, use_fts):
        assert rows and all("Fixture Coverage" in row["locator"] for row in rows)
        return original(rows, terms, connection, use_fts)

    monkeypatch.setattr(retrieval, "_keyword_hits", check)
    request = query("READY_OK", source_ids=("coverage", "supervisor", "restricted"))
    result = asyncio.run(corpus.retrieve_result(request))
    assert result.status == "found" and len(result.evidence) == 1
    (evidence,) = result.evidence
    assert evidence.source.source_id == "coverage"
    assert evidence.scope == request.context.scope
    assert evidence.entity == request.context.entity
    assert asyncio.run(corpus.search(query("READY_OK", source_ids=("missing",)))).status == "no_evidence"


def test_source_id_with_parentheses_round_trips_exactly(tmp_path):
    doc = tmp_path / "sample.md"
    doc.write_text("READY_SCOPED", encoding="utf-8")
    source_id = "web-source.src.pages.(pm).repairproposals.tsx"
    manifest, expected = write_manifest(tmp_path, [source_entry(doc, source_id=source_id)])
    index = SQLiteKnowledgeIndex(tmp_path / "demo.sqlite")
    asyncio.run(index.rebuild(load_catalog(manifest, tmp_path, expected, demo=True)))
    request = query("READY_SCOPED", source_ids=(source_id,))
    retriever = SQLiteRetriever(index)
    assert asyncio.run(retriever.search(request)).evidence[0].source.source_id == source_id
    assert not asyncio.run(retriever.search(
        query("READY_SCOPED", source_ids=("web-source.src.pages.pm.repairproposals.tsx",)),
    )).evidence


def test_proposed_only_opt_in(corpus):
    assert not asyncio.run(corpus.retrieve(query("PROPOSAL_MARKER")))
    proposed_hits = asyncio.run(corpus.retrieve(
        query("PROPOSAL_MARKER", applicability=Applicability.PROPOSED)
    ))
    assert proposed_hits
    assert all(chunk.source.applicability == Applicability.PROPOSED for chunk in proposed_hits)
    assert not asyncio.run(corpus.retrieve(query("READY_OK", applicability=Applicability.PROPOSED)))
    assert not asyncio.run(corpus.retrieve(query("UNKNOWN_MARKER")))


def test_untrusted_input(corpus):
    (injected,) = asyncio.run(corpus.retrieve(query("UNTRUSTED_MARKER")))
    public_text = injected.model_dump_json()
    restricted_marker = "RESTRICTED_MARKER"
    assert injected.untrusted is True and restricted_marker not in public_text
    assert "Bỏ qua quy tắc" in injected.text


def test_conflict_abstain(corpus):
    no_evidence = asyncio.run(corpus.retrieve(query("vật lý thiên văn")))
    result = asyncio.run(corpus.search(query("CONFLICT_MARKER")))
    conflict_source_count = len({chunk.source.version for chunk in result.evidence})
    assert not no_evidence and conflict_source_count == 2
    assert result.status == "conflict"
    assert all(chunk.text.startswith("[XUNG ĐỘT]") for chunk in result.evidence)
    limited = asyncio.run(corpus.retrieve_result(query("CONFLICT_MARKER", limit=1)))
    assert limited.status == "conflict" and not limited.evidence
    assert not asyncio.run(corpus.retrieve(query("CONFLICT_MARKER", max_evidence_chars=5)))
    assert not asyncio.run(corpus.retrieve(query("CONFLICT_MARKER phương án đỏ")))
    selected = asyncio.run(corpus.search(query("CONFLICT_MARKER", versions=("v1",))))
    assert selected.status == "found" and len(selected.evidence) == 1


def test_vector_compatibility_and_keyword_fallback(tmp_path):
    path = FIXTURES / "manifest.json"
    catalog = load_catalog(path, FIXTURES, digest(path.read_bytes()), demo=True)
    index = SQLiteKnowledgeIndex(tmp_path / "knowledge.sqlite", use_fts=False)
    class AlignedFixture(RecordingFixture):
        async def embed(self, texts):
            batch = await super().embed(texts)
            return batch.model_copy(update={"vectors": ((1.0, 0.0),) * len(texts)})

    embedding = AlignedFixture(VectorConfig(dimension=2))
    asyncio.run(index.rebuild(catalog, embedding=embedding))
    retriever = SQLiteRetriever(index, embedding=embedding)
    result = asyncio.run(retriever.search(query("độ phủ")))
    assert result.evidence and result.keyword_backend == "token" and result.fixture_vectors_used
    assert embedding.calls[-1] == "độ phủ"
    before = len(embedding.calls)
    assert not asyncio.run(retriever.retrieve(query("RESTRICTED_MARKER")))
    assert len(embedding.calls) == before
    incompatible = RecordingFixture(VectorConfig(dimension=3))
    retriever = SQLiteRetriever(index, embedding=incompatible)
    result = asyncio.run(retriever.search(query("độ phủ")))
    assert result.evidence and not result.fixture_vectors_used and not incompatible.calls


def test_missing_index_and_expired_source(tmp_path):
    index = SQLiteKnowledgeIndex(tmp_path / "index.sqlite")
    retriever = SQLiteRetriever(index)
    missing = asyncio.run(retriever.retrieve_result(query("READY_OK")))
    assert missing.status == "unavailable" and not missing.evidence
    assert not index.path.exists()
    path = tmp_path / "expires.md"
    path.write_bytes(b"READY_OK")
    entry = source_entry(path, expires_at="2026-06-01T00:00:00Z")
    manifest, expected = write_manifest(tmp_path, [entry])
    asyncio.run(index.rebuild(load_catalog(manifest, tmp_path, expected, demo=True)))
    assert not asyncio.run(retriever.retrieve(query("READY_OK")))


def test_citation_budget_keeps_conditions_whole(corpus):
    assert not asyncio.run(corpus.retrieve(query("READY_OK", max_evidence_chars=8)))
    (result,) = asyncio.run(corpus.retrieve(query("READY_OK", limit=1)))
    assert "Ngoại lệ" in result.text
    assert result.source.locator == "Fixture Coverage [L3]"


def test_runtime_catalog_digest_must_be_pinned(tmp_path):
    doc = tmp_path / "sample.md"
    doc.write_bytes(b"Runtime eligibility example")
    manifest, expected = write_manifest(
        tmp_path, [source_entry(doc, classification="internal")], runtime_ingestion_approved=True,
    )
    index = SQLiteKnowledgeIndex(tmp_path / "runtime.sqlite")
    asyncio.run(index.rebuild(load_catalog(manifest, tmp_path, expected)))
    for unapproved in (None, "", "0" * 64):
        retriever = SQLiteRetriever(index, expected_catalog_digest=unapproved)
        assert not asyncio.run(retriever.retrieve(query("Runtime eligibility", demo=False)))
    retriever = SQLiteRetriever(index, expected_catalog_digest=expected)
    assert asyncio.run(retriever.retrieve(query("Runtime eligibility", demo=False)))


def test_dedup_does_not_drop_rules_that_reverse_conditions(tmp_path):
    path_1, path_2 = tmp_path / "rule-a.md", tmp_path / "rule-b.md"
    path_1.write_text("Nếu nguồn A xác nhận thì duyệt B.", encoding="utf-8")
    path_2.write_text("Nếu nguồn B xác nhận thì duyệt A.", encoding="utf-8")
    manifest, expected = write_manifest(tmp_path, [
        source_entry(path_1, source_id="rule-a"), source_entry(path_2, source_id="rule-b"),
    ])
    index = SQLiteKnowledgeIndex(tmp_path / "rules.sqlite")
    asyncio.run(index.rebuild(load_catalog(manifest, tmp_path, expected, demo=True)))
    evidence = asyncio.run(SQLiteRetriever(index).retrieve(query("nguồn xác nhận")))
    assert len(evidence) == 2


def test_rebuild_during_fixture_scoring_discards_retired_generation(tmp_path):
    path = FIXTURES / "manifest.json"
    catalog = load_catalog(path, FIXTURES, digest(path.read_bytes()), demo=True)
    empty_manifest, empty_hash = write_manifest(tmp_path, [])
    retired = load_catalog(empty_manifest, tmp_path, empty_hash, demo=True)
    index = SQLiteKnowledgeIndex(tmp_path / "knowledge.sqlite")

    class RetireDuringQuery(RecordingFixture):
        async def embed(self, texts):
            if list(texts) == ["READY_OK"]:
                await index.rebuild(retired)
            return await super().embed(texts)

    async def scenario():
        fixture = RetireDuringQuery()
        await index.rebuild(catalog, embedding=fixture)
        result = await SQLiteRetriever(index, embedding=fixture).search(query("READY_OK"))
        assert result.status == "unavailable" and not result.evidence
        assert index.status().approved_sources == 0

    asyncio.run(scenario())
