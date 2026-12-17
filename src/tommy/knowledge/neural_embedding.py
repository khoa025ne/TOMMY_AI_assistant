"""Pinned local CPU ONNX INT8 neural embedding & persistent SQLite vector store.

Strictly separated from FixtureEmbedding:
- Local files only (verifies SHA-256 digests before loading; zero outbound network).
- Bounded CPU threads (intra=2, inter=1), batch size, token length, and concurrency queue.
- Proper E5 prefixes ("query: " for queries, "passage: " for indexed chunks).
- Dedicated SQLite table (`neural_vectors`) keyed by `(model_id, revision, digests, dimension)`
  so real neural vectors never mix with demo hash fixtures.
"""

from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from tommy.contracts.common import Applicability, Identifier, Label, Role, WireModel
from tommy.contracts.model import EmbeddingBatch

from .embedding import EmbeddingError, normalized_vector

E5_MODEL_ID = "intfloat/multilingual-e5-small"
E5_REVISION = "8d923955b027282ba975c0a4c825486c9ca4c490"
E5_ONNX_FILENAME = "model_qint8_avx512_vnni.onnx"
E5_TOKENIZER_FILENAME = "tokenizer.json"
E5_ONNX_SHA256 = "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"
E5_TOKENIZER_SHA256 = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
E5_DIMENSION = 384


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest().lower()


class NeuralVectorConfig(WireModel):
    model_id: Label = E5_MODEL_ID
    revision: Identifier = E5_REVISION
    model_filename: str = Field(default=E5_ONNX_FILENAME, min_length=1, max_length=128)
    tokenizer_filename: str = Field(default=E5_TOKENIZER_FILENAME, min_length=1, max_length=128)
    model_sha256: str = Field(default=E5_ONNX_SHA256, min_length=64, max_length=64)
    tokenizer_sha256: str = Field(default=E5_TOKENIZER_SHA256, min_length=64, max_length=64)
    dimension: Annotated[int, Field(strict=True, ge=1, le=4096)] = E5_DIMENSION
    max_length: Annotated[int, Field(strict=True, ge=16, le=512)] = 256
    max_batch_size: Annotated[int, Field(strict=True, ge=1, le=64)] = 32
    max_input_chars: Annotated[int, Field(strict=True, ge=64, le=16000)] = 4000
    intra_op_threads: Annotated[int, Field(strict=True, ge=1, le=4)] = 2
    inter_op_threads: Annotated[int, Field(strict=True, ge=1, le=2)] = 1
    query_prefix: str = "query: "
    passage_prefix: str = "passage: "
    provenance: Literal["VERIFIED"] = "VERIFIED"

    @property
    def key(self) -> str:
        return hashlib.sha256(
            repr(
                (
                    "local-onnx-neural",
                    self.model_id,
                    self.revision,
                    self.model_sha256.lower(),
                    self.tokenizer_sha256.lower(),
                    self.dimension,
                    self.max_length,
                )
            ).encode("utf-8")
        ).hexdigest()


