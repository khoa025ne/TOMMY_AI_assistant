"""Isolated, opt-in XAH transport for one synthetic smoke request."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx

from .provider import _Envelope, _is_stream, _object_from_json

BASE_URL = "https://api.xah.io/v1"
MODEL = "pandaka/deepseek-v4.1-flash-1017"
ENDPOINT = BASE_URL + "/chat/completions"
CAP_VND = Decimal("200")
_UNITS_PER_VND = 10_000
_CAP_UNITS = int(CAP_VND * _UNITS_PER_VND)
_MAX_RESPONSE_BYTES = 8192
_MAX_OUTPUT_BYTES = 512
_MAX_OUTPUT_TOKENS = 16
_TOKEN_LIMIT_BREACH = "upstream_token_limit_breached"
_TIMEOUT_SECONDS = 20
_RECEIPT_TTL = timedelta(minutes=30)
_DB_ID = 0x544D5853
_REFERENCE = re.compile(r"[0-9a-zA-Z][0-9a-zA-Z._-]{0,119}\Z")
_RECEIPT_ID = re.compile(r"[0-9a-f]{32}\Z")
_PAYLOAD = json.dumps(
    {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Trả lời bằng một từ tiếng Việt: Chào."}],
        "max_tokens": _MAX_OUTPUT_TOKENS,
        "stream": False,
    },
    ensure_ascii=False,
    separators=(",", ":"),
).encode("utf-8")


@dataclass(frozen=True)
class VerifiedTerms:
    """References to operator-verified terms covering this exact synthetic request."""

    max_call_vnd: Decimal
    price_reference: str
    retention_reference: str
    capability_reference: str
    valid_until: datetime

    def fingerprint(self, now: datetime) -> tuple[str, int] | None:
        price = self.max_call_vnd
        if (
            not price.is_finite()
            or not 0 < price <= CAP_VND
            or self.valid_until.utcoffset() is None
            or self.valid_until <= now
        ):
            return None
        exponent = price.as_tuple().exponent
        if not isinstance(exponent, int) or exponent < -4:
            return None
        references = (self.price_reference, self.retention_reference, self.capability_reference)
        if any(
            not _REFERENCE.fullmatch(ref) or ref.lower() in {"unknown", "unverified", "pending"}
            for ref in references
        ):
            return None
        units = int(price * _UNITS_PER_VND)
        detail = (
            ENDPOINT,
            MODEL,
            _PAYLOAD.decode(),
            units,
            self.valid_until.astimezone(UTC).isoformat(),
            *references,
        )
        digest = sha256(json.dumps(detail).encode()).hexdigest()
        return digest, units


@dataclass(frozen=True)
class SmokeResult:
    status: Literal["dry_run_ready", "blocked", "completed", "failed"]
    reason: str
    attempts: int = 0
    dry_run_id: str | None = None
    estimated_vnd: Decimal | None = None
    remaining_vnd: Decimal | None = None
    reported_vnd: Decimal | None = None
    reported_input_tokens: int | None = None
    reported_output_tokens: int | None = None
    upstream_status: int | None = None
    expected_reply: bool | None = None


def _vnd(units: int) -> Decimal:
    return Decimal(units) / _UNITS_PER_VND


@dataclass(frozen=True)
class _Outcome:
    reason: str
    status: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    expected_reply: bool | None = None


class _Ledger:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(
        self, *, initialize: bool = False, write: bool = False
    ) -> Iterator[sqlite3.Connection]:
        if not self.path.is_absolute() or self.path.is_symlink():
            raise ValueError("invalid smoke ledger path")
        if initialize:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        mode = "rwc" if initialize else "rw"
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True)) as db:
            db.execute("PRAGMA synchronous = FULL")
            db.execute("BEGIN IMMEDIATE" if initialize or write else "BEGIN")
            with db:
                db_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if initialize and db_id == 0 and version == 0:
                    if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
                        raise ValueError("smoke ledger path contains another database")
                    db.execute(f"PRAGMA application_id = {_DB_ID}")
                    db.execute("PRAGMA user_version = 1")
                    db.execute(f"""
                        CREATE TABLE smoke_attempt (
                            receipt TEXT PRIMARY KEY NOT NULL,
                            terms_digest TEXT NOT NULL,
                            expires_at INTEGER NOT NULL,
                            units INTEGER NOT NULL CHECK (units > 0 AND units <= {_CAP_UNITS}),
                            reserved_at INTEGER,
                            outcome TEXT,
                            reported_input_tokens INTEGER,
                            reported_output_tokens INTEGER
                        ) STRICT
                    """)
                elif db_id != _DB_ID or version != 1:
                    raise ValueError("invalid smoke ledger version")
                yield db

    @staticmethod
    def _remaining(db: sqlite3.Connection) -> int:
        used = db.execute("""
            SELECT COALESCE(SUM(units), 0) FROM smoke_attempt WHERE reserved_at IS NOT NULL
        """).fetchone()[0]
        return _CAP_UNITS - int(used)

    @staticmethod
    def _is_enforceable(db: sqlite3.Connection) -> bool:
        breach = db.execute(
            "SELECT 1 FROM smoke_attempt WHERE outcome = ? LIMIT 1", (_TOKEN_LIMIT_BREACH,)
        ).fetchone()
        return breach is None

    def prepare(self, digest: str, units: int, now: datetime, valid_until: datetime) -> SmokeResult:
        with self._connect(initialize=True) as db:
            if not self._is_enforceable(db):
                return SmokeResult("blocked", "budget_unenforceable")
            remaining = self._remaining(db)
            if remaining < units:
                return SmokeResult("blocked", "budget_exhausted", remaining_vnd=_vnd(remaining))
            receipt = uuid4().hex
            expiry = int(min(now + _RECEIPT_TTL, valid_until).timestamp())
            db.execute(
                "DELETE FROM smoke_attempt WHERE reserved_at IS NULL AND expires_at <= ?",
                (int(now.timestamp()),),
            )
            db.execute(
                "INSERT INTO smoke_attempt (receipt, terms_digest, expires_at, units) VALUES (?, ?, ?, ?)",
                (receipt, digest, expiry, units),
            )
            return SmokeResult(
                "dry_run_ready",
                "ok",
                dry_run_id=receipt,
                estimated_vnd=_vnd(units),
                remaining_vnd=_vnd(remaining),
            )

    def check(
        self, receipt: str, digest: str, units: int, now: datetime, *, reserve: bool = False
    ) -> tuple[str, int | None]:
        if not self.path.exists():
            return "dry_run_invalid", None
        with self._connect(write=reserve) as db:
            if not self._is_enforceable(db):
                return "budget_unenforceable", None
            valid = db.execute(
                """
                SELECT 1 FROM smoke_attempt WHERE receipt = ? AND terms_digest = ?
                AND units = ? AND expires_at > ? AND reserved_at IS NULL
                """,
                (receipt, digest, units, int(now.timestamp())),
            ).fetchone()
            if valid is None:
                return "dry_run_invalid", None
            remaining = self._remaining(db)
            if remaining < units:
                return "budget_exhausted", remaining
            if reserve:
                db.execute(
                    "UPDATE smoke_attempt SET reserved_at = ? WHERE receipt = ?",
                    (int(now.timestamp()), receipt),
                )
                remaining -= units
            return "ok", remaining

    def settle(self, receipt: str, outcome: _Outcome) -> None:
        with self._connect(write=True) as db:
            db.execute(
                """
                UPDATE smoke_attempt SET outcome = ?, reported_input_tokens = ?, reported_output_tokens = ?
                WHERE receipt = ? AND outcome IS NULL AND reserved_at IS NOT NULL
                """,
                (outcome.reason, outcome.input_tokens, outcome.output_tokens, receipt),
            )


class XahSmoke:
    def __init__(
        self,
        ledger_path: Path,
        *,
        base_url: str = BASE_URL,
        model: str = MODEL,
        transport: httpx.MockTransport | None = None,
    ) -> None:
        self._ledger = _Ledger(ledger_path)
        self._expected_provider = base_url == BASE_URL and model == MODEL
        self._transport = transport

    def prepare(self, terms: VerifiedTerms | None = None) -> SmokeResult:
        if not self._expected_provider:
            return SmokeResult("blocked", "unexpected_provider")
        now = datetime.now(UTC)
        fingerprint = terms.fingerprint(now) if terms else None
        if terms is None or fingerprint is None:
            return SmokeResult("blocked", "terms_unverified")
        try:
            return self._ledger.prepare(*fingerprint, now, terms.valid_until)
        except (sqlite3.Error, OSError, ValueError):
            return SmokeResult("blocked", "ledger_unavailable")

    async def execute(
        self,
        terms: VerifiedTerms | None = None,
        *,
        enabled: bool = False,
        consent: bool = False,
        dry_run_id: str | None = None,
        credential_resolver: Callable[[], str | None] | None = None,
    ) -> SmokeResult:
        if not enabled:
            return SmokeResult("blocked", "disabled")
        if not consent:
            return SmokeResult("blocked", "consent_required")
        if not self._expected_provider:
            return SmokeResult("blocked", "unexpected_provider")
        now = datetime.now(UTC)
        fingerprint = terms.fingerprint(now) if terms else None
        if fingerprint is None:
            return SmokeResult("blocked", "terms_unverified")
        if not dry_run_id or not _RECEIPT_ID.fullmatch(dry_run_id):
            return SmokeResult("blocked", "dry_run_invalid")
        try:
            reason, remaining = self._ledger.check(dry_run_id, *fingerprint, now)
            if reason != "ok":
                return _blocked(reason, remaining)
            credential = _credential(credential_resolver)
            if credential is None:
                return _blocked("credential_missing", remaining)
            reason, remaining = self._ledger.check(
                dry_run_id, *fingerprint, datetime.now(UTC), reserve=True
            )
            if reason != "ok":
                return _blocked(reason, remaining)
        except (sqlite3.Error, OSError, ValueError):
            return SmokeResult("blocked", "ledger_unavailable")

        outcome = await _send(credential, self._transport)
        try:
            self._ledger.settle(dry_run_id, outcome)
        except (sqlite3.Error, OSError, ValueError):
            # The committed hold stays charged even if bookkeeping is interrupted.
            outcome = _Outcome("ledger_settlement_unavailable")
        return SmokeResult(
            "completed" if outcome.reason == "ok" else "failed",
            outcome.reason,
            attempts=1,
            estimated_vnd=_vnd(fingerprint[1]),
            remaining_vnd=_vnd(remaining) if remaining is not None else None,
            reported_input_tokens=outcome.input_tokens,
            reported_output_tokens=outcome.output_tokens,
            upstream_status=outcome.status,
            expected_reply=outcome.expected_reply,
        )


def _blocked(reason: str, remaining: int | None) -> SmokeResult:
    return SmokeResult(
        "blocked", reason, remaining_vnd=_vnd(remaining) if remaining is not None else None
    )


def _credential(resolver: Callable[[], str | None] | None) -> str | None:
    try:
        value = resolver() if resolver is not None else None
    except Exception:
        return None
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 4096
        or not value.isascii()
        or not value.isprintable()
        or " " in value
    ):
        return None
    return value


def _normalize(body: bytearray, status: int) -> _Outcome:
    try:
        data = _object_from_json(bytes(body))
        if data.get("model") != MODEL:
            raise ValueError("unexpected response model")
        envelope = _Envelope.model_validate(data)
        usage = envelope.usage
        input_tokens = usage.prompt_tokens if usage else None
        output_tokens = usage.completion_tokens if usage else None
        if output_tokens is not None and output_tokens > _MAX_OUTPUT_TOKENS:
            return _Outcome(_TOKEN_LIMIT_BREACH, status, input_tokens, output_tokens)
        choice = envelope.choices[0]
        content = choice.message.content
        if (
            choice.finish_reason != "stop"
            or choice.message.tool_calls
            or not content
            or not content.strip()
            or len(content.encode()) > _MAX_OUTPUT_BYTES
        ):
            raise ValueError("invalid smoke response")
        return _Outcome(
            "ok", status, input_tokens, output_tokens,
            expected_reply=content.strip().rstrip(".").casefold() == "chào",
        )
    except (ValueError, RecursionError):
        return _Outcome("upstream_invalid_response", status)


async def _send(credential: str, transport: httpx.MockTransport | None) -> _Outcome:
    try:
        active_transport = (
            transport
            if transport is not None
            else httpx.AsyncHTTPTransport(retries=0, trust_env=False)
        )
        async with (
            asyncio.timeout(_TIMEOUT_SECONDS),
            httpx.AsyncClient(
                transport=active_transport,
                trust_env=False,
                follow_redirects=False,
                timeout=_TIMEOUT_SECONDS,
            ) as client,
            client.stream(
                "POST",
                ENDPOINT,
                content=_PAYLOAD,
                headers={
                    "authorization": f"Bearer {credential}",
                    "content-type": "application/json",
                    "accept": "application/json",
                    "accept-encoding": "identity",
                },
            ) as response,
        ):
            status = response.status_code
            if not response.is_success:
                mapped = {
                    401: "upstream_authentication",
                    403: "upstream_permission",
                    429: "upstream_rate_limited",
                }
                reason = (
                    "upstream_redirect"
                    if response.is_redirect
                    else mapped.get(status, "upstream_unavailable")
                )
                return _Outcome(reason, status)
            if (
                _is_stream(response)
                or response.headers.get("content-encoding", "identity").lower() != "identity"
            ):
                return _Outcome("upstream_invalid_response", status)
            body = bytearray()
            if response.is_stream_consumed:
                if len(response.content) > _MAX_RESPONSE_BYTES:
                    return _Outcome("upstream_oversize", status)
                body.extend(response.content)
            else:
                async for chunk in response.aiter_raw():
                    if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                        return _Outcome("upstream_oversize", status)
                    body.extend(chunk)
            return _normalize(body, status)
    except (TimeoutError, httpx.TimeoutException):
        return _Outcome("upstream_timeout")
    except httpx.RequestError:
        return _Outcome("upstream_unavailable")
