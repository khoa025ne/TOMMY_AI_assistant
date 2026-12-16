"""Read a hash-pinned approval catalog and bounded, local document bytes."""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Self

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator
from yaml.events import AliasEvent
from yaml.nodes import MappingNode

from tommy.contracts.common import (
    Applicability,
    EntityRef,
    Identifier,
    Label,
    Role,
    SourceIdentifier,
    UTCDateTime,
    WireModel,
)

MAX_SOURCE_BYTES = 2_000_000
MAX_CATALOG_BYTES = 1_000_000
MAX_CORPUS_BYTES = 32_000_000
MAX_PARSE_DEPTH = 40
MAX_PARSE_NODES = 100_000
SHA256 = re.compile(r"[0-9a-f]{64}")
SAFE_PATH_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
PUBLIC_LOCATOR = re.compile(r"(?i)(?:[a-z]:[/\\]|[a-z]+://|\\\\|^[/\\]|[\x00-\x1f])")
FORMAT_SUFFIXES = {
    "markdown": {".md", ".markdown"},
    "text": {".txt"},
    "yaml": {".yaml", ".yml"},
    "json": {".json"},
    "openapi-yaml": {".yaml", ".yml"},
    "openapi-json": {".json"},
}
DENIED_PARTS = {
    "raw", "credential", "credentials", "secret", "secrets", "private",
    "log", "logs", "dump", "dumps", "node_modules", "bin", "obj", "dist", "build",
    "git", "env", "aws", "ssh", "codex", "agents", "venv", "next",
}
DocumentFormat = Literal["markdown", "text", "yaml", "json", "openapi-yaml", "openapi-json"]


