import asyncio
import math
import os
import platform
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from statistics import median
from time import perf_counter
from typing import Literal

from pydantic import Field

from tommy.contracts.common import WireModel

Phase = Literal["cold", "warm"]


class Benchmark(WireModel):
    phase: Phase
    concurrency: int = Field(ge=1, strict=True)
    sample_count: int = Field(ge=1, strict=True)
    p50_ms: float = Field(ge=0, allow_inf_nan=False)
    p95_ms: float = Field(ge=0, allow_inf_nan=False)

    @classmethod
    def from_timings(
        cls, timings: Sequence[float], *, phase: Phase, concurrency: int
    ) -> "Benchmark":
        if not timings or any(not math.isfinite(value) or value < 0 for value in timings):
            raise ValueError("benchmark needs finite, nonnegative samples")
        ordered = sorted(timings)
        return cls(
            phase=phase, concurrency=concurrency, sample_count=len(ordered),
            p50_ms=median(ordered), p95_ms=ordered[math.ceil(len(ordered) * 0.95) - 1],
        )


async def benchmark_turns(
    turn: Callable[[int], Awaitable[None]], *, phase: Phase, sample_count: int, concurrency: int
) -> Benchmark:
    if not 1 <= concurrency <= sample_count:
        raise ValueError("concurrency must be between 1 and the sample count")

    async def measure(index: int) -> float:
        start = perf_counter()
        await turn(index)
        return (perf_counter() - start) * 1000

    timings = []
    for start in range(0, sample_count, concurrency):
        timings.extend(await asyncio.gather(
            *(measure(index) for index in range(start, min(start + concurrency, sample_count)))
        ))
    return Benchmark.from_timings(timings, phase=phase, concurrency=concurrency)


class BenchmarkEnvironment(WireModel):
    os: str
    architecture: str
    processor: str | None
    logical_cpus: int | None
    python: str

    @classmethod
    def current(cls) -> "BenchmarkEnvironment":
        return cls(
            os=platform.system(), architecture=platform.machine(),
            processor=platform.processor() or None, logical_cpus=os.cpu_count(),
            python=platform.python_version(),
        )


@dataclass(frozen=True)
class RetrievalSample:
    relevant_ids: tuple[str, ...]
    ranked_ids: tuple[str, ...]
    cited_ids: tuple[str, ...]


class RetrievalMetrics(WireModel):
    k: int
    sample_count: int
    relevant: int
    retrieved_relevant: int
    citations: int
    relevant_citations: int
    recall: float | None
    precision: float | None


def retrieval_metrics(samples: Sequence[RetrievalSample], *, k: int) -> RetrievalMetrics:
    if k < 1:
        raise ValueError("k must be positive")
    relevant = retrieved_relevant = citations = relevant_citations = 0
    for sample in samples:
        gold = set(sample.relevant_ids)
        relevant += len(gold)
        retrieved_relevant += len(gold.intersection(sample.ranked_ids[:k]))
        unique_citations = set(sample.cited_ids)
        citations += len(unique_citations)
        relevant_citations += len(gold & unique_citations)
    return RetrievalMetrics(
        k=k, sample_count=len(samples), relevant=relevant,
        retrieved_relevant=retrieved_relevant, citations=citations,
        relevant_citations=relevant_citations,
        recall=retrieved_relevant / relevant if relevant else None,
        precision=relevant_citations / citations if citations else None,
    )
