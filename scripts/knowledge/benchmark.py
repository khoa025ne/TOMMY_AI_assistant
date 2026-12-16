"""Independent keyword relevance cases plus a generated, local scaling sample."""

import argparse
import asyncio
import json
import math
import os
import platform
import sqlite3
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from tommy.contracts.common import Role
from tommy.knowledge.catalog import load_catalog, sha256
from tommy.knowledge.index import SQLiteKnowledgeIndex
from tommy.knowledge.local_cli import DEMO_MANIFEST_SHA256, demo_query, load_demo_catalog
from tommy.knowledge.retrieval import SQLiteRetriever

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/knowledge/fixtures"
COVERAGE = ("coverage", "v1", "Fixture Coverage [L3]")
QUALITY_CASES = (
    ("độ phủ", {}, {COVERAGE}),
    ("do phu", {}, {COVERAGE}),
    ("READY_OK", {}, {COVERAGE}),
    ("kiem traa", {}, {COVERAGE}),
    ("PROPOSAL_MARKER", {"proposed": True}, {("proposal", "v1", "Fixture Proposal [L3]")}),
    ("ROLE_MARKER", {"role": Role.SUP}, {("supervisor", "v1", "Fixture SUP [L3]")}),
    ("RESTRICTED_MARKER", {"project": "project-demo"}, {("restricted", "v1", "Fixture Project [L3]")}),
    ("CONFLICT_MARKER", {}, {
        ("conflict", "v1", "Fixture Conflict v1 [L3]"),
        ("conflict", "v2", "Fixture Conflict v2 [L3]"),
    }),
    ("UNTRUSTED_MARKER", {}, {("untrusted", "v1", "Fixture Untrusted [L3]")}),
    ("RESTRICTED_MARKER", {}, set()),
    ("ROLE_MARKER", {}, set()),
    ("PROPOSAL_MARKER", {}, set()),
    ("UNKNOWN_MARKER", {}, set()),
    ("độ phủ thiên văn", {}, set()),
)


async def quality(directory: Path) -> dict:
    catalog = load_catalog(
        FIXTURES / "manifest.json", FIXTURES, DEMO_MANIFEST_SHA256, demo=True,
    )
    index = SQLiteKnowledgeIndex(directory / "quality.sqlite")
    await index.rebuild(catalog)
    retriever = SQLiteRetriever(index)
    matched = expected_count = citation_sets = negative_pass = negatives = 0
    for text, options, expected in QUALITY_CASES:
        evidence = await retriever.retrieve(demo_query(text, **options))
        actual = {(hit.source.source_id, hit.source.version, hit.source.locator) for hit in evidence}
        if expected:
            expected_count += len(expected)
            matched += len(expected & actual)
            citation_sets += int(actual == expected)
        else:
            negatives += 1
            negative_pass += int(not evidence)
    return {
        "cases": len(QUALITY_CASES),
        "positive_cases": len(QUALITY_CASES) - negatives,
        "recall_at_5": matched / expected_count,
        "expected_citations_found": matched,
        "expected_citations": expected_count,
        "exact_citation_sets": citation_sets,
        "negative_cases": negatives,
        "negative_pass": negative_pass,
    }


def generated_catalog(directory: Path, size: int):
    document = directory / f"synthetic-{size}.md"
    raw = "".join(
        f"# Hạng mục mẫu {number:05d}\n\nĐộ phủ và kiểm tra ITEM_{number:05d} trong fixture.\n\n"
        for number in range(size)
    ).encode()
    document.write_bytes(raw)
    contents = json.dumps({
        "schema_version": 1,
        "runtime_ingestion_approved": False,
        "sources": [{
            "source_id": "scaling-fixture", "version": "v1", "locator": "Scaling Fixture",
            "format": "markdown", "path": document.name, "sha256": sha256(raw),
            "classification": "synthetic", "approval": "approved", "roles": ["PM"],
            "applicability": "CURRENT", "effective_at": "2026-01-01T00:00:00Z",
        }],
    }).encode()
    manifest = directory / f"manifest-{size}.json"
    manifest.write_bytes(contents)
    return load_catalog(manifest, directory, sha256(contents), demo=True)


