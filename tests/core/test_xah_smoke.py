import asyncio
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from multiprocessing import get_context
from multiprocessing.queues import Queue
from pathlib import Path

import httpx
import pytest

from tommy.core.model import xah
from tommy.core.model.xah_smoke import main


@pytest.fixture
def terms() -> xah.VerifiedTerms:
    return xah.VerifiedTerms(
        max_call_vnd=Decimal("120.0001"),
        price_reference="price-test-v1",
        retention_reference="retention-test-v1",
        capability_reference="text-max-tokens-test-v1",
        valid_until=datetime.now(UTC) + timedelta(days=1),
    )


def _reply(*, model: str = xah.MODEL, usage: dict[str, int] | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [
                {"finish_reason": "stop", "message": {"role": "assistant", "content": "Chào"}}
            ],
            "usage": usage,
        },
    )


def test_fixed_endpoint_and_reservation_survive_restart(
    tmp_path: Path, terms: xah.VerifiedTerms
) -> None:
    requests = []
    db = tmp_path / "xah-smoke.db"

    def upstream(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "POST"
        assert str(request.url) == "https://api.xah.io/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer mock-credential"
        assert request.headers["accept-encoding"] == "identity"
        body = json.loads(request.content)
        assert body == {
            "model": "pandaka/deepseek-v4.1-flash-1017",
            "messages": [{"role": "user", "content": "Trả lời bằng một từ tiếng Việt: Chào."}],
            "max_tokens": 16,
            "stream": False,
        }
        # Separate connection sees the full charge hold before transport runs.
        assert xah.XahSmoke(db).prepare(terms).reason == "budget_exhausted"
        return _reply(usage={"prompt_tokens": 12, "completion_tokens": 3})

    first = xah.XahSmoke(db).prepare(terms)
    assert first.status == "dry_run_ready"
    assert first.remaining_vnd == Decimal("200")
    assert first.attempts == 0
    smoke = xah.XahSmoke(db, transport=httpx.MockTransport(upstream))
    result = _execute(smoke, terms, first.dry_run_id)
    assert result.status == "completed"
    assert result.attempts == 1
    assert result.estimated_vnd == Decimal("120.0001")
    assert result.remaining_vnd == Decimal("79.9999")
    assert result.reported_vnd is None
    assert (result.reported_input_tokens, result.reported_output_tokens) == (12, 3)
    assert _execute(smoke, terms, first.dry_run_id).reason == "dry_run_invalid"
    assert len(requests) == 1


def _execute(
    smoke: xah.XahSmoke, terms: xah.VerifiedTerms, dry_run_id: str | None
) -> xah.SmokeResult:
    return asyncio.run(
        smoke.execute(
            terms,
            enabled=True,
            consent=True,
            dry_run_id=dry_run_id,
            credential_resolver=lambda: "mock-credential",
        )
    )


@pytest.mark.parametrize(
    ("gate", "reason"),
    [
        ("disabled", "disabled"),
        ("consent", "consent_required"),
        ("price", "terms_unverified"),
        ("retention", "terms_unverified"),
        ("capabilities", "terms_unverified"),
        ("expiry", "terms_unverified"),
        ("fee", "terms_unverified"),
        ("missing_receipt", "dry_run_invalid"),
        ("changed_terms", "dry_run_invalid"),
        ("host", "unexpected_provider"),
        ("path", "unexpected_provider"),
        ("model", "unexpected_provider"),
        ("credential", "credential_missing"),
    ],
)
def test_gates_prevent_egress(
    tmp_path: Path, terms: xah.VerifiedTerms, gate: str, reason: str
) -> None:
    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("Outbound request crossed an execution gate")

    def credential() -> str | None:
        assert gate == "credential"
        return None

    db = tmp_path / "xah-smoke.db"
    prepared = xah.XahSmoke(db).prepare(terms)
    smoke = xah.XahSmoke(
        db,
        base_url={"host": "https://example.invalid/v1", "path": xah.BASE_URL + "/other"}.get(
            gate, xah.BASE_URL
        ),
        model="different-model" if gate == "model" else xah.MODEL,
        transport=httpx.MockTransport(forbidden),
    )
    variants = {
        "price": replace(terms, price_reference=""),
        "retention": replace(terms, retention_reference="UNKNOWN"),
        "capabilities": replace(terms, capability_reference=""),
        "expiry": replace(terms, valid_until=datetime.now(UTC) - timedelta(seconds=1)),
        "fee": replace(terms, max_call_vnd=Decimal("200.0001")),
        "changed_terms": replace(terms, max_call_vnd=Decimal("100")),
    }
    result = asyncio.run(
        smoke.execute(
            variants.get(gate, terms),
            enabled=gate != "disabled",
            consent=gate != "consent",
            dry_run_id=None if gate == "missing_receipt" else prepared.dry_run_id,
            credential_resolver=credential,
        )
    )
    assert result.status == "blocked"
    assert result.reason == reason
    assert result.attempts == 0


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (401, "upstream_authentication"),
        (403, "upstream_permission"),
        (429, "upstream_rate_limited"),
        (302, "upstream_redirect"),
        (500, "upstream_unavailable"),
        ("timeout", "upstream_timeout"),
        ("bad_json", "upstream_invalid_response"),
        ("tool", "upstream_invalid_response"),
        ("oversize", "upstream_oversize"),
        ("stream", "upstream_invalid_response"),
        ("wrong_model", "upstream_invalid_response"),
        ("encoding", "upstream_invalid_response"),
    ],
)
def test_upstream_failures_are_redacted_held_and_never_retried(
    tmp_path: Path, terms: xah.VerifiedTerms, failure: int | str, reason: str
) -> None:
    count = 0

    class LargeBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"a" * 8192
            yield b"b"
            pytest.fail("Response read continued after exceeding the size limit")

    def upstream(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        if isinstance(failure, int):
            return httpx.Response(
                failure,
                text="upstream-private-content",
                headers={"location": "https://example.invalid/redirect"},
            )
        if failure == "timeout":
            raise httpx.ReadTimeout("upstream-private-content", request=request)
        if failure == "wrong_model":
            return _reply(model="different-model")
        if failure == "oversize":
            return httpx.Response(200, stream=LargeBody())
        if failure == "stream":
            return httpx.Response(200, headers={"content-type": "text/event-stream"})
        if failure == "encoding":
            return httpx.Response(200, headers={"content-encoding": "gzip"})
        if failure == "tool":
            return httpx.Response(
                200,
                json={
                    "model": xah.MODEL,
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "id": "untrusted",
                                        "type": "function",
                                        "function": {"name": "delete", "arguments": "{}"},
                                    }
                                ],
                            },
                        }
                    ],
                },
            )
        return httpx.Response(200, content=b"upstream-private-content")

    smoke = xah.XahSmoke(tmp_path / "xah-smoke.db", transport=httpx.MockTransport(upstream))
    prepared = smoke.prepare(terms)
    result = _execute(smoke, terms, prepared.dry_run_id)
    assert result.status == "failed"
    assert result.reason == reason
    assert result.attempts == count == 1
    assert result.estimated_vnd == Decimal("120.0001")
    assert result.reported_input_tokens is result.reported_output_tokens is None
    assert result.reported_vnd is None
    assert "upstream-private-content" not in repr(result)
    assert smoke.prepare(terms).reason == "budget_exhausted"


