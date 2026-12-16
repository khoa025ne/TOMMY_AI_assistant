"""Keep citeable document units intact under the evidence wire limits."""

import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from tommy.contracts.common import SourceCitation, SourceKind

from .catalog import CatalogError, SourceAsset, parse_document, sha256

DEFAULT_TARGET_CHARS = 2000
MAX_CHUNK_CHARS = 4000
MAX_INDEX_CHUNKS = 25_000
MAX_INDEX_CHARS = 32_000_000
CHUNK_POLICY_VERSION = "3"
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
TABLE_RULE = re.compile(r":?-{3,}:?")
CONDITION = re.compile(
    r"^(?:[>\-*+ ]*)(?:ngoại lệ|điều kiện|nếu|trừ khi|chỉ khi|unless|except|if|conditions?)\b",
    re.IGNORECASE,
)
WORKFLOW = re.compile(r"quy trình|luồng|bước|chuyển trạng thái|workflow|transition", re.IGNORECASE)
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
TOKEN = re.compile(r"[^\W_]+(?:_[^\W_]+)*")
OPENAPI_PATH = re.compile(r"/(?!/)[^?#\\\s\x00-\x1f\x7f]*")


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    source: SourceCitation
    text: str
    content_hash: str
    headings: tuple[str, ...]
    workflow_tags: tuple[str, ...]


@dataclass(slots=True)
class ChunkBudget:
    chunks_left: int = MAX_INDEX_CHUNKS
    chars_left: int = MAX_INDEX_CHARS

    def reserve(self, length: int) -> None:
        self.chunks_left -= 1
        self.chars_left -= length
        if min(self.chunks_left, self.chars_left) < 0:
            raise CatalogError("corpus exceeds chunk budget")


@dataclass(frozen=True, slots=True)
class _Unit:
    locator: str
    text: str
    headings: tuple[str, ...] = ()


def tokenize(text: str) -> list[str]:
    return TOKEN.findall(unicodedata.normalize("NFC", text))


def fold(text: str) -> str:
    lower = text.casefold().replace("đ", "d")
    return "".join(
        char for char in unicodedata.normalize("NFD", lower)
        if unicodedata.category(char) != "Mn"
    )


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _is_table_rule(line: str) -> bool:
    cells = _table_cells(line)
    return len(cells) > 1 and all(TABLE_RULE.fullmatch(cell) for cell in cells)


def _table_conditions(
    lines: list[tuple[int, str]], cursor: int,
) -> tuple[int, str]:
    conditions = []
    while cursor < len(lines):
        start = cursor
        while start < len(lines) and not lines[start][1].strip():
            start += 1
        if start == len(lines) or not CONDITION.match(lines[start][1]):
            break
        cursor = start
        while cursor < len(lines) and lines[cursor][1].strip():
            cursor += 1
        conditions.append("\n".join(line for _, line in lines[start:cursor]))
    return cursor, "\n\n".join(conditions)


def _section_units(
    lines: list[tuple[int, str]], headings: tuple[str, ...], target: int
) -> Iterator[_Unit]:
    paragraphs: list[tuple[int, str]] = []
    current: list[str] = []
    start = 0
    cursor = 0
    fence: str | None = None

    def flush() -> None:
        if current:
            paragraph = "\n".join(current).strip()
            if paragraphs and CONDITION.match(paragraph):
                previous_start, previous = paragraphs[-1]
                paragraphs[-1] = (previous_start, previous + "\n\n" + paragraph)
            elif paragraph:
                paragraphs.append((start, paragraph))
            current.clear()

    def pack() -> Iterator[_Unit]:
        if not paragraphs:
            return
        first, text = paragraphs[0]
        for number, paragraph in paragraphs[1:]:
            if len(text) + len(paragraph) + 2 > target and not any(
                WORKFLOW.search(heading) for heading in headings
            ):
                yield _Unit(f"L{first}", text, headings)
                first, text = number, paragraph
            else:
                text += "\n\n" + paragraph
        yield _Unit(f"L{first}", text, headings)
        paragraphs.clear()

    while cursor < len(lines):
        number, line = lines[cursor]
        marker = FENCE.match(line)
        if fence or marker:
            if not current:
                start = number
            current.append(line)
            if marker:
                tag = marker.group(1)
                if fence is None:
                    fence = tag
                elif tag.startswith(fence) and not line[marker.end():].strip():
                    fence = None
            cursor += 1
            continue
        if _is_table_rule(line):
            raise CatalogError("Markdown table header is missing")
        if cursor + 1 < len(lines) and _is_table_rule(lines[cursor + 1][1]):
            header = _table_cells(line)
            rule = lines[cursor + 1][1]
            if len(header) != len(_table_cells(rule)) or not all(header):
                raise CatalogError("Markdown table header is invalid")
            flush()
            yield from pack()
            cursor += 2
            rows = []
            while cursor < len(lines) and "|" in lines[cursor][1]:
                row_number, row = lines[cursor]
                if len(_table_cells(row)) != len(header):
                    raise CatalogError("Markdown table row does not match header")
                rows.append((row_number, row))
                cursor += 1
            cursor, conditions = _table_conditions(lines, cursor)
            for row_number, row in rows:
                table = "\n".join((line, rule, row))
                text = f"{table}\n\n{conditions}" if conditions else table
                yield _Unit(f"L{row_number}", text, headings)
            continue
        if line.strip():
            if not current:
                start = number
            current.append(line)
        else:
            flush()
        cursor += 1
    flush()
    yield from pack()