class LocalNeuralEmbedding:
    """Local CPU ONNX INT8 EmbeddingPort implementation (zero network egress)."""

    def __init__(
        self,
        model_dir: Path,
        *,
        config: NeuralVectorConfig = NeuralVectorConfig(),
        deps_dir: Path | None = None,
        max_concurrency: int = 2,
        verify_digests: bool = True,
    ) -> None:
        self.model_dir = model_dir.resolve()
        self.config = config
        self.deps_dir = deps_dir.resolve() if deps_dir is not None else None
        self._verify_digests = verify_digests
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))
        self._session: Any = None
        self._tokenizer: Any = None
        self._input_names: tuple[str, ...] = ()

    def _ensure_loaded(self) -> None:
        if self._session is not None and self._tokenizer is not None:
            return
        model_path = self.model_dir / self.config.model_filename
        tok_path = self.model_dir / self.config.tokenizer_filename
        for p in (model_path, tok_path):
            if not p.is_file() or p.is_symlink():
                raise EmbeddingError(f"local model artifact missing or symlink: {p.name}")
        if self._verify_digests:
            if _sha256_file(model_path) != self.config.model_sha256.lower():
                raise EmbeddingError("ONNX model SHA-256 mismatch")
            if _sha256_file(tok_path) != self.config.tokenizer_sha256.lower():
                raise EmbeddingError("tokenizer SHA-256 mismatch")

        if self.deps_dir is not None and self.deps_dir.is_dir():
            deps_str = str(self.deps_dir)
            if deps_str not in sys.path:
                sys.path.insert(0, deps_str)
        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
            from tokenizers import Tokenizer  # type: ignore[import-not-found]
        except ImportError as exc:
            raise EmbeddingError("onnxruntime/tokenizers not installed locally") from exc

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self.config.intra_op_threads
        opts.inter_op_num_threads = self.config.inter_op_threads
        session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        tokenizer = Tokenizer.from_file(str(tok_path))
        tokenizer.enable_truncation(max_length=self.config.max_length)
        tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        self._session = session
        self._tokenizer = tokenizer
        self._input_names = tuple(item.name for item in session.get_inputs())

    def _encode_sync(self, texts: Sequence[str], *, prefix: str) -> tuple[tuple[float, ...], ...]:
        self._ensure_loaded()
        if not texts:
            return ()
        if len(texts) > self.config.max_batch_size:
            raise EmbeddingError("embedding batch exceeds max_batch_size")
        prefixed = []
        for text in texts:
            if len(text) > self.config.max_input_chars:
                raise EmbeddingError("embedding input exceeds max_input_chars")
            prefixed.append(prefix + text)

        encodings = self._tokenizer.encode_batch(prefixed)
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        token_type_ids = np.array([e.type_ids for e in encodings], dtype=np.int64)
        all_feeds = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "token_type_ids": token_type_ids,
        }
        feed = {name: all_feeds[name] for name in self._input_names if name in all_feeds}
        hidden: NDArray[np.float32] = self._session.run(None, feed)[0]
        mask = attention_mask[..., None].astype(np.float64)
        pooled = (hidden.astype(np.float64) * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1.0, None)
        vectors: list[tuple[float, ...]] = []
        for row in pooled:
            normed = normalized_vector(row)
            if len(normed) != self.config.dimension:
                raise EmbeddingError("unexpected neural vector dimension")
            vectors.append(tuple(float(x) for x in normed))
        return tuple(vectors)

    async def _embed_with_prefix(self, texts: Sequence[str], *, prefix: str) -> EmbeddingBatch:
        if not texts:
            return EmbeddingBatch(
                status="ok",
                model_id=self.config.model_id,
                version=self.config.revision,
                dimension=self.config.dimension,
                provenance=self.config.provenance,
                vectors=(),
            )
        async with self._semaphore:
            vectors = await asyncio.to_thread(self._encode_sync, texts, prefix=prefix)
        return EmbeddingBatch(
            status="ok",
            model_id=self.config.model_id,
            version=self.config.revision,
            dimension=self.config.dimension,
            provenance=self.config.provenance,
            vectors=vectors,
        )

    async def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        """Embed user queries using the E5 query prefix."""
        return await self._embed_with_prefix(texts, prefix=self.config.query_prefix)

    async def embed_passages(self, texts: Sequence[str]) -> EmbeddingBatch:
        """Embed knowledge chunks/passages using the E5 passage prefix."""
        return await self._embed_with_prefix(texts, prefix=self.config.passage_prefix)


@dataclass(frozen=True, slots=True)
class NeuralChunkRecord:
    chunk_id: str
    content_hash: str
    source_id: str
    version: str
    roles: tuple[Role, ...]
    project_id: str | None
    applicability: Applicability
    text: str


@dataclass(frozen=True, slots=True)
class NeuralHit:
    chunk_id: str
    source_id: str
    version: str
    score: float
    text: str