async def measure(directory: Path, size: int, samples: int) -> dict:
    index = SQLiteKnowledgeIndex(directory / f"scaling-{size}.sqlite")
    catalog = generated_catalog(directory, size)
    started = perf_counter_ns()
    await index.rebuild(catalog)
    ingest_ms = (perf_counter_ns() - started) / 1_000_000
    retriever = SQLiteRetriever(index)
    status = index.status()
    cold_query = demo_query("ITEM_00000")
    started = perf_counter_ns()
    first = await retriever.retrieve(cold_query)
    cold_ms = (perf_counter_ns() - started) / 1_000_000
    if not first or "ITEM_00000" not in first[0].text:
        raise ValueError("unexpected cold exact-code result")
    for number in range(5):
        await retriever.retrieve(demo_query(f"ITEM_{number:05d}"))
    timings = []
    correct = 0
    for number in range(samples):
        term = f"ITEM_{(number * 131) % size:05d}"
        query = demo_query(term)
        started = perf_counter_ns()
        evidence = await retriever.retrieve(query)
        timings.append((perf_counter_ns() - started) / 1_000_000)
        correct += int(bool(evidence) and term in evidence[0].text)
    return {
        "chunks": status.indexed_chunks, "db_bytes": status.size_bytes,
        "backend": status.keyword_backend, "samples": samples, "first_hit_correct": correct,
        "ingest_ms": round(ingest_ms, 2), "p50_ms": round(statistics.median(timings), 2),
        "p95_ms": round(sorted(timings)[math.ceil(0.95 * samples) - 1], 2),
        "cold_ms": round(cold_ms, 2),
    }


async def service_corpus(directory: Path, samples: int) -> dict:
    index = SQLiteKnowledgeIndex(directory / "service-demo.sqlite")
    catalog = load_demo_catalog(ROOT)
    await index.rebuild(catalog)
    status = index.status(catalog.digest)
    retriever = SQLiteRetriever(index, expected_catalog_digest=catalog.digest)
    requests = (
        ("Hướng dẫn vận hành dự án", Role.PM, "demo.guide.pm"),
        ("Hướng dẫn vận hành dự án", Role.SUP, "demo.guide.sup"),
        ("Độ phủ là gì?", Role.PM, "demo.policy.coverage"),
        ("Do phu", Role.SUP, "demo.policy.coverage"),
    )
    timings = []
    for turn in range(samples + 1):
        phrase, role, source = requests[turn % len(requests)]
        query = demo_query(phrase, role=role, project="demo-project")
        started = perf_counter_ns()
        evidence = await retriever.retrieve_result(query)
        timings.append((perf_counter_ns() - started) / 1_000_000)
        if evidence.status != "found" or not evidence.evidence or evidence.evidence[0].source.source_id != source:
            raise ValueError("unexpected service corpus result")
    cold, *warm = timings
    return {
        "sources": status.approved_sources, "chunks": status.indexed_chunks,
        "db_bytes": status.size_bytes, "backend": status.keyword_backend, "samples": samples,
        "cold_ms": round(cold, 2), "p50_ms": round(statistics.median(warm), 2),
        "p95_ms": round(sorted(warm)[math.ceil(0.95 * samples) - 1], 2),
    }


async def run(directory: Path, samples: int) -> dict:
    return {
        "demo": True, "embedding": "disabled", "sqlite": sqlite3.sqlite_version,
        "platform": platform.system(), "architecture": platform.machine(),
        "logical_cpu_count": os.cpu_count(), "concurrency": 1,
        "service_corpus": await service_corpus(directory, samples),
        "quality": await quality(directory),
        "scaling": [await measure(directory, size, samples) for size in (100, 1000, 10000)],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.samples <= 1000:
        parser.error("--samples must be between 1 and 1000")
    scratch = ROOT / ".cache"
    scratch.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="knowledge-bench-", dir=scratch) as temp:
        print(json.dumps(asyncio.run(run(Path(temp), args.samples)), indent=2))