class CatalogError(ValueError):
    """Sanitized intake failure. Source paths and payloads stay local."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SourceSpec(WireModel):
    source_id: SourceIdentifier
    version: Identifier
    locator: Label
    format: DocumentFormat
    path: str = Field(strict=True, min_length=1, max_length=400)
    sha256: str = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    classification: Literal["synthetic", "internal", "restricted"]
    approval: Literal["approved", "research_only", "withdrawn"]
    roles: tuple[Role, ...] = Field(min_length=1, max_length=2)
    project_ids: tuple[Identifier, ...] = Field(default=(), max_length=1000)
    actor_ids: tuple[Identifier, ...] = Field(default=(), max_length=1000)
    entities: tuple[EntityRef, ...] = Field(default=(), max_length=1000)
    workflow_tags: tuple[Identifier, ...] = Field(default=(), max_length=20)
    applicability: Applicability
    effective_at: UTCDateTime
    expires_at: UTCDateTime | None = None
    conflict_group: Identifier | None = None
    conflict_variant: Identifier | None = None

    @field_validator("locator")
    @classmethod
    def public_locator(cls, value: str) -> str:
        if PUBLIC_LOCATOR.search(value) or ".." in PurePosixPath(value).parts:
            raise ValueError("locator must be a logical reference")
        return value

    @model_validator(mode="after")
    def check_policy(self) -> Self:
        if self.classification == "restricted" or self.entities:
            if not self.project_ids:
                raise ValueError("restricted metadata requires project scope")
        if self.expires_at is not None and self.expires_at <= self.effective_at:
            raise ValueError("expiry must follow effective date")
        if (self.conflict_group is None) != (self.conflict_variant is None):
            raise ValueError("conflict group and variant must be supplied together")
        return self

    @property
    def key(self) -> str:
        return sha256(self.model_dump_json().encode())


class Manifest(WireModel):
    schema_version: Literal[1]
    runtime_ingestion_approved: bool = Field(strict=True)
    sources: tuple[SourceSpec, ...] = Field(max_length=1000)


@dataclass(frozen=True, slots=True)
class SourceAsset:
    spec: SourceSpec
    content: bytes


@dataclass(frozen=True, slots=True)
class Catalog:
    assets: tuple[SourceAsset, ...]
    digest: str
    demo: bool
    excluded: int
    mixed_versions: tuple[str, ...]
    runtime_ingestion_approved: bool = False


class BoundedSafeLoader(yaml.SafeLoader):
    def __init__(self, stream: str):
        super().__init__(stream)
        self.depth = 0
        self.nodes = 0

    def compose_node(self, parent: Any, index: Any) -> Any:
        self.nodes += 1
        if self.depth >= MAX_PARSE_DEPTH or self.nodes > MAX_PARSE_NODES:
            raise CatalogError("document exceeds parse limits")
        if self.check_event(AliasEvent):
            raise CatalogError("YAML aliases are unsupported")
        self.depth += 1
        try:
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        if any(not isinstance(key, (str, int)) or isinstance(key, bool) for key in keys):
            raise CatalogError("unsupported YAML key")
        if len(keys) != len(set(keys)):
            raise CatalogError("duplicate YAML key")
        return super().construct_mapping(node, deep=deep)


# Retain labels like ON/OFF and RFC 3339 strings instead of YAML 1.1 coercions.
BoundedSafeLoader.yaml_implicit_resolvers = {
    char: [
        (tag, pattern) for tag, pattern in resolvers
        if tag not in {"tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool"}
    ]
    for char, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
BoundedSafeLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(true|false)$", re.IGNORECASE), list("tTfF"),
)


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise CatalogError("duplicate JSON key")
    return result


def _validate_tree(data: object) -> None:
    pending = [(data, 1)]
    nodes = 0
    while pending:
        value, depth = pending.pop()
        nodes += 1
        if depth > MAX_PARSE_DEPTH or nodes > MAX_PARSE_NODES:
            raise CatalogError("document exceeds parse limits")
        if isinstance(value, dict):
            if len({str(key) for key in value}) != len(value):
                raise CatalogError("duplicate structured key")
            pending.extend((key, depth + 1) for key in value)
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
        elif isinstance(value, float) and not math.isfinite(value):
            raise CatalogError("non-finite value")
        elif isinstance(value, str):
            value.encode("utf-8", errors="strict")
        elif not isinstance(value, (str, int, float, bool, type(None))):
            raise CatalogError("unsupported structured value")


def parse_document(raw: bytes, format: DocumentFormat) -> Any:
    if not 0 < len(raw) <= MAX_SOURCE_BYTES:
        raise CatalogError("document is empty or exceeds byte limit")
    try:
        source = raw.decode("utf-8-sig")
        if "\x00" in source:
            raise CatalogError("binary document is unsupported")
        if format in {"markdown", "text"}:
            return source
        if format in {"json", "openapi-json"}:
            data = json.loads(source, object_pairs_hook=_json_object)
        else:
            data = yaml.load(source, Loader=BoundedSafeLoader)
        _validate_tree(data)
        return data
    except CatalogError:
        raise
    except (UnicodeError, ValueError, yaml.YAMLError, RecursionError):
        raise CatalogError("invalid or unsafe document") from None


def _read_bounded(path: Path, limit: int) -> bytes:
    try:
        if not path.is_file():
            raise CatalogError("approved file is missing or is not a regular file")
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    except OSError:
        raise CatalogError("approved file is unreadable") from None
    if len(raw) > limit:
        raise CatalogError("approved file exceeds byte limit")
    return raw


def _denied_part(name: str) -> bool:
    return name.casefold().lstrip(".").split(".", 1)[0] in DENIED_PARTS


def is_safe_local_path(path: Path) -> bool:
    absolute = path.absolute()
    if not absolute.is_absolute() or absolute.anchor.startswith(("\\\\", "//")):
        return False
    parts = absolute.parts[1:]
    if any(
        part in {".", ".."} or _denied_part(part) or ":" in part or part.endswith((" ", "."))
        for part in parts
    ):
        return False
    current = Path(absolute.anchor)
    for part in parts:
        current /= part
        if current.is_symlink() or current.is_junction() or current.is_reserved():
            return False
    return True


def _source_path(root: Path, spec: SourceSpec) -> Path:
    parts = spec.path.split("/")
    if any(
        not SAFE_PATH_PART.fullmatch(part) or part.endswith(".")
        or _denied_part(part)
        for part in parts
    ):
        raise CatalogError("unsafe source path")
    path = root
    for part in parts:
        path /= part
        if path.is_symlink() or path.is_junction() or path.is_reserved():
            raise CatalogError("unsafe source path")
    if path.suffix.lower() not in FORMAT_SUFFIXES[spec.format]:
        raise CatalogError("unsupported source format or extension")
    if not path.resolve().is_relative_to(root):
        raise CatalogError("source is outside approved root")
    return path


def load_catalog(path: Path, root: Path, expected_sha256: str, *, demo: bool = False) -> Catalog:
    """expected_sha256 and root must be supplied by the trusted catalog operator."""
    if (
        path.suffix.lower() != ".json"
        or not is_safe_local_path(path)
        or not is_safe_local_path(root)
    ):
        raise CatalogError("unsafe catalog path")
    raw = _read_bounded(path, MAX_CATALOG_BYTES)
    actual = sha256(raw)
    if not SHA256.fullmatch(expected_sha256) or actual != expected_sha256:
        raise CatalogError("catalog hash mismatch")
    try:
        manifest = Manifest.model_validate(parse_document(raw, "json"))
    except ValidationError:
        raise CatalogError("invalid catalog metadata") from None
    root = root.resolve()
    assets = []
    source_versions: dict[str, set[str]] = {}
    size = 0
    for spec in sorted(manifest.sources, key=lambda item: (item.source_id, item.version)):
        if (
            spec.approval != "approved"
            or spec.applicability == Applicability.UNKNOWN
            or demo != (spec.classification == "synthetic")
            or (not demo and not manifest.runtime_ingestion_approved)
        ):
            continue
        versions = source_versions.setdefault(spec.source_id, set())
        if spec.version in versions:
            raise CatalogError("duplicate source version")
        versions.add(spec.version)
        content = _read_bounded(_source_path(root, spec), MAX_SOURCE_BYTES)
        if sha256(content) != spec.sha256:
            raise CatalogError("source hash mismatch")
        size += len(content)
        if size > MAX_CORPUS_BYTES:
            raise CatalogError("corpus exceeds byte limit")
        assets.append(SourceAsset(spec, content))
    mixed = tuple(source_id for source_id, versions in source_versions.items() if len(versions) > 1)
    return Catalog(
        tuple(assets), actual, demo, len(manifest.sources) - len(assets), mixed,
        runtime_ingestion_approved=manifest.runtime_ingestion_approved,
    )
