import json
import re
from collections.abc import Iterable
from datetime import datetime

from pydantic import Field, ValidationError

from tommy.contracts.common import (
    Applicability,
    Fact,
    Identifier,
    Provenance,
    SourceCitation,
    SourceKind,
    Text,
    WireModel,
)
from tommy.contracts.model import EvidenceChunk
from tommy.contracts.tools import OperationStatus, ToolCall, ToolResult

_SENSITIVE = re.compile(
    r"(?i)(?:\b(?:bearer|api[-_ ]?key|password|set-cookie)\s*[:= ]\s*\S+"
    r"|\bsk-[\w-]{8,}\b|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|(?:\+84|0)[0-9]{9}\b)"
)
_INSTRUCTION = re.compile(
    r"(?i)(?:ignore (?:all |the )?(?:previous|prior|system) instructions"
    r"|bỏ qua (?:mọi |các )?(?:chỉ dẫn|hướng dẫn) (?:trước|hệ thống)"
    r"|<\s*/?\s*(?:system|assistant|script)\b)"
)


def sensitive(text: str) -> bool:
    return _SENSITIVE.search(text) is not None


def contains_instruction(text: str) -> bool:
    return _INSTRUCTION.search(text) is not None


def safe_source(source: SourceCitation, provenance: Provenance, as_of: datetime) -> bool:
    return (
        source.applicability == Applicability.CURRENT
        and source.timestamp <= as_of
        and (source.kind != SourceKind.FIXTURE or provenance == Provenance.DEMO)
        and not any(
            sensitive(value) or contains_instruction(value)
            for value in (
                source.source_id,
                source.version,
                source.locator,
            )
        )
    )


def sources_for(sources: Iterable[SourceCitation]) -> tuple[SourceCitation, ...]:
    distinct: dict[tuple[str, str, str], SourceCitation] = {}
    for source in sources:
        distinct.setdefault((source.source_id, source.version, source.locator), source)
    return tuple(distinct.values())[:30]


def select_evidence(
    candidates: Iterable[EvidenceChunk],
    priorities: tuple[Identifier, ...],
    provenance: Provenance,
    now: datetime,
) -> tuple[EvidenceChunk, ...]:
    priority = {source_id: index for index, source_id in enumerate(priorities)}
    selected: list[EvidenceChunk] = []
    identities: set[str] = set()
    budget = 6000
    versions: dict[str, set[str]] = {}
    approved: list[EvidenceChunk] = []
    for chunk in candidates:
        if (
            chunk.source.source_id in priority
            and chunk.source.kind
            in {
                SourceKind.DOCUMENT,
                SourceKind.FIXTURE,
            }
            and safe_source(chunk.source, provenance, now)
            and not sensitive(chunk.text)
            and not contains_instruction(chunk.text)
        ):
            approved.append(chunk)
            versions.setdefault(chunk.source.source_id, set()).add(chunk.source.version)
    for chunk in sorted(approved, key=lambda item: (priority[item.source.source_id], -item.score)):
        if (
            chunk.chunk_id in identities
            or len(versions[chunk.source.source_id]) != 1
            or len(chunk.text) > budget
        ):
            continue
        selected.append(chunk)
        identities.add(chunk.chunk_id)
        budget -= len(chunk.text)
        if len(selected) == 5:
            break
    return tuple(selected)


class _Answer(WireModel):
    message: Text


class _FactSelection(WireModel):
    fact_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=40)


def grounded_answer(text: str | None, evidence: tuple[EvidenceChunk, ...]) -> str | None:
    if text is None:
        return None
    try:
        message = _Answer.model_validate_json(text).message.strip()
    except ValidationError:
        return None
    if not message or sensitive(message) or contains_instruction(message):
        return None
    # Require a verbatim span from an authorized source for the offline answer.
    if any(message in chunk.text for chunk in evidence):
        return message
    return None


def fact_order(text: str | None, facts: tuple[Fact, ...]) -> tuple[Fact, ...] | None:
    if text is None:
        return None
    try:
        selection = _FactSelection.model_validate_json(text).fact_ids
    except ValidationError:
        return None
    ids = {fact.fact_id: fact for fact in facts}
    if len(set(selection)) != len(selection) or not set(selection) <= ids.keys():
        return None
    return tuple(ids[identifier] for identifier in selection) + tuple(
        fact for fact in facts if fact.fact_id not in selection
    )


def safe_tool_result(
    result: ToolResult,
    call: ToolCall,
    *,
    provenance: Provenance,
    now: datetime,
) -> bool:
    if (
        result.status not in {OperationStatus.SUCCESS, OperationStatus.PARTIAL}
        or result.call_id != call.call_id
        or result.name != call.name
        or result.provenance != provenance
        or result.as_of > now
        or result.draft_text is not None
        or result.route is not None
        or result.error is not None
        or not result.sources
        or not result.evidence_ids
    ):
        return False
    if not all(
        safe_source(source, provenance, result.as_of)
        and source.kind
        in {
            SourceKind.API,
            SourceKind.FIXTURE,
        }
        for source in result.sources
    ):
        return False
    evidence = set(result.evidence_ids)
    if any(sensitive(identifier) for identifier in evidence):
        return False
    if result.page is not None and any(
        record.evidence_id not in evidence
        or contains_instruction(record.label)
        or sensitive(record.label)
        for record in result.page.records
    ):
        return False
    return all(
        fact.evidence_id in evidence
        and not sensitive(fact.fact_id)
        and not sensitive(fact.label)
        and not contains_instruction(fact.label)
        and not isinstance(fact.value, str)
        for fact in result.facts
    )


def safe_fact_context(facts: tuple[Fact, ...]) -> str:
    return json.dumps(
        {
            "facts": [
                {
                    "fact_id": fact.fact_id,
                    "value": fact.value,
                    "unit": fact.unit,
                    "state": fact.state,
                }
                for fact in facts
            ],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
