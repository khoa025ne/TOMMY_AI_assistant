"""Scope before search, preserve source qualifiers and abstain without evidence."""

import logging
import re
import sqlite3
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import ValidationError

from tommy.contracts.common import SourceCitation, SourceKind
from tommy.contracts.model import EvidenceChunk, RetrievalQuery, RetrievalResult

from .catalog import SourceSpec
from .chunking import MAX_CHUNK_CHARS, fold, tokenize
from .embedding import EmbeddingError, FixtureEmbedding, checked_vectors, read_vector
from .index import IndexError, SQLiteKnowledgeIndex, eligible, make_fts

LOGGER = logging.getLogger(__name__)
ENUM = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")
STOP_WORDS = frozenset(
    "a the of for and what how is are be to in on at by with from this that "
    "la cua va mot nhung trong toi nao gi co duoc khong hay ve cho voi tu den khi "
    "theo cac nay em sep ban can muon biet hoi xem xin vui long hien tai nhu "
    "the thi bi da dang se o ra vao".split()
)
NEGATED_ENUM = re.compile(
    r"(?i)\b(?:khong(?:\s+(?:can|dung|ap dung|xem|noi den))?|loai|tru|bo qua)\s+([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)\b"
)
MAX_QUERY_TERMS = 24
MAX_VECTOR_CANDIDATES = 100
CONFLICT_PREFIX = "[XUNG ĐỘT] Cần đối chiếu nhóm nguồn hoặc các phiên bản đang cùng áp dụng.\n"


@dataclass(frozen=True, slots=True)
class SearchResult:
    status: Literal["found", "no_evidence", "conflict", "unavailable"]
    evidence: tuple[EvidenceChunk, ...] = ()
    keyword_backend: Literal["fts5", "token"] | None = None
    fixture_vectors_used: bool = False


@dataclass(frozen=True, slots=True)
class _Candidate:
    chunk_id: str
    spec: SourceSpec
    locator: str
    text: str
    score: float


def _edit_one(left: str, right: str) -> bool:
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        diffs = [i for i, (a, b) in enumerate(zip(left, right, strict=True)) if a != b]
        return len(diffs) == 1 or (
            len(diffs) == 2 and diffs[1] == diffs[0] + 1
            and left[diffs[0]] == right[diffs[1]] and left[diffs[1]] == right[diffs[0]]
        )
    shorter, longer = sorted((left, right), key=len)
    mismatch = next((i for i, char in enumerate(shorter) if char != longer[i]), len(shorter))
    return shorter[mismatch:] == longer[mismatch + 1:]


def _typo_match(terms: tuple[str, ...], tokens: set[str]) -> bool:
    missing = set(terms) - tokens
    if len(terms) < 2 or not (1 <= len(missing) <= 2) or len(terms) - len(missing) < 1:
        return False
    for term in missing:
        if not term.isalpha() or len(term) < 4:
            return False
        if not any(_edit_one(term, word) for word in tokens if word.isalpha() and len(word) >= 3):
            return False
    return True