def _run_in_worker(
    db: Path, terms: xah.VerifiedTerms, dry_run_id: str | None, output: Queue
) -> None:
    smoke = xah.XahSmoke(db, transport=httpx.MockTransport(lambda _: _reply()))
    output.put(_execute(smoke, terms, dry_run_id))


def test_concurrent_processes_share_cap_and_unknown_usage_is_null(
    tmp_path: Path, terms: xah.VerifiedTerms
) -> None:
    db = tmp_path / "xah-smoke.db"
    prepared = [xah.XahSmoke(db).prepare(terms) for _ in range(2)]
    assert all(item.status == "dry_run_ready" for item in prepared)

    context = get_context("spawn")
    output = context.Queue()
    workers = [
        context.Process(target=_run_in_worker, args=(db, terms, item.dry_run_id, output))
        for item in prepared
    ]
    try:
        for worker in workers:
            worker.start()
        results = [output.get(timeout=10) for _ in workers]
        for worker in workers:
            worker.join(timeout=10)
            assert worker.exitcode == 0
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=2)
        output.close()
    assert sorted(result.reason for result in results) == ["budget_exhausted", "ok"]
    assert sum(result.attempts for result in results) == 1
    assert all(result.reported_input_tokens is None for result in results)
    assert all(result.reported_vnd is None for result in results)


def test_interrupted_attempt_keeps_reservation_and_receipt_is_not_reusable(
    tmp_path: Path, terms: xah.VerifiedTerms
) -> None:
    def interrupt(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    db = tmp_path / "xah-smoke.db"
    smoke = xah.XahSmoke(db, transport=httpx.MockTransport(interrupt))
    first = smoke.prepare(terms)
    with pytest.raises(asyncio.CancelledError):
        _execute(smoke, terms, first.dry_run_id)
    restarted = xah.XahSmoke(db)
    assert restarted.prepare(terms).reason == "budget_exhausted"
    # No credential or transport may run for a consumed receipt.
    assert _execute(restarted, terms, first.dry_run_id).reason == "dry_run_invalid"


def test_unrelated_database_does_not_become_smoke_ledger(
    tmp_path: Path, terms: xah.VerifiedTerms
) -> None:
    db = tmp_path / "unrelated.db"
    connection = sqlite3.connect(db)
    try:
        connection.execute("CREATE TABLE ordinary_table (existing INTEGER)")
        connection.commit()
    finally:
        connection.close()
    before = db.read_bytes()
    assert xah.XahSmoke(db).prepare(terms).reason == "ledger_unavailable"
    assert db.read_bytes() == before


def test_default_cli_checks_no_credential_or_outbound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert main([]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reason"] == "terms_unverified"
    assert report["attempts"] == 0
    assert report["cap_vnd"] == "200"
    assert report["estimated_vnd"] is None
    assert report["reported_vnd"] is None
    assert not (tmp_path / "TommyAI" / "storage" / "xah-smoke.db").exists()
