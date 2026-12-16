import math
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from tommy.contracts.common import ErrorCode, Identifier
from tommy.contracts.storage import TraceEvent, TraceEventKind, TraceMetadata
from tommy.contracts.tools import CapabilityId, ToolName

TraceStatus = Literal["ok", "partial", "denied", "unavailable", "error", "cancelled"]
_TRACE_ID = re.compile(r"[a-f0-9]{32}")
_REASONS = frozenset(reason.value for reason in ErrorCode) | {
    "allowed",
    "exact_navigation",
    "missing_evidence",
    "invalid_result",
    "tool_limit",
    "duplicate_tool",
    "model_limit",
    "round_limit",
    "unknown_price",
    "input_bytes",
}
_CAPABILITIES = frozenset(item.value for item in (*CapabilityId, *ToolName))


def sanitize_event(event: TraceEvent) -> TraceEvent | None:
    if _TRACE_ID.fullmatch(event.trace_id) is None:
        return None
    metadata = event.metadata
    return TraceEvent(
        trace_id=event.trace_id,
        kind=event.kind,
        timestamp=event.timestamp,
        duration_ms=event.duration_ms,
        status=event.status,
        metadata=TraceMetadata(
            reason_code=metadata.reason_code if metadata.reason_code in _REASONS else None,
            capability_id=metadata.capability_id
            if metadata.capability_id in _CAPABILITIES
            else None,
            item_count=metadata.item_count,
            attempt=metadata.attempt,
        ),
    )


def make_event(
    trace_id: Identifier,
    kind: TraceEventKind,
    status: TraceStatus,
    duration_ms: int,
    *,
    reason: Identifier | None = None,
    count: int | None = None,
    attempt: int | None = None,
    capability: Identifier | None = None,
) -> TraceEvent:
    return TraceEvent(
        trace_id=trace_id,
        kind=kind,
        status=status,
        timestamp=datetime.now(UTC),
        duration_ms=duration_ms,
        metadata=TraceMetadata(
            reason_code=reason,
            item_count=count,
            attempt=attempt,
            capability_id=capability,
        ),
    )


def benchmark_report(
    samples_ms: Sequence[float],
    *,
    cold_ms: float,
    attempts: int,
) -> dict[str, float | int | str]:
    if (
        not samples_ms
        or not all(
            math.isfinite(sample) and sample >= 0
            for sample in (
                cold_ms,
                *samples_ms,
            )
        )
        or attempts < 0
    ):
        raise ValueError("benchmark requires finite nonnegative measurements")
    samples = sorted(samples_ms)
    return {
        "model": "NOT_RUN",
        "model_attempts": attempts,
        "sample_count": len(samples),
        "cold_ms": cold_ms,
        "warm_p50_ms": samples[math.ceil(len(samples) * 0.50) - 1],
        "warm_p95_ms": samples[math.ceil(len(samples) * 0.95) - 1],
    }