def _keyword_hits(
    rows: Sequence[sqlite3.Row], terms: tuple[str, ...], connection: sqlite3.Connection, use_fts: bool,
) -> tuple[list[sqlite3.Row], Literal["fts5", "token"]]:
    fts = make_fts(connection, use_fts)
    scores: dict[int, float] = {}
    if fts:
        connection.executemany(
            "INSERT INTO scoped_fts(rowid, tokens) VALUES (?, ?)",
            ((row["rowid"], row["tokens"]) for row in rows),
        )
        expression = " AND ".join(f'"{term}"' for term in terms)
        scores = dict(connection.execute(
            "SELECT rowid, bm25(scoped_fts) FROM scoped_fts WHERE scoped_fts MATCH ?",
            (expression,),
        ).fetchall())

    needle = " ".join(terms)
    term_set = set(terms)
    matches = []
    for row in rows:
        if fts and row["rowid"] not in scores:
            continue
        if not fts and not term_set.issubset(row["tokens"].split()):
            continue
        phrase = f" {needle} " in f" {row['tokens']} "
        matches.append((not phrase, scores.get(row["rowid"], 0.0), row["chunk_id"], row))
    if matches:
        return [item[3] for item in sorted(matches)], "fts5" if fts else "token"
    # Try bounded 1-2 word typo recovery while requiring at least one exact anchor.
    fuzzy = [row for row in rows if _typo_match(terms, set(row["tokens"].split()))]
    if fuzzy:
        return sorted(fuzzy, key=lambda row: row["chunk_id"]), "fts5" if fts else "token"
    # Natural-language lexical fallback for longer questions (>= 6 content terms)
    # without turning short negative probes into false positives.
    if len(terms) >= 6:
        min_overlap = max(3, (len(terms) * 55 + 99) // 100)
        or_scores: dict[int, float] = {}
        if fts:
            or_expr = " OR ".join(f'"{term}"' for term in terms)
            or_scores = dict(connection.execute(
                "SELECT rowid, bm25(scoped_fts) FROM scoped_fts WHERE scoped_fts MATCH ?",
                (or_expr,),
            ).fetchall())
        relaxed = []
        for row in rows:
            if fts and row["rowid"] not in or_scores:
                continue
            row_tokens = set(row["tokens"].split())
            overlap = len(term_set & row_tokens)
            if overlap < min_overlap:
                typo_bonus = sum(
                    1 for t in (term_set - row_tokens)
                    if t.isalpha() and len(t) >= 4
                    and any(_edit_one(t, w) for w in row_tokens if w.isalpha() and len(w) >= 3)
                )
                overlap += typo_bonus
            if overlap >= min_overlap:
                relaxed.append((-overlap, or_scores.get(row["rowid"], 0.0), row["chunk_id"], row))
        if relaxed:
            return [item[3] for item in sorted(relaxed)], "fts5" if fts else "token"
    return [], "fts5" if fts else "token"


def _score_groups(specs: Sequence[SourceSpec]) -> dict[tuple[str, str], set[str]]:
    groups: dict[tuple[str, str], set[str]] = {}
    for spec in specs:
        for key, variant in _variants(spec):
            groups.setdefault(key, set()).add(variant)
    return groups


def _variants(spec: SourceSpec) -> list[tuple[tuple[str, str], str]]:
    keys = [(("version", spec.source_id), spec.version)]
    if spec.conflict_group is not None and spec.conflict_variant is not None:
        keys.append((("declared", spec.conflict_group), spec.conflict_variant))
    return keys


def _conflicting(
    candidates: list[_Candidate], groups: dict[tuple[str, str], set[str]],
) -> tuple[bool, list[_Candidate]]:
    representatives: dict[tuple[tuple[str, str], str], _Candidate] = {}
    for candidate in candidates:
        for key, variant in _variants(candidate.spec):
            if len(groups[key]) > 1:
                representatives.setdefault((key, variant), candidate)
    if not representatives:
        return False, []
    for key, _ in representatives:
        if any((key, variant) not in representatives for variant in groups[key]):
            return True, []
    by_id = {candidate.chunk_id: candidate for candidate in representatives.values()}
    return True, list(by_id.values())


def _evidence(
    candidates: list[_Candidate], query: RetrievalQuery, *, conflict: bool,
) -> tuple[EvidenceChunk, ...]:
    result: list[EvidenceChunk] = []
    fingerprints: set[str] = set()
    budget = query.max_evidence_chars
    for candidate in candidates:
        if not eligible(candidate.spec, query):
            if conflict:
                return ()
            continue
        text = CONFLICT_PREFIX + candidate.text if conflict else candidate.text
        if len(result) == query.limit or len(text) > min(MAX_CHUNK_CHARS, budget):
            if conflict:
                return ()
            if len(result) == query.limit:
                break
            continue
        if not conflict:
            # Keep accents, ordering, negation, punctuation and enums unique.
            fingerprint = " ".join(unicodedata.normalize("NFC", text).split())
            if fingerprint in fingerprints:
                continue
            fingerprints.add(fingerprint)
        spec = candidate.spec
        result.append(EvidenceChunk(
            chunk_id=candidate.chunk_id,
            source=SourceCitation(
                source_id=spec.source_id, version=spec.version, locator=candidate.locator,
                kind=SourceKind.FIXTURE if spec.classification == "synthetic" else SourceKind.DOCUMENT,
                timestamp=spec.effective_at, applicability=spec.applicability,
            ),
            text=text, score=candidate.score, untrusted=True,
            scope=query.context.scope, entity=query.context.entity,
        ))
        budget -= len(text)
    return tuple(result)


class SQLiteRetriever:
    def __init__(
        self,
        index: SQLiteKnowledgeIndex,
        *,
        expected_catalog_digest: str | None = None,
        embedding: FixtureEmbedding | None = None,
        rrf_k: int = 60,
        min_fixture_similarity: float = 0.25,
    ) -> None:
        if rrf_k < 1 or not 0 <= min_fixture_similarity <= 1:
            raise ValueError("invalid retrieval ranking configuration")
        if embedding is not None and not isinstance(embedding, FixtureEmbedding):
            raise ValueError("only offline fixture embedding is supported")
        self.index = index
        self.expected_catalog_digest = expected_catalog_digest
        self.embedding = embedding
        self.rrf_k = rrf_k
        self.min_fixture_similarity = min_fixture_similarity

    async def retrieve(self, query: RetrievalQuery) -> list[EvidenceChunk]:
        return list((await self.search(query)).evidence)

    async def retrieve_result(self, query: RetrievalQuery) -> RetrievalResult:
        result = await self.search(query)
        return RetrievalResult(status=result.status, evidence=result.evidence)

    async def _vector_ranks(self, text: str, vectors: dict[str, bytes]) -> dict[str, int]:
        if not vectors or self.embedding is None:
            return {}
        config = self.embedding.config
        try:
            batch = await self.embedding.embed([text])
            (encoded,) = checked_vectors(batch, config, 1)
            matrix = np.stack([read_vector(raw, config) for raw in vectors.values()])
            similarities = matrix @ read_vector(encoded, config)
        except EmbeddingError:
            LOGGER.warning("Incompatible fixture vectors; using keyword results")
            return {}
        ranked = sorted(
            (-(float(score)), key)
            for key, score in zip(vectors, similarities, strict=True)
            if score >= self.min_fixture_similarity
        )
        return {key: rank for rank, (_, key) in enumerate(ranked, 1)}

    async def search(self, query: RetrievalQuery) -> SearchResult:
        negated_enums = {match.group(1) for match in NEGATED_ENUM.finditer(fold(query.text))}
        originals = tokenize(query.text)
        exact_codes = {
            word for word in originals
            if ENUM.fullmatch(word) and len(word) > 1 and word not in negated_enums
        }
        terms = tuple(
            dict.fromkeys(
                fold(word) for word in originals
                if word not in negated_enums and (word in exact_codes or fold(word) not in STOP_WORDS)
            )
        )
        if not terms or len(terms) > MAX_QUERY_TERMS:
            return SearchResult("no_evidence")
        vectors: dict[str, bytes] = {}
        try:
            with self.index.scoped(query, self.expected_catalog_digest) as corpus:
                if corpus is None:
                    return SearchResult("unavailable")
                if not corpus.sources:
                    return SearchResult("no_evidence")
                rows = corpus.conn.execute(
                    "SELECT chunks.rowid, chunks.* FROM allowed_sources "
                    "JOIN chunks USING (source_key) ORDER BY chunks.chunk_id"
                ).fetchall()
                hits, backend = _keyword_hits(rows, terms, corpus.conn, self.index.use_fts)
                if not hits:
                    return SearchResult("no_evidence", keyword_backend=backend)
                exact_hits = {
                    row["chunk_id"] for row in hits
                    if exact_codes and exact_codes.issubset(tokenize(row["text"]))
                }
                if (
                    query.context.actor.demo and self.embedding is not None
                    and corpus.vector_key == self.embedding.config.key
                ):
                    for row in hits[:MAX_VECTOR_CANDIDATES]:
                        cached = corpus.conn.execute(
                            "SELECT vector FROM vector_cache WHERE content_hash = ? AND vector_key = ?",
                            (row["content_hash"], corpus.vector_key),
                        ).fetchone()
                        if cached is not None:
                            vectors[row["chunk_id"]] = cached[0]
            vector_ranks = await self._vector_ranks(query.text, vectors)
            if not self.index.is_current_generation(corpus.generation):
                return SearchResult("unavailable")
            candidates = []
            for rank, row in enumerate(hits, 1):
                key = row["chunk_id"]
                score = 1.0 / (self.rrf_k + rank)
                if key in vector_ranks:
                    score += 1.0 / (self.rrf_k + vector_ranks[key])
                candidates.append(_Candidate(
                    key, corpus.sources[row["source_key"]], row["locator"], row["text"], score,
                ))
            candidates.sort(key=lambda item: (item.chunk_id not in exact_hits, -item.score, item.chunk_id))
            groups = _score_groups(list(corpus.sources.values()))
            conflict, representatives = _conflicting(candidates, groups)
            evidence = _evidence(representatives if conflict else candidates, query, conflict=conflict)
            if conflict:
                return SearchResult("conflict", evidence, backend, bool(vector_ranks))
            return SearchResult(
                "found" if evidence else "no_evidence", evidence, backend, bool(vector_ranks),
            )
        except (sqlite3.Error, IndexError, ValidationError):
            LOGGER.warning("Local knowledge index unavailable")
            return SearchResult("unavailable")
