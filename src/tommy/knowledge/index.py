"""Incremental SQLite storage with one atomic, reversible write per generation."""

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from tommy.contracts.common import Applicability, Role, VerifiedContext
from tommy.contracts.model import RetrievalQuery

from .catalog import SHA256, Catalog, CatalogError, SourceSpec, sha256
from .chunking import (
    CHUNK_POLICY_VERSION,
    DEFAULT_TARGET_CHARS,
    MAX_INDEX_CHARS,
    MAX_INDEX_CHUNKS,
    Chunk,
    ChunkBudget,
    chunk_source,
    fold,
    tokenize,
)
from .embedding import FixtureEmbedding, VectorConfig, checked_vectors, read_vector

SCHEMA_VERSION = 1
APPLICATION_ID = 0x544B4E57
LOGGER = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    generation TEXT NOT NULL, catalog_digest TEXT NOT NULL, chunk_policy TEXT NOT NULL,
    demo INTEGER NOT NULL, vector_key TEXT, vector_model TEXT, vector_version TEXT,
    vector_dimension INTEGER, as_of TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
    source_key TEXT PRIMARY KEY, metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY, source_key TEXT NOT NULL REFERENCES sources ON DELETE CASCADE,
    content_hash TEXT NOT NULL, locator TEXT NOT NULL, text TEXT NOT NULL,
    tokens TEXT NOT NULL, headings TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_source ON chunks (source_key);
