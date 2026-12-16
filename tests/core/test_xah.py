import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from tommy.core.model import xah, xah_smoke


@pytest.fixture
def terms():
    return xah.VerifiedTerms(
        max_call_vnd=Decimal("99.9999"),
        price_reference="mock-price-v1",
        retention_reference="mock-retention-v1",
        capability_reference="mock-capability-v1",
        valid_until=datetime.now(UTC) + timedelta(minutes=5),
    )


async def execute(smoke, terms):
    prepared = smoke.prepare(terms)
    assert prepared.status == "dry_run_ready"
    return await smoke.execute(
        terms,
        enabled=True,
        consent=True,
        dry_run_id=prepared.dry_run_id,
        credential_resolver=lambda: "synthetic-fixture-key",
    )


def reply(message, **extra):
    return httpx.Response(
        200,
        json={"model": xah.MODEL, "choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", **message},
        }], **extra},
    )


def test_legacy_function_output_cannot_pass_text_only_gate(tmp_path, terms):
    def handler(_request):
        return reply({"content": "Chào", "function_call": {"name": "delete", "arguments": "{}"}})

    smoke = xah.XahSmoke(tmp_path / "xah-smoke.db", transport=httpx.MockTransport(handler))
    result = asyncio.run(execute(smoke, terms))
    assert result.reason == "upstream_invalid_response" and result.attempts == 1


def test_reported_token_limit_breach_blocks_future_receipts_across_restart(tmp_path, terms):
    attempts = []

    def handler(request):
        attempts.append(request)
        return reply({"content": "Chào"}, usage={"completion_tokens": 17})

    db = tmp_path / "xah-smoke.db"
    first = xah.XahSmoke(db, transport=httpx.MockTransport(handler))
    restart = xah.XahSmoke(db, transport=httpx.MockTransport(handler))
    earlier_receipt = restart.prepare(terms)
    result = asyncio.run(execute(first, terms))
    assert result.reason == "upstream_token_limit_breached" and result.attempts == 1
    assert result.reported_output_tokens == 17 and result.reported_vnd is None
    assert restart.prepare(terms).reason == "budget_unenforceable"

    def unexpected_credential():
        pytest.fail("Blocked ledger attempted to resolve a credential")

    blocked = asyncio.run(restart.execute(
        terms,
        enabled=True,
        consent=True,
        dry_run_id=earlier_receipt.dry_run_id,
        credential_resolver=unexpected_credential,
    ))
    assert blocked.reason == "budget_unenforceable" and blocked.attempts == 0
    assert len(attempts) == 1


@pytest.mark.parametrize(("text", "matches"), [("Chào.", True), ("Dữ liệu khác", False)])
def test_smoke_reports_reply_check_without_emitting_provider_text(tmp_path, terms, text, matches):
    transport = httpx.MockTransport(lambda _: reply({"content": text}))
    result = asyncio.run(execute(xah.XahSmoke(tmp_path / "xah-smoke.db", transport=transport), terms))
    assert result.status == "completed" and result.expected_reply is matches
    assert text not in repr(result)


def test_cli_uses_one_user_budget_even_when_service_storage_changes(tmp_path, monkeypatch, capsys):
    created = []

    class Guard:
        def __init__(self, ledger_path):
            created.append(ledger_path)

        def prepare(self, _terms):
            return xah.SmokeResult("blocked", "terms_unverified")

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(xah_smoke, "XahSmoke", Guard)
    for storage in (tmp_path / "app-one", tmp_path / "app-two"):
        monkeypatch.setenv("TOMMY_STORAGE_DIR", str(storage))
        assert xah_smoke.main([]) == 0
    capsys.readouterr()
    expected = Path(tmp_path, "TommyAI", "storage", "xah-smoke.db")
    assert created == [expected, expected]
