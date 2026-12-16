"""Offline implementations of the frozen EmbeddingPort."""

import hashlib
from collections.abc import Sequence
from typing import Annotated

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from tommy.contracts.common import Identifier, Label, WireModel
from tommy.contracts.model import EmbeddingBatch


class EmbeddingError(ValueError):
    pass


class VectorConfig(WireModel):
    model_id: Label = "tommy-fixture-hash"
    version: Identifier = "fixture-v1"
    dimension: Annotated[int, Field(strict=True, ge=1, le=4096)] = 16

    @property
    def key(self) -> str:
        return hashlib.sha256(
            repr(("fixture-shake256", self.model_id, self.version, self.dimension)).encode()
        ).hexdigest()


class DisabledEmbedding:
    async def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        return EmbeddingBatch(status="unavailable")


class FixtureEmbedding:
    """Deterministic test vectors. Cosine values have no semantic meaning."""

    def __init__(self, config: VectorConfig = VectorConfig()) -> None:
        self.config = config

    async def embed(self, texts: Sequence[str]) -> EmbeddingBatch:
        if len(texts) > 64:
            raise EmbeddingError("fixture batch exceeds limit")
        config = self.config
        vectors = []
        for text in texts:
            seed = (config.key + "\n" + text).encode()
            raw = hashlib.shake_256(seed).digest(config.dimension)
            vectors.append(tuple(byte - 127.5 for byte in raw))
        return EmbeddingBatch(
            status="ok",
            model_id=config.model_id,
            version=config.version,
            dimension=config.dimension,
            provenance="DEMO",
            vectors=tuple(vectors),
        )


def normalized_vector(values: NDArray[np.float64]) -> NDArray[np.float32]:
    if not np.all(np.isfinite(values)) or np.max(np.abs(values)) > np.finfo(np.float32).max:
        raise EmbeddingError("invalid vector values")
    norm = float(np.linalg.norm(values))
    if not np.isfinite(norm) or norm == 0:
        raise EmbeddingError("invalid vector norm")
    return (values / norm).astype("<f4")


def checked_vectors(batch: EmbeddingBatch, config: VectorConfig, count: int) -> tuple[bytes, ...]:
    if (
        batch.status != "ok"
        or batch.provenance != "DEMO"
        or batch.model_id != config.model_id
        or batch.version != config.version
        or batch.dimension != config.dimension
        or len(batch.vectors) != count
    ):
        raise EmbeddingError("incompatible embedding batch")
    encoded = []
    for vector in batch.vectors:
        if len(vector) != config.dimension:
            raise EmbeddingError("incompatible vector dimension")
        encoded.append(normalized_vector(np.asarray(vector, dtype=np.float64)).tobytes())
    return tuple(encoded)


def read_vector(raw: bytes, config: VectorConfig) -> NDArray[np.float32]:
    if len(raw) != config.dimension * 4:
        raise EmbeddingError("incompatible stored vector dimension")
    return normalized_vector(np.frombuffer(raw, dtype="<f4").astype(np.float64))
