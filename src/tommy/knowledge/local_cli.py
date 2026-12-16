"""Local operator commands. Search uses a synthetic demo actor only."""

import argparse
import asyncio
import json
import sqlite3
import sys
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tommy.contracts.common import ActorContext, Applicability, Role, Scope, VerifiedContext
from tommy.contracts.model import RetrievalQuery

from .catalog import CatalogError, load_catalog, parse_document, sha256
from .chunking import ChunkBudget, chunk_source
from .embedding import EmbeddingError, FixtureEmbedding
from .index import IndexError, SQLiteKnowledgeIndex
from .retrieval import SQLiteRetriever

DEFAULT_MANIFEST_SHA256 = "a8a6c1d7b966e78e9d64b08fd162d90af24ddbecd1ae315a25498958418aef77"
DEMO_MANIFEST_SHA256 = "e7b3b25a6c3b917f0342644018f07dca875f29dc2653f518058946fa74e32601"
SETUP_SHA256 = "b7d167554fda044e4c078138c32a4557fb69322ddd8ce70f24f3890456a96e7e"
DEMO_PROJECTS = ("project-demo", "project-other")


def _setup_status(root: Path) -> dict[str, Any]:
    path = root / "docs/blueprint/source-manifest.json"
    if not path.is_file():
        return {"status": "unavailable"}
    with path.open("rb") as stream:
        data = stream.read(1_000_001)
    if sha256(data) != SETUP_SHA256:
        return {"status": "unverified"}
    manifest = parse_document(data, "json")
    counts = Counter(source["approval"] for source in manifest["sources"])
    states = Counter(source["status"] for source in manifest["sources"])
    return {
        "status": "verified_snapshot",
        "runtime_ingestion_approved": manifest["runtime_ingestion_approved"],
        "research_only": counts["research_only"],
        "applicability_counts": dict(states),
        "missing": [item["source_id"] for item in manifest["missing"]],
    }


def demo_query(
    text: str, *, role: Role = Role.PM, project: str | None = None, proposed: bool = False,
    versions: tuple[str, ...] = (), limit: int = 5,
) -> RetrievalQuery:
    return RetrievalQuery(
        text=text,
        context=VerifiedContext(
            actor=ActorContext(
                actor_id="actor-demo", display_name="DEMO CLI", role=role,
                permitted_project_ids=DEMO_PROJECTS, session_id="session-demo", demo=True,
            ),
            scope=Scope(conversation_id="conversation-demo", project_id=project, revision=1),
            verified_at=datetime.now(UTC),
        ),
        applicability=Applicability.PROPOSED if proposed else Applicability.CURRENT,
        versions=versions,
        limit=limit,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Tommy local knowledge tools")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "ingest", "rebuild", "search", "status"):
        command = commands.add_parser(name)
        command.add_argument("--db", type=Path)
        command.add_argument("--manifest", type=Path)
        command.add_argument("--manifest-sha256", help="Trusted approval digest")
        command.add_argument("--demo", action="store_true", help="Use isolated synthetic fixture scope")
        if name in {"ingest", "rebuild"}:
            command.add_argument("--apply", action="store_true", help="Write the local index")
        if name in {"ingest", "rebuild", "search"}:
            command.add_argument("--fixture-vectors", action="store_true", help="DEMO algorithm test")
        if name == "search":
            command.add_argument("query")
            command.add_argument("--role", choices=list(Role), default=Role.PM, type=Role)
            command.add_argument("--project", choices=DEMO_PROJECTS)
            command.add_argument("--proposed", action="store_true")
            command.add_argument("--version", action="append", default=[])
            command.add_argument("--limit", type=int, default=5)
    return parser


async def _run(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    if args.manifest is not None:
        manifest = args.manifest
        expected = args.manifest_sha256
    elif args.demo:
        manifest = root / "tests/knowledge/fixtures/manifest.json"
        expected = DEMO_MANIFEST_SHA256
    else:
        manifest = root / "knowledge/manifest.json"
        expected = DEFAULT_MANIFEST_SHA256
    db = args.db or root / ".cache" / ("knowledge-demo.sqlite" if args.demo else "knowledge.sqlite")
    index = SQLiteKnowledgeIndex(db)
    if args.command == "status":
        return asdict(index.status(expected))
    embedding = FixtureEmbedding() if getattr(args, "fixture_vectors", False) else None
    if args.command == "search":
        retriever = SQLiteRetriever(index, expected_catalog_digest=expected, embedding=embedding)
        query = demo_query(
            args.query, role=args.role, project=args.project, proposed=args.proposed,
            versions=tuple(args.version), limit=args.limit,
        )
        result = await retriever.search(query)
        return {
            "demo": True, "status": result.status, "keyword_backend": result.keyword_backend,
            "fixture_vectors_used": result.fixture_vectors_used,
            "evidence": [value.model_dump(mode="json") for value in result.evidence],
        }
    catalog = load_catalog(manifest, manifest.parent, expected, demo=args.demo)
    if args.command == "audit" or not args.apply:
        budget = ChunkBudget()
        return {
            "demo": args.demo, "dry_run": True, "catalog_digest": catalog.digest,
            "approved_sources": len(catalog.assets), "excluded_sources": catalog.excluded,
            "mixed_versions": catalog.mixed_versions,
            "index": asdict(index.status(expected)),
            "setup": _setup_status(root),
            "sources": [
                {"source_id": asset.spec.source_id, "version": asset.spec.version,
                 "sha256": asset.spec.sha256, "applicability": asset.spec.applicability,
                 "chunks": len(chunk_source(asset, budget=budget))}
                for asset in catalog.assets
            ],
        }
    if args.db is None:
        db.parent.mkdir(exist_ok=True)
    rebuilt = await index.rebuild(catalog, embedding=embedding, force=args.command == "rebuild")
    return {"demo": args.demo, "dry_run": False, **asdict(rebuilt)}


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if bool(args.manifest) != bool(args.manifest_sha256):
        parser.error("--manifest and --manifest-sha256 must be supplied together")
    if (args.command == "search" or getattr(args, "fixture_vectors", False)) and not args.demo:
        parser.error("CLI search or fixture vectors requires --demo")
    root = root if root is not None else Path(__file__).resolve().parents[3]
    try:
        result = asyncio.run(_run(args, root))
    except (CatalogError, IndexError, EmbeddingError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError):
        print("Local knowledge command failed", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