def _markdown_units(text: str, target: int) -> Iterator[_Unit]:
    stack: list[tuple[int, str]] = []
    lines: list[tuple[int, str]] = []
    fence: str | None = None
    condition_section = False
    for number, line in enumerate(text.splitlines(), 1):
        marker = FENCE.match(line)
        if marker:
            tag = marker.group(1)
            if fence is None:
                fence = tag
            elif tag.startswith(fence) and not line[marker.end():].strip():
                fence = None
            lines.append((number, line))
            continue
        match = HEADING.match(line) if fence is None else None
        if match:
            rank, title = len(match.group(1)), match.group(2)
            if stack and rank > stack[-1][0] and CONDITION.match(title):
                lines.extend(((number, ""), (number, title)))
                condition_section = True
                continue
            yield from _section_units(lines, tuple(title for _, title in stack), target)
            while stack and stack[-1][0] >= rank:
                stack.pop()
            stack.append((rank, title))
            lines = []
            condition_section = False
        elif not condition_section or line.strip():
            lines.append((number, line))
    if fence is not None:
        raise CatalogError("Markdown code fence is unclosed")
    yield from _section_units(lines, tuple(title for _, title in stack), target)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(", ", ": "))


def _operations(data: Any) -> Iterator[_Unit]:
    if not isinstance(data, dict) or "openapi" not in data or not isinstance(data.get("paths"), dict):
        raise CatalogError("invalid OpenAPI document")
    for path, item in sorted(data["paths"].items(), key=lambda pair: str(pair[0])):
        if not isinstance(path, str) or not OPENAPI_PATH.fullmatch(path) or not isinstance(item, dict):
            raise CatalogError("invalid OpenAPI path")
        if "$ref" in item:
            raise CatalogError("OpenAPI path reference requires a sanitized operation export")
        for method in sorted(METHODS.intersection(item)):
            operation = item[method]
            if not isinstance(operation, dict):
                raise CatalogError("invalid OpenAPI operation")
            payload = dict(operation)
            payload.setdefault("security", data.get("security", []))
            if "parameters" in item:
                payload["pathParameters"] = item["parameters"]
            title = f"{method.upper()} {path}"
            yield _Unit(title, _json(payload), (title,))


def _structured(data: Any) -> Iterator[_Unit]:
    if isinstance(data, list):
        for index, item in enumerate(data):
            yield _Unit(f"/{index}", _json(item))
    else:
        if isinstance(data, dict):
            collections = [key for key in ("steps", "transitions") if isinstance(data.get(key), list)]
            if collections:
                context = {key: value for key, value in data.items() if key not in collections}
                for key in collections:
                    for index, item in enumerate(data[key]):
                        yield _Unit(f"/{key}/{index}", _json({**context, key: [item]}))
                return
        yield _Unit("root", _json(data))


def _locator(base: str, suffix: str) -> str:
    label = f"{base} [{suffix}]"
    if len(label) <= 160:
        return label
    return f"{label[:143]}~{sha256(label.encode())[:16]}"


def chunk_source(
    asset: SourceAsset, target_chars: int = DEFAULT_TARGET_CHARS, *, budget: ChunkBudget | None = None,
) -> tuple[Chunk, ...]:
    if not 1 <= target_chars <= MAX_CHUNK_CHARS:
        raise CatalogError("invalid chunk target")
    spec = asset.spec
    data = parse_document(asset.content, spec.format)
    if spec.format == "markdown":
        units = _markdown_units(data, target_chars)
    elif spec.format == "text":
        units = _section_units(list(enumerate(data.splitlines(), 1)), (), target_chars)
    elif spec.format.startswith("openapi-"):
        units = _operations(data)
    else:
        units = _structured(data)
    chunks = []
    seen: set[str] = set()
    budget = budget if budget is not None else ChunkBudget()
    for unit in units:
        text = "\n".join((*unit.headings, unit.text))
        if len(text) > MAX_CHUNK_CHARS:
            raise CatalogError("document unit exceeds chunk limit")
        content_hash = sha256(text.encode())
        if content_hash in seen:
            continue
        budget.reserve(len(text))
        seen.add(content_hash)
        locator = _locator(spec.locator, unit.locator)
        chunk_id = sha256(_json([spec.source_id, spec.version, locator, content_hash]).encode())
        source = SourceCitation(
            source_id=spec.source_id,
            version=spec.version,
            locator=locator,
            kind=SourceKind.FIXTURE if spec.classification == "synthetic" else SourceKind.DOCUMENT,
            timestamp=spec.effective_at,
            applicability=spec.applicability,
        )
        chunks.append(Chunk(chunk_id, source, text, content_hash, unit.headings, spec.workflow_tags))
    if not chunks:
        raise CatalogError("approved document has no citeable units")
    return tuple(chunks)
