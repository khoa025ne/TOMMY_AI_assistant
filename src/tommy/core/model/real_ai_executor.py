"""Real AI Executor for DeepSeek (XAH) with ExecutionMode, 13-field Egress Gate, and 200 VND Cap.

Never silently falls back to local deterministic text disguised as AI.
Every execution explicitly returns response_origin in {"LOCAL", "AI", "LOCAL_FALLBACK"}
and a machine-readable model_decision_reason for Request Inspector transparency.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import sqlite3
import sys
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any, Literal

import httpx

from tommy.config import ExecutionMode
from tommy.core.egress_gate import (
    ApprovedTaskType,
    EgressViolationError,
    build_safe_general_messages,
    build_safe_model_messages,
    build_safe_nlu_messages,
    validate_grounded_ai_response,
)
from tommy.core.model.xah import BASE_URL as XAH_BASE_URL
from tommy.core.model.xah import CAP_VND as XAH_CAP_VND
from tommy.core.model.xah import MODEL as XAH_MODEL

MAX_AI_RESPONSE_BYTES = 196_608
AI_TIMEOUT_SECONDS = 25.0
MIN_VALID_API_KEY_LEN = 16
ResponseOrigin = Literal["LOCAL", "AI", "LOCAL_FALLBACK"]
CostStatus = Literal[
    "ZERO_LOCAL",
    "RECONCILED",
    "UNRECONCILED_PROVIDER_NO_BILLING",
    "BLOCKED",
]


def default_dpapi_key_path() -> Path | None:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    return Path(local_app_data) / "TommyAI" / "secrets" / "xah-api-key.dpapi"


def _decrypt_windows_dpapi_hex(path: Path) -> str | None:
    """Decrypt PowerShell ConvertFrom-SecureString DPAPI file in CurrentUser scope. Never logs secret."""
    if sys.platform != "win32" or not path.is_file():
        return None
    try:
        raw = bytes.fromhex(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if not raw:
        return None

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    in_blob = _DataBlob(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    out_blob = _DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    )
    if not ok:
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData).decode("utf-16-le").strip()
    except UnicodeDecodeError:
        return None
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


@dataclass(frozen=True, slots=True)
class AIExecutionOutcome:
    execution_mode: ExecutionMode
    response_origin: ResponseOrigin
    model_provider: str
    model_id: str
    model_attempted_calls: int
    model_completed_calls: int
    provider_http_status: int | None
    input_tokens: int | None
    output_tokens: int | None
    model_latency_ms: float | None
    actual_cost_vnd: float | None
    cost_status: CostStatus
    model_decision_reason: str
    ai_text: str | None = None

    def to_inspector_dict(self) -> dict[str, Any]:
        return {
            "execution_mode": self.execution_mode.value,
            "response_origin": self.response_origin,
            "model_provider": self.model_provider,
            "model_id": self.model_id,
            "model_attempted_calls": self.model_attempted_calls,
            "model_completed_calls": self.model_completed_calls,
            "provider_http_status": self.provider_http_status,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "model_latency_ms": self.model_latency_ms,
            "actual_cost_vnd": self.actual_cost_vnd,
            "cost_status": self.cost_status,
            "model_decision_reason": self.model_decision_reason,
        }


def extract_approved_aggregates_from_summary(summary_data: dict[str, Any]) -> dict[str, Any]:
    """Extract only leader-approved aggregate counts from verified BE summary DTO."""
    metrics = summary_data.get("metrics")
    if not isinstance(metrics, list):
        return {}
    agg: dict[str, Any] = {}
    completed = 0
    pending = 0
    has_status = False
    completed_set = {"COMPLETED", "DONE", "CLOSED", "ACCEPTED", "RESOLVED", "VERIFIED", "REPAIRED"}
    pending_set = {"OPEN", "PENDING", "IN_PROGRESS", "NEW", "ASSIGNED", "WAITING", "REJECTED", "IN_REVIEW"}

    for item in metrics:
        if not isinstance(item, dict) or item.get("availability") != "AVAILABLE":
            continue
        code = item.get("code")
        val = item.get("value")
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            continue
        if code == "projectDistinctDefects":
            agg["totalDefects"] = int(val)
        elif code == "defectsByStatus":
            raw_dims = item.get("dimensions")
            dims: dict[str, Any] = raw_dims if isinstance(raw_dims, dict) else {}
            st = str(dims.get("status") or "").upper()
            if st in completed_set:
                completed += int(val)
                has_status = True
            elif st in pending_set:
                pending += int(val)
                has_status = True
        elif code == "sourcedAllocatedQuantity":
            agg["totalVolumeM3"] = float(val)

    if has_status:
        total = agg.get("totalDefects")
        if total is None or (completed <= total and completed + pending <= total):
            agg["completedDefects"] = completed
            agg["pendingDefects"] = pending
    return agg


class RealAIExecutor:
    """Bounded, fail-closed DeepSeek (XAH) executor enforcing 13-field egress & 200 VND cap."""

    def __init__(
        self,
        *,
        provider_base_url: str = XAH_BASE_URL,
        model_id: str = XAH_MODEL,
        cap_vnd: Decimal = XAH_CAP_VND,
        price_per_call_vnd: Decimal | None = None,
        live_approved: bool = False,
        egress_approved: bool = False,
        nlu_egress_approved: bool | None = None,
        api_key_env: str = "TOMMY_XAH_API_KEY",
        budget_db_path: Path | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider_base_url = provider_base_url.rstrip("/")
        self.model_id = model_id
        self.cap_vnd = cap_vnd
        self.price_per_call_vnd = price_per_call_vnd
        self.live_approved = live_approved
        self.egress_approved = egress_approved
        self.nlu_egress_approved = (
            nlu_egress_approved
            if nlu_egress_approved is not None
            else (os.environ.get("TOMMY_NLU_EGRESS_APPROVED") == "1")
        )
        self.api_key_env = api_key_env
        self._budget_db_path = budget_db_path
        self._transport = transport
        self._spent_vnd = Decimal("0")
        self._reserved_vnd = Decimal("0")
        self._budget_lock = threading.Lock()
        if self._budget_db_path is not None:
            self._init_budget_db()

    def _init_budget_db(self) -> None:
        assert self._budget_db_path is not None
        self._budget_db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._budget_db_path, timeout=5)) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS xah_live_spend (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    vnd TEXT NOT NULL,
                    http_status INTEGER,
                    input_tokens INTEGER,
                    output_tokens INTEGER
                )
                """
            )

    def spent_vnd(self) -> Decimal:
        if self._budget_db_path is None:
            return self._spent_vnd
        with closing(sqlite3.connect(self._budget_db_path, timeout=5)) as conn:
            rows = conn.execute("SELECT vnd FROM xah_live_spend").fetchall()
        total = Decimal("0")
        for (raw,) in rows:
            total += Decimal(str(raw))
        return total

    def _record_spend(
        self,
        vnd: Decimal,
        *,
        http_status: int | None,
        input_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        if self._budget_db_path is None:
            self._spent_vnd += vnd
            return
        with closing(sqlite3.connect(self._budget_db_path, timeout=5)) as conn, conn:
            conn.execute(
                "INSERT INTO xah_live_spend (recorded_at, model_id, vnd, http_status, input_tokens, output_tokens) VALUES (?, ?, ?, ?, ?, ?)",
                (datetime.now(UTC).isoformat(), self.model_id, str(vnd), http_status, input_tokens, output_tokens),
            )

    def _reserve_budget(self, amount: Decimal) -> bool:
        with self._budget_lock:
            current = self.spent_vnd()
            if current + self._reserved_vnd + amount > self.cap_vnd:
                return False
            self._reserved_vnd += amount
            return True

    def _release_budget(self, amount: Decimal) -> None:
        with self._budget_lock:
            self._reserved_vnd = max(Decimal("0"), self._reserved_vnd - amount)

    def _commit_budget(
        self,
        reserved: Decimal,
        actual: Decimal,
        *,
        http_status: int | None,
        input_tokens: int | None,
        output_tokens: int | None,
    ) -> None:
        with self._budget_lock:
            self._record_spend(
                actual,
                http_status=http_status,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
            self._reserved_vnd = max(Decimal("0"), self._reserved_vnd - reserved)

    def _resolve_secret_file_path(self) -> Path | None:
        raw = getattr(self, "api_key_file", None)
        if isinstance(raw, Path):
            return raw
        env_file = os.environ.get("TOMMY_XAH_API_KEY_FILE", "").strip()
        return Path(env_file) if env_file else None

    def credential_status(self) -> tuple[bool, str, str]:
        """Return (usable, source, detail) without ever exposing key material."""
        secret_file = self._resolve_secret_file_path()
        if secret_file is not None:
            if not secret_file.is_file():
                return False, "secret_file", "secret_file_missing"
            try:
                plain = secret_file.read_text(encoding="utf-8").strip()
            except OSError:
                return False, "secret_file", "secret_file_unreadable"
            if len(plain) < MIN_VALID_API_KEY_LEN:
                return False, "secret_file", f"secret_file_key_too_short_len_{len(plain)}"
            return True, "secret_file", "secret_file_ready"
        dpapi_path = default_dpapi_key_path()
        if dpapi_path is not None and dpapi_path.is_file():
            plain = _decrypt_windows_dpapi_hex(dpapi_path)
            if plain is None:
                return False, "windows_dpapi", "dpapi_decrypt_failed"
            if len(plain) < MIN_VALID_API_KEY_LEN:
                return False, "windows_dpapi", f"dpapi_key_too_short_len_{len(plain)}"
            return True, "windows_dpapi", "dpapi_ready"
        env_val = os.environ.get(self.api_key_env) or os.environ.get("XAH_API_KEY")
        if env_val and env_val.strip():
            stripped = env_val.strip()
            if len(stripped) < MIN_VALID_API_KEY_LEN:
                return False, "env", f"env_key_too_short_len_{len(stripped)}"
            return True, "env", "env_ready"
        return False, "none", "missing_secret_file_dpapi_and_env"

    def has_api_key(self) -> bool:
        usable, _, _ = self.credential_status()
        return usable

    def _get_api_key(self) -> tuple[str | None, str]:
        secret_file = self._resolve_secret_file_path()
        if secret_file is not None:
            if not secret_file.is_file():
                return None, "blocked_secret_file_missing"
            try:
                plain = secret_file.read_text(encoding="utf-8").strip()
            except OSError:
                return None, "blocked_secret_file_unreadable"
            if len(plain) < MIN_VALID_API_KEY_LEN:
                return None, f"blocked_invalid_secret_file_key_len_{len(plain)}"
            return plain, "ok"
        dpapi_path = default_dpapi_key_path()
        if dpapi_path is not None and dpapi_path.is_file():
            plain = _decrypt_windows_dpapi_hex(dpapi_path)
            if plain is None:
                return None, "blocked_dpapi_decrypt_failed"
            if len(plain) < MIN_VALID_API_KEY_LEN:
                return None, f"blocked_invalid_dpapi_key_len_{len(plain)}"
            return plain, "ok"
        val = os.environ.get(self.api_key_env) or os.environ.get("XAH_API_KEY")
        if val and val.strip():
            stripped = val.strip()
            if len(stripped) < MIN_VALID_API_KEY_LEN:
                return None, f"blocked_invalid_env_key_len_{len(stripped)}"
            return stripped, "ok"
        return None, f"blocked_missing_credential:{self.api_key_env}"

    def _local_only(self, mode: ExecutionMode, reason: str) -> AIExecutionOutcome:
        return AIExecutionOutcome(
            execution_mode=mode,
            response_origin="LOCAL",
            model_provider=self.provider_base_url,
            model_id=self.model_id,
            model_attempted_calls=0,
            model_completed_calls=0,
            provider_http_status=None,
            input_tokens=None,
            output_tokens=None,
            model_latency_ms=None,
            actual_cost_vnd=0.0,
            cost_status="ZERO_LOCAL",
            model_decision_reason=reason,
        )

    def _fallback(
        self,
        mode: ExecutionMode,
        reason: str,
        *,
        attempted: int = 0,
        http_status: int | None = None,
        latency_ms: float | None = None,
    ) -> AIExecutionOutcome:
        return AIExecutionOutcome(
            execution_mode=mode,
            response_origin="LOCAL_FALLBACK",
            model_provider=self.provider_base_url,
            model_id=self.model_id,
            model_attempted_calls=attempted,
            model_completed_calls=0,
            provider_http_status=http_status,
            input_tokens=None,
            output_tokens=None,
            model_latency_ms=latency_ms,
            actual_cost_vnd=None,
            cost_status="BLOCKED" if attempted == 0 else "UNRECONCILED_PROVIDER_NO_BILLING",
            model_decision_reason=reason,
        )

    async def execute_for_business_query(
        self,
        *,
        execution_mode: ExecutionMode,
        is_complex_reasoning: bool,
        verified_aggregates: dict[str, Any],
        period: str,
        project_alias: str = "PROJECT_A",
        task_type: ApprovedTaskType = "progress_analysis",
        forbidden_real_project_names: tuple[str, ...] = (),
    ) -> AIExecutionOutcome:
        """Execute DeepSeek call according to ExecutionMode, never silently masking fallback as AI."""
        if execution_mode == ExecutionMode.LOCAL_ONLY:
            return self._local_only(execution_mode, "local_only_mode")

        if execution_mode == ExecutionMode.HYBRID_AUTO and not is_complex_reasoning:
            return self._local_only(execution_mode, "hybrid_auto_fast_path_simple_query")

        # AI_FIRST (all eligible business queries) or HYBRID_AUTO (complex reasoning)
        if not verified_aggregates:
            return self._fallback(execution_mode, "no_eligible_approved_aggregates")

        try:
            messages = build_safe_model_messages(
                verified_aggregates,
                period=period,
                project_alias=project_alias,
                task_type=task_type,
                forbidden_real_project_names=forbidden_real_project_names,
            )
        except EgressViolationError as exc:
            return self._fallback(execution_mode, f"egress_gate_blocked:{exc}")

        outcome = await self._call_provider(execution_mode, messages, max_tokens=512)
        if outcome.response_origin == "AI" and outcome.ai_text:
            ok_ground, ground_reason = validate_grounded_ai_response(
                outcome.ai_text,
                forbidden_real_project_names=forbidden_real_project_names,
                expected_aggregates=verified_aggregates,
            )
            if not ok_ground:
                return self._fallback(
                    execution_mode,
                    f"grounding_validator_blocked:{ground_reason}",
                    attempted=outcome.model_attempted_calls,
                    http_status=outcome.provider_http_status,
                    latency_ms=outcome.model_latency_ms,
                )
        return outcome

    async def execute_structured_nlu(
        self,
        *,
        execution_mode: ExecutionMode,
        user_message: str,
        project_aliases: dict[str, str] | None = None,
        forbidden_real_project_names: tuple[str, ...] = (),
    ) -> AIExecutionOutcome:
        """Run real generative LLM for goal understanding & multi-intent decomposition when NLU egress is approved."""
        if execution_mode == ExecutionMode.LOCAL_ONLY:
            return self._local_only(execution_mode, "local_only_mode")
        if not self.nlu_egress_approved and self._transport is None:
            return self._fallback(execution_mode, "blocked_nlu_egress_unapproved")
        try:
            messages = build_safe_nlu_messages(
                user_message,
                project_aliases=project_aliases,
                forbidden_real_project_names=forbidden_real_project_names,
            )
        except EgressViolationError as exc:
            return self._fallback(execution_mode, f"nlu_egress_gate_blocked:{exc}")
        return await self._call_provider(execution_mode, messages, max_tokens=384)

    async def execute_for_general_query(
        self,
        *,
        execution_mode: ExecutionMode,
        user_message: str,
        conversation_history: tuple[tuple[str, str], ...] = (),
        forbidden_real_project_names: tuple[str, ...] = (),
        max_tokens: int = 768,
    ) -> AIExecutionOutcome:
        """Execute generative no-tool query without requiring verified_aggregates, preserving egress safety."""
        if execution_mode == ExecutionMode.LOCAL_ONLY:
            return self._local_only(execution_mode, "local_only_mode")

        try:
            messages = build_safe_general_messages(
                user_message,
                conversation_history=conversation_history,
                forbidden_real_project_names=forbidden_real_project_names,
            )
        except EgressViolationError as exc:
            return self._fallback(execution_mode, f"egress_gate_blocked:{exc}")

        outcome = await self._call_provider(execution_mode, messages, max_tokens=max_tokens)
        if outcome.response_origin == "AI" and outcome.ai_text:
            ok_ground, ground_reason = validate_grounded_ai_response(
                outcome.ai_text,
                forbidden_real_project_names=forbidden_real_project_names,
            )
            if not ok_ground:
                return self._fallback(
                    execution_mode,
                    f"grounding_validator_blocked:{ground_reason}",
                    attempted=outcome.model_attempted_calls,
                    http_status=outcome.provider_http_status,
                    latency_ms=outcome.model_latency_ms,
                )
        return outcome

    async def synthetic_smoke_test(self) -> AIExecutionOutcome:
        """Run 1 bounded synthetic DeepSeek smoke test within the 200 VND cap."""
        messages = [
            {
                "role": "system",
                "content": "Trả lời ngắn gọn bằng tiếng Việt (tối đa 1 câu) cho bài kiểm tra kết nối tổng hợp.",
            },
            {
                "role": "user",
                "content": "Synthetic smoke test: Dự án PROJECT_A có 10 lỗi, đã hoàn thành 6 lỗi. Hãy tóm tắt trong 1 câu.",
            },
        ]
        return await self._call_provider(ExecutionMode.AI_FIRST, messages, max_tokens=64)

    async def _call_provider(
        self,
        mode: ExecutionMode,
        messages: list[dict[str, str]],
        *,
        max_tokens: int,
    ) -> AIExecutionOutcome:
        if not (self.live_approved and self.egress_approved) and self._transport is None:
            return self._fallback(mode, "blocked_terms_or_approval_unverified")

        api_key, key_reason = self._get_api_key()
        if not api_key and self._transport is None:
            return self._fallback(mode, key_reason)

        reserved_amount = Decimal("0")
        if self.price_per_call_vnd is not None:
            if not self._reserve_budget(self.price_per_call_vnd):
                return self._fallback(mode, "blocked_budget_exhausted_200_vnd")
            reserved_amount = self.price_per_call_vnd
        elif self._transport is None:
            return self._fallback(mode, "blocked_unverified_unit_price_vnd")

        endpoint = f"{self.provider_base_url}/chat/completions"
        payload = {
            "model": self.model_id,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.1,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key or 'mock-transport-token'}",
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
        }

        t0 = perf_counter()
        committed = False
        try:
            try:
                async with httpx.AsyncClient(
                    transport=self._transport,
                    timeout=AI_TIMEOUT_SECONDS,
                    follow_redirects=False,
                ) as client:
                    async with client.stream("POST", endpoint, json=payload, headers=headers) as resp:
                        buf = bytearray()
                        async for chunk in resp.aiter_bytes(16_384):
                            buf.extend(chunk)
                            if len(buf) > MAX_AI_RESPONSE_BYTES:
                                latency = round((perf_counter() - t0) * 1000, 2)
                                return self._fallback(
                                    mode,
                                    "provider_response_too_large",
                                    attempted=1,
                                    http_status=resp.status_code,
                                    latency_ms=latency,
                                )
                        status_code = resp.status_code
            except httpx.TimeoutException:
                return self._fallback(
                    mode,
                    "provider_timeout",
                    attempted=1,
                    latency_ms=round((perf_counter() - t0) * 1000, 2),
                )
            except httpx.HTTPError:
                return self._fallback(
                    mode,
                    "provider_network_error",
                    attempted=1,
                    latency_ms=round((perf_counter() - t0) * 1000, 2),
                )

            latency_ms = round((perf_counter() - t0) * 1000, 2)
            if status_code != 200:
                return self._fallback(
                    mode,
                    f"provider_http_{status_code}",
                    attempted=1,
                    http_status=status_code,
                    latency_ms=latency_ms,
                )

            try:
                data = json.loads(bytes(buf).decode("utf-8"))
                choices = data.get("choices")
                content = choices[0]["message"]["content"] if isinstance(choices, list) and choices else None
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("empty content")
            except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                return self._fallback(
                    mode,
                    "provider_malformed_json",
                    attempted=1,
                    http_status=status_code,
                    latency_ms=latency_ms,
                )

            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            in_tok = usage.get("prompt_tokens") if isinstance(usage.get("prompt_tokens"), int) else None
            out_tok = usage.get("completion_tokens") if isinstance(usage.get("completion_tokens"), int) else None

            actual_cost: float | None = None
            cost_status: CostStatus = "UNRECONCILED_PROVIDER_NO_BILLING"
            x_ckey = usage.get("x_ckey") if isinstance(usage.get("x_ckey"), dict) else None
            provider_cost = x_ckey.get("cost") if x_ckey and isinstance(x_ckey.get("cost"), (int, float)) else None
            billed_vnd: Decimal | None = (
                Decimal(str(provider_cost)) if provider_cost is not None else self.price_per_call_vnd
            )
            if billed_vnd is not None:
                self._commit_budget(
                    reserved_amount,
                    billed_vnd,
                    http_status=status_code,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )
                committed = True
                actual_cost = float(billed_vnd)
                cost_status = "RECONCILED"

            return AIExecutionOutcome(
                execution_mode=mode,
                response_origin="AI",
                model_provider=self.provider_base_url,
                model_id=str(data.get("model") or self.model_id),
                model_attempted_calls=1,
                model_completed_calls=1,
                provider_http_status=status_code,
                input_tokens=in_tok,
                output_tokens=out_tok,
                model_latency_ms=latency_ms,
                actual_cost_vnd=actual_cost,
                cost_status=cost_status,
                model_decision_reason=f"{mode.value.lower()}_provider_completed",
                ai_text=content.strip(),
            )
        finally:
            if not committed and reserved_amount > 0:
                self._release_budget(reserved_amount)