CREATE INDEX IF NOT EXISTS chunks_content ON chunks (content_hash);
CREATE TABLE IF NOT EXISTS vector_cache (
    content_hash TEXT NOT NULL, vector_key TEXT NOT NULL, vector BLOB NOT NULL,
    PRIMARY KEY (content_hash, vector_key)
);
"""


class IndexError(ValueError):
    """Sanitized local index failure."""


@dataclass(frozen=True, slots=True)
class RebuildResult:
    generation: str
    updated_sources: int
    retired_sources: int
    updated_chunks: int


@dataclass(frozen=True, slots=True)
class IndexStatus:
    status: Literal["ready", "unavailable", "stale"]
    generation: str | None = None
    approved_sources: int = 0
    indexed_chunks: int = 0
    as_of: str | None = None
    size_bytes: int = 0
    demo: bool | None = None
    catalog_digest: str | None = None
    keyword_backend: str | None = None
    vector_model: str | None = None
    vector_version: str | None = None
    vector_dimension: int | None = None


@dataclass(frozen=True, slots=True)
class ScopedCorpus:
    conn: sqlite3.Connection
    sources: dict[str, SourceSpec]
    vector_key: str | None
    generation: str


def valid_context(context: VerifiedContext) -> bool:
    project = context.scope.project_id
    return (
        context.actor.role in {Role.PM, Role.SUP}
        and (project is None or project in context.actor.permitted_project_ids)
        and (context.entity is None or project is not None)
    )


def eligible(spec: SourceSpec, query: RetrievalQuery) -> bool:
    context = query.context
    actor = context.actor
    return (
        spec.approval == "approved"
        and spec.applicability == query.applicability
        and query.applicability in {Applicability.CURRENT, Applicability.PROPOSED}
        and (not query.source_ids or spec.source_id in query.source_ids)
        and (not query.versions or spec.version in query.versions)
        and context.verified_at >= spec.effective_at
        and (spec.expires_at is None or context.verified_at < spec.expires_at)
        and context.actor.demo == (spec.classification == "synthetic")
        and actor.role in spec.roles
        and (not spec.project_ids or context.scope.project_id in spec.project_ids)
        and (not spec.actor_ids or actor.actor_id in spec.actor_ids)
        and (not spec.entities or context.entity in spec.entities)
    )


def make_fts(conn: sqlite3.Connection, enabled: bool) -> bool:
    if enabled:
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE temp.scoped_fts USING fts5("
                "tokens, tokenize=\"unicode61 remove_diacritics 0 tokenchars '_'\")"
            )
            return True
        except sqlite3.OperationalError as exc:
            if "no such module: fts5" not in str(exc).lower():
                raise
            LOGGER.warning("SQLite FTS5 unavailable; using local token search")
    return False


class SQLiteKnowledgeIndex:
    def __init__(self, path: Path, *, use_fts: bool = True) -> None:
        self.path = path.resolve()
        self.use_fts = use_fts

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        mode = "rwc" if write else "ro"
        conn = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=2)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA temp_store = MEMORY")
            if write:
                # Withdrawn data also needs the database file's local ACL and lifecycle policy.
                conn.execute("PRAGMA secure_delete = ON")
            yield conn
        finally:
            conn.close()

    def _state(self, conn: sqlite3.Connection, *, initialize: bool = False) -> sqlite3.Row | None:
        schema = conn.execute("PRAGMA user_version").fetchone()[0]
        if schema == 0:
            if conn.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' LIMIT 1").fetchone():
                raise IndexError("path contains a database owned by another application")
            if not initialize:
                return None
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        elif schema != SCHEMA_VERSION or conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise IndexError("unsupported knowledge index schema")
        return cast(sqlite3.Row | None, conn.execute("SELECT * FROM state WHERE singleton = 1").fetchone())

    def _snapshot(
        self, demo: bool, config: VectorConfig | None,
    ) -> tuple[sqlite3.Row | None, set[str], dict[str, bytes]]:
        if not self.path.exists():
            return None, set(), {}
        with self._connection() as conn:
            conn.execute("BEGIN")
            state = self._state(conn)
            if state is None:
                return None, set(), {}
            if bool(state["demo"]) != demo:
                raise IndexError("DEMO and runtime indexes require separate database paths")
            keys = {row[0] for row in conn.execute("SELECT source_key FROM sources")}
            cache = {}
            if config is not None and state["vector_key"] == config.key:
                cache = dict(conn.execute(
                    "SELECT content_hash, vector FROM vector_cache WHERE vector_key = ?",
                    (config.key,),
                ).fetchall())
            return state, keys, cache

    async def rebuild(
        self,
        catalog: Catalog,
        *,
        embedding: FixtureEmbedding | None = None,
        target_chars: int = DEFAULT_TARGET_CHARS,
        force: bool = False,
        expected_generation: str | None = None,
        require_expected_generation: bool = False,
        retire_only: bool = False,
    ) -> RebuildResult:
        if not 1 <= target_chars <= 4000:
            raise CatalogError("invalid chunk target")
        if embedding is not None and (not catalog.demo or not isinstance(embedding, FixtureEmbedding)):
            raise IndexError("only explicit offline fixture embedding is supported")
        config = embedding.config if embedding is not None else None
        policy = f"{CHUNK_POLICY_VERSION}:{target_chars}"
        source_specs = {asset.spec.key: asset.spec for asset in catalog.assets}
        state, old_keys, cache = self._snapshot(catalog.demo, config)
        base: str | None = state["generation"] if state is not None else None
        old_policy = state["chunk_policy"] if state is not None else None
        old_vector_key = state["vector_key"] if state is not None else None
        vector_key = config.key if config else None
        if (
            expected_generation is not None and expected_generation != base
            or require_expected_generation and expected_generation != base
        ):
            raise IndexError("current generation does not match --expect-generation")
        if retire_only and source_specs.keys() - old_keys:
            raise IndexError("retire cannot add or replace approved sources")
        unchanged = (
            state is not None and state["catalog_digest"] == catalog.digest and old_policy == policy
            and old_vector_key == vector_key and old_keys == source_specs.keys()
        )
        if unchanged and base is not None:
            if not force:
                return RebuildResult(base, 0, 0, 0)
            generation = base
        else:
            # Reapproving an older manifest creates a fresh activation, preventing stale reads (A→B→A).
            generation = sha256(json.dumps([
                base, SCHEMA_VERSION, catalog.digest, catalog.demo, policy, vector_key,
                sorted(source_specs),
            ]).encode())
        retired = old_keys - source_specs.keys()
        replaced = force or old_policy != policy
        kept = old_keys & source_specs.keys() if not replaced else set()
        budget = ChunkBudget()
        changes = {
            asset.spec.key: chunk_source(asset, target_chars, budget=budget)
            for asset in catalog.assets if asset.spec.key not in kept
        }
        updated_chunks = sum(map(len, changes.values()))
        needed = {
            chunk.content_hash: chunk.text
            for chunks in changes.values() for chunk in chunks
        }
        if config is not None and embedding is not None:
            # A config change can require new vectors for otherwise unchanged chunks.
            if kept and old_vector_key != config.key:
                with self._connection() as conn:
                    conn.execute("BEGIN")
                    latest = self._state(conn)
                    if latest is None or latest["generation"] != base:
                        raise IndexError("index changed concurrently; retry rebuild")
                    for row in conn.execute("SELECT source_key, content_hash, text FROM chunks"):
                        if row["source_key"] in kept:
                            needed[row["content_hash"]] = row["text"]
            await self._fill_vectors(embedding, config, cache, needed)
        return self._commit(
            catalog, base, generation, policy, config, old_keys - kept,
            source_specs, changes, cache, len(retired), updated_chunks,
        )

    @staticmethod
    async def _fill_vectors(
        embedding: FixtureEmbedding, config: VectorConfig, cache: dict[str, bytes],
        needed: dict[str, str],
    ) -> None:
        missing = sorted(needed.keys() - cache.keys())
        for key in needed.keys() & cache.keys():
            read_vector(cache[key], config)
        for offset in range(0, len(missing), 64):
            keys = missing[offset:offset + 64]
            batch = await embedding.embed([needed[key] for key in keys])
            cache.update(zip(keys, checked_vectors(batch, config, len(keys)), strict=True))

    def _commit(
        self, catalog: Catalog, base: str | None, generation: str, policy: str,
        config: VectorConfig | None, remove: set[str], source_specs: dict[str, SourceSpec],
        changes: dict[str, tuple[Chunk, ...]], cache: dict[str, bytes], retired_count: int,
        updated_chunks: int,
    ) -> RebuildResult:
        try:
            with self._connection(write=True) as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                state = self._state(conn, initialize=True)
                current = state["generation"] if state is not None else None
                if current != base:
                    raise IndexError("index changed concurrently; retry rebuild")
                conn.executemany("DELETE FROM sources WHERE source_key = ?", ((key,) for key in remove))
                conn.executemany(
                    "INSERT INTO sources VALUES (?, ?)",
                    ((key, source_specs[key].model_dump_json()) for key in changes),
                )
                conn.executemany(
                    "INSERT INTO chunks VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        (chunk.chunk_id, key, chunk.content_hash, chunk.source.locator, chunk.text,
                         " ".join(map(fold, tokenize(chunk.text))), json.dumps(chunk.headings))
                        for key, chunks in changes.items() for chunk in chunks
                    ),
                )
                chunk_count, char_count = conn.execute(
                    "SELECT count(*), coalesce(sum(length(text)), 0) FROM chunks"
                ).fetchone()
                if chunk_count > MAX_INDEX_CHUNKS or char_count > MAX_INDEX_CHARS:
                    raise IndexError("index exceeds chunk limit")
                if config is not None:
                    conn.executemany(
                        "INSERT OR IGNORE INTO vector_cache VALUES (?, ?, ?)",
                        ((key, config.key, raw) for key, raw in cache.items()),
                    )
                conn.execute(
                    "DELETE FROM vector_cache WHERE vector_key IS NOT ? OR NOT EXISTS ("
                    "SELECT 1 FROM chunks WHERE chunks.content_hash = vector_cache.content_hash)",
                    (config.key if config else None,),
                )
                if config is not None and conn.execute(
                    "SELECT 1 FROM chunks WHERE NOT EXISTS ("
                    "SELECT 1 FROM vector_cache WHERE vector_cache.content_hash = chunks.content_hash "
                    "AND vector_key = ?) LIMIT 1", (config.key,),
                ).fetchone():
                    raise IndexError("vector generation is incomplete")
                conn.execute(
                    "INSERT OR REPLACE INTO state VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (generation, catalog.digest, policy, catalog.demo, config.key if config else None,
                     config.model_id if config else None, config.version if config else None,
                     config.dimension if config else None, datetime.now(UTC).isoformat()),
                )
        except sqlite3.Error:
            raise IndexError("index write failed") from None
        return RebuildResult(generation, len(changes), retired_count, updated_chunks)

    @contextmanager
    def scoped(
        self, query: RetrievalQuery, expected_catalog_digest: str | None,
    ) -> Iterator[ScopedCorpus | None]:
        if not valid_context(query.context) or not self.path.is_file():
            yield None
            return
        if not query.context.actor.demo and not SHA256.fullmatch(expected_catalog_digest or ""):
            yield None
            return
        with self._connection() as conn:
            conn.execute("BEGIN")
            state = self._state(conn)
            if (
                state is None
                or bool(state["demo"]) != query.context.actor.demo
                or expected_catalog_digest not in (None, state["catalog_digest"])
            ):
                yield None
                return
            sources = {}
            for row in conn.execute("SELECT source_key, metadata FROM sources"):
                spec = SourceSpec.model_validate_json(row["metadata"])
                if eligible(spec, query):
                    sources[row["source_key"]] = spec
            conn.execute("CREATE TEMP TABLE allowed_sources (source_key TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO allowed_sources VALUES (?)", ((key,) for key in sources))
            yield ScopedCorpus(conn, sources, state["vector_key"], state["generation"])

    def status(self, expected_catalog_digest: str | None = None) -> IndexStatus:
        if not self.path.is_file():
            return IndexStatus("unavailable")
        with self._connection() as conn:
            conn.execute("BEGIN")
            state = self._state(conn)
            if state is None:
                return IndexStatus("unavailable", size_bytes=self.path.stat().st_size)
            approved_sources = conn.execute("SELECT count(*) FROM sources").fetchone()[0]
            status: Literal["ready", "unavailable", "stale"]
            if expected_catalog_digest not in (None, state["catalog_digest"]):
                status = "stale"
            else:
                status = "ready" if approved_sources else "unavailable"
            return IndexStatus(
                status=status,
                generation=state["generation"],
                approved_sources=approved_sources,
                indexed_chunks=conn.execute("SELECT count(*) FROM chunks").fetchone()[0],
                as_of=state["as_of"], size_bytes=self.path.stat().st_size, demo=bool(state["demo"]),
                catalog_digest=state["catalog_digest"],
                keyword_backend="fts5" if make_fts(conn, self.use_fts) else "token",
                vector_model=state["vector_model"], vector_version=state["vector_version"],
                vector_dimension=state["vector_dimension"],
            )

    def is_current_generation(self, generation: str) -> bool:
        if not self.path.is_file():
            return False
        with self._connection() as conn:
            state = self._state(conn)
            return state is not None and state["generation"] == generation