class SQLiteNeuralVectorStore:
    """Persistent SQLite neural vector index isolated from demo fixture vectors."""

    def __init__(self, db_path: Path, config: NeuralVectorConfig = NeuralVectorConfig()) -> None:
        self.db_path = db_path
        self.config = config
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS neural_generations (
                    generation INTEGER PRIMARY KEY AUTOINCREMENT,
                    vector_key TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    dimension INTEGER NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS neural_vectors (
                    generation INTEGER NOT NULL,
                    chunk_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    vector_key TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    roles_csv TEXT NOT NULL,
                    project_id TEXT,
                    applicability TEXT NOT NULL,
                    retired INTEGER NOT NULL DEFAULT 0,
                    text TEXT NOT NULL,
                    vector BLOB NOT NULL,
                    indexed_at TEXT NOT NULL,
                    PRIMARY KEY (generation, chunk_id),
                    FOREIGN KEY (generation) REFERENCES neural_generations(generation) ON DELETE CASCADE
                )
                """
            )

    def active_generation(self) -> int | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT generation FROM neural_generations WHERE active = 1 AND vector_key = ? ORDER BY generation DESC LIMIT 1",
                (self.config.key,),
            ).fetchone()
            return int(row[0]) if row else None

    def publish_generation(
        self, records: Sequence[NeuralChunkRecord], batch: EmbeddingBatch
    ) -> int:
        if batch.status != "ok" or batch.dimension != self.config.dimension or len(batch.vectors) != len(records):
            raise EmbeddingError("neural batch does not match config or record count")
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE neural_generations SET active = 0 WHERE vector_key = ?", (self.config.key,))
            cur = conn.execute(
                "INSERT INTO neural_generations (vector_key, model_id, revision, dimension, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (self.config.key, self.config.model_id, self.config.revision, self.config.dimension, now),
            )
            gen = int(cur.lastrowid or 1)
            rows = []
            for rec, vec in zip(records, batch.vectors, strict=True):
                blob = normalized_vector(np.asarray(vec, dtype=np.float64)).tobytes()
                roles_csv = "," + ",".join(r.value for r in rec.roles) + ","
                rows.append(
                    (
                        gen, rec.chunk_id, rec.content_hash, self.config.key, rec.source_id,
                        rec.version, roles_csv, rec.project_id, rec.applicability.value,
                        0, rec.text, blob, now,
                    )
                )
            conn.executemany(
                """
                INSERT INTO neural_vectors (
                    generation, chunk_id, content_hash, vector_key, source_id, version,
                    roles_csv, project_id, applicability, retired, text, vector, indexed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            return gen

    def upsert_incremental(
        self, records: Sequence[NeuralChunkRecord], batch: EmbeddingBatch
    ) -> int:
        gen = self.active_generation()
        if gen is None:
            return self.publish_generation(records, batch)
        if batch.status != "ok" or batch.dimension != self.config.dimension or len(batch.vectors) != len(records):
            raise EmbeddingError("neural batch does not match config or record count")
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            for rec, vec in zip(records, batch.vectors, strict=True):
                blob = normalized_vector(np.asarray(vec, dtype=np.float64)).tobytes()
                roles_csv = "," + ",".join(r.value for r in rec.roles) + ","
                conn.execute(
                    """
                    INSERT INTO neural_vectors (
                        generation, chunk_id, content_hash, vector_key, source_id, version,
                        roles_csv, project_id, applicability, retired, text, vector, indexed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    ON CONFLICT(generation, chunk_id) DO UPDATE SET
                        content_hash=excluded.content_hash, version=excluded.version,
                        roles_csv=excluded.roles_csv, project_id=excluded.project_id,
                        applicability=excluded.applicability, retired=0,
                        text=excluded.text, vector=excluded.vector, indexed_at=excluded.indexed_at
                    """,
                    (
                        gen, rec.chunk_id, rec.content_hash, self.config.key, rec.source_id,
                        rec.version, roles_csv, rec.project_id, rec.applicability.value,
                        rec.text, blob, now,
                    ),
                )
        return gen

    def retire_source(self, source_id: str) -> int:
        gen = self.active_generation()
        if gen is None:
            return 0
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE neural_vectors SET retired = 1 WHERE generation = ? AND source_id = ?",
                (gen, source_id),
            )
            return cur.rowcount

    def rollback_to(self, generation: int) -> bool:
        with closing(self._connect()) as conn, conn:
            exists = conn.execute(
                "SELECT 1 FROM neural_generations WHERE generation = ? AND vector_key = ?",
                (generation, self.config.key),
            ).fetchone()
            if exists is None:
                return False
            conn.execute("UPDATE neural_generations SET active = 0 WHERE vector_key = ?", (self.config.key,))
            conn.execute("UPDATE neural_generations SET active = 1 WHERE generation = ?", (generation,))
            return True

    def scoped_search(
        self,
        query_vector: Sequence[float],
        *,
        role: Role,
        project_id: str | None,
        applicability: Applicability = Applicability.CURRENT,
        limit: int = 5,
        min_similarity: float = 0.0,
    ) -> tuple[NeuralHit, ...]:
        """Pre-scoring scope/role/project/applicability/retired filter BEFORE cosine scoring."""
        gen = self.active_generation()
        if gen is None:
            return ()
        q_vec = normalized_vector(np.asarray(query_vector, dtype=np.float64))
        role_needle = f",{role.value},"
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT chunk_id, source_id, version, text, vector
                FROM neural_vectors
                WHERE generation = ?
                  AND vector_key = ?
                  AND retired = 0
                  AND applicability = ?
                  AND instr(roles_csv, ?) > 0
                  AND (project_id IS NULL OR project_id = ?)
                ORDER BY chunk_id
                """,
                (gen, self.config.key, applicability.value, role_needle, project_id),
            ).fetchall()
        if not rows:
            return ()
        matrix = np.stack([np.frombuffer(r[4], dtype="<f4") for r in rows])
        scores = matrix @ q_vec
        ranked = sorted(
            (
                (float(score), r[0], r[1], r[2], r[3])
                for score, r in zip(scores, rows, strict=True)
                if float(score) >= min_similarity
            ),
            key=lambda item: (-item[0], item[1]),
        )[:limit]
        return tuple(
            NeuralHit(chunk_id=cid, source_id=sid, version=ver, score=sc, text=txt)
            for sc, cid, sid, ver, txt in ranked
        )
