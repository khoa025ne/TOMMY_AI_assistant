import json
from datetime import UTC, datetime

from tommy.contracts.storage import TraceEvent, TraceEventKind, TraceMetadata
from tommy.core.telemetry.trace import benchmark_report, sanitize_event


def test_trace_redacted():
    fixture_secret = "SECRET-marker"
    event = TraceEvent(
        trace_id="a" * 32,
        kind=TraceEventKind.TOOL,
        timestamp=datetime(2026, 12, 16, tzinfo=UTC),
        duration_ms=2,
        status="error",
        metadata=TraceMetadata(
            reason_code=fixture_secret, capability_id="0901234567", item_count=1
        ),
    )
    safe = sanitize_event(event)
    assert safe is not None
    encoded_trace = safe.model_dump_json()
    assert fixture_secret not in encoded_trace
    assert "0901234567" not in encoded_trace
    assert safe.metadata.item_count == 1
    assert sanitize_event(event.model_copy(update={"trace_id": fixture_secret})) is None


def test_benchmark_fixture():
    report = benchmark_report([2.0, 1.0, 3.0, 5.0], cold_ms=8.0, attempts=0)
    assert report["sample_count"] > 0 and report["model"] == "NOT_RUN"
    assert report["warm_p50_ms"] == 2.0 and report["warm_p95_ms"] == 5.0
    assert report["cold_ms"] == 8.0
    assert json.dumps(report)
