from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal, DecimalException, localcontext
from threading import RLock
from time import monotonic
from typing import Literal
from uuid import uuid4

from pydantic import TypeAdapter

from tommy.contracts.common import Identifier
from tommy.contracts.model import BudgetDecision, BudgetLimits
from tommy.contracts.turns import Usage, Vnd

_VND = TypeAdapter(Vnd)
_ID = TypeAdapter(Identifier)
_QUANTUM = Decimal("0.0001")
_ZERO = Decimal("0")


@dataclass(frozen=True)
class Price:
    version: Identifier
    effective_at: datetime
    currency: Literal["VND"]
    per_request: Decimal | None = None
    input_per_token: Decimal | None = None
    output_per_token: Decimal | None = None

    def __post_init__(self) -> None:
        _ID.validate_python(self.version)
        token_prices = self.input_per_token is not None and self.output_per_token is not None
        if (
            self.currency != "VND"
            or self.effective_at.utcoffset() is None
            or (self.per_request is None and not token_prices)
            or (
                self.per_request is not None
                and any(
                    value is not None for value in (self.input_per_token, self.output_per_token)
                )
            )
        ):
            raise ValueError("choose one VND price basis and provide an aware effective time")
        for value in (self.per_request, self.input_per_token, self.output_per_token):
            if value is None:
                continue
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError("invalid Decimal price")
            exponent = value.as_tuple().exponent
            if not isinstance(exponent, int) or exponent < -16 or not _ZERO <= value < 10**12:
                raise ValueError("invalid Decimal price")


class PriceTable:
    def __init__(self, prices: tuple[Price, ...] = ()) -> None:
        if len({price.effective_at for price in prices}) != len(prices) or len(
            {price.version for price in prices}
        ) != len(prices):
            raise ValueError("pricing versions and effective times must be unique")
        self._prices = tuple(sorted(prices, key=lambda price: price.effective_at, reverse=True))

    def quote(
        self,
        now: datetime,
        estimated_input_tokens: int,
        max_output_tokens: int,
    ) -> tuple[Decimal | None, Identifier | None]:
        if now.utcoffset() is None or min(estimated_input_tokens, max_output_tokens) < 0:
            raise ValueError("invalid pricing inputs")
        for price in self._prices:
            if price.effective_at <= now:
                with localcontext() as context:
                    context.prec = 48
                    try:
                        amount = price.per_request
                        if amount is None:
                            amount = (price.input_per_token or _ZERO) * estimated_input_tokens + (
                                price.output_per_token or _ZERO
                            ) * max_output_tokens
                        return _VND.validate_python(
                            amount.quantize(_QUANTUM, rounding=ROUND_CEILING)
                        ), price.version
                    except DecimalException as exc:
                        raise ValueError("pricing exceeds supported precision") from exc
        return None, None


class BudgetLedger:
    """Share one ledger across turns in a worker. A reservation stays booked after failure."""

    def __init__(
        self,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        accounting_tz: timezone = timezone(timedelta(hours=7)),
    ) -> None:
        self.now = now
        self._timezone = accounting_tz
        self.lock = RLock()
        self._daily: dict[tuple[str, date], Decimal] = {}
        self._monthly: dict[tuple[str, date], Decimal] = {}
        self._total: dict[date, Decimal] = {}
        self._current_day: date | None = None

    def book(
        self,
        account: str,
        amount: Decimal | None,
        turn_total: Decimal,
        limits: BudgetLimits,
        *,
        reservation_id: str | None = None,
        price_version: Identifier | None = None,
    ) -> BudgetDecision:
        with self.lock:
            if amount is None:
                capped = any(
                    limit is not None
                    for limit in (
                        limits.max_vnd,
                        limits.user_daily_vnd,
                        limits.user_monthly_vnd,
                        limits.total_monthly_vnd,
                    )
                )
                return _decision("unknown_price" if capped else "allowed")
            instant = self.now()
            if instant.utcoffset() is None:
                raise ValueError("ledger clock must be timezone-aware")
            day = instant.astimezone(self._timezone).date()
            if self._current_day is not None and day < self._current_day:
                return _decision("clock_regressed")
            month = day.replace(day=1)
            if day != self._current_day:
                self._daily.clear()
                self._monthly = {
                    key: value for key, value in self._monthly.items() if key[1] == month
                }
                self._total = {key: value for key, value in self._total.items() if key == month}
                self._current_day = day
            day_key, month_key = (account, day), (account, month)
            user_day = self._daily.get(day_key, _ZERO) + amount
            user_month = self._monthly.get(month_key, _ZERO) + amount
            total_month = self._total.get(month, _ZERO) + amount
            for reason, cap, proposed in (
                ("turn_vnd", limits.max_vnd, turn_total + amount),
                ("daily_vnd", limits.user_daily_vnd, user_day),
                ("monthly_vnd", limits.user_monthly_vnd, user_month),
                ("total_vnd", limits.total_monthly_vnd, total_month),
            ):
                if cap is not None and proposed > cap:
                    return _decision(reason)
            self._daily[day_key] = user_day
            self._monthly[month_key] = user_month
            self._total[month] = total_month
            return _decision("allowed")

    def settle(self, reservation_id: str, outcome: Usage) -> None:
        """In-memory bookings keep the outcome in the turn only."""


def _decision(reason: Identifier) -> BudgetDecision:
    return BudgetDecision(allowed=reason == "allowed", reason=reason)


@dataclass
class _ModelEntry:
    reservation_id: str
    estimate: Decimal | None
    version: Identifier | None
    outcome: Usage | None = None


class TurnBudget:
    def __init__(
        self,
        limits: BudgetLimits,
        ledger: BudgetLedger,
        account: Identifier,
        *,
        monotonic: Callable[[], float] = monotonic,
    ) -> None:
        self._limits = limits
        self._ledger = ledger
        self._account = account
        self._monotonic = monotonic
        self._start = monotonic()
        self._cancelled = False
        self._entries: list[_ModelEntry] = []
        self._tool_ids: set[Identifier] = set()
        self._tool_keys: set[str] = set()
        self._rounds = 0
        self._retrievals = 0

    @property
    def limits(self) -> BudgetLimits:
        return self._limits

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.limits.timeout_ms / 1000 - (self._monotonic() - self._start))

    def cancel(self) -> None:
        with self._ledger.lock:
            self._cancelled = True

    def _blocked(self) -> Identifier | None:
        if self.cancelled:
            return "cancelled"
        if self.remaining_seconds == 0:
            return "timeout"
        return None

    def reserve_input(self, size: int) -> BudgetDecision:
        with self._ledger.lock:
            reason = self._blocked()
            if reason is None and not 0 <= size <= self.limits.max_input_bytes:
                reason = "input_bytes"
            return _decision(reason or "allowed")

    async def reserve_model(self, estimated_vnd: Vnd | None) -> BudgetDecision:
        return self._reserve_model(estimated_vnd, None)[0]

    def _reserve_model(
        self,
        estimated_vnd: Decimal | None,
        version: Identifier | None,
    ) -> tuple[BudgetDecision, _ModelEntry | None]:
        with self._ledger.lock:
            if reason := self._blocked():
                return _decision(reason), None
            if len(self._entries) >= self.limits.max_model_attempts:
                return _decision("model_limit"), None
            if estimated_vnd is not None:
                estimated_vnd = _VND.validate_python(estimated_vnd)
            total = sum((entry.estimate or _ZERO for entry in self._entries), start=_ZERO)
            if estimated_vnd is not None and total + estimated_vnd >= Decimal("1000000000000"):
                return _decision("turn_vnd"), None
            entry = _ModelEntry(uuid4().hex, estimated_vnd, version)
            decision = self._ledger.book(
                self._account, estimated_vnd, total, self.limits,
                reservation_id=entry.reservation_id, price_version=version,
            )
            if not decision.allowed:
                return decision, None
            self._entries.append(entry)
            return decision, entry

    async def reserve_tool(self, call_id: Identifier) -> BudgetDecision:
        return self._reserve_tool(call_id, None)

    def _reserve_tool(self, call_id: Identifier, semantic_key: str | None) -> BudgetDecision:
        with self._ledger.lock:
            if reason := self._blocked():
                return _decision(reason)
            if call_id in self._tool_ids or semantic_key in self._tool_keys:
                return _decision("duplicate_tool")
            if len(self._tool_ids) >= self.limits.max_tool_calls:
                return _decision("tool_limit")
            self._tool_ids.add(call_id)
            if semantic_key is not None:
                self._tool_keys.add(semantic_key)
            return _decision("allowed")

    async def reserve_round(self) -> BudgetDecision:
        with self._ledger.lock:
            if reason := self._blocked():
                return _decision(reason)
            if self._rounds >= self.limits.max_tool_rounds:
                return _decision("round_limit")
            self._rounds += 1
            return _decision("allowed")

    def count_retrieval(self) -> None:
        with self._ledger.lock:
            self._retrievals += 1

    def fail_pending(self) -> None:
        with self._ledger.lock:
            for entry in self._entries:
                self._finish_model(entry, Usage(model_attempts=1, model_failures=1))

    def _finish_model(self, entry: _ModelEntry, outcome: Usage) -> None:
        if entry.outcome is None:
            self._ledger.settle(entry.reservation_id, outcome)
            entry.outcome = outcome

    def model_attempt(
        self,
        estimate: Decimal | None,
        version: Identifier | None,
    ) -> ModelAttempt:
        return ModelAttempt(self, estimate, version)

    def tool_attempt(self, call_id: Identifier, semantic_key: str) -> ToolAttempt:
        return ToolAttempt(self, call_id, semantic_key)

    async def usage(self) -> Usage:
        with self._ledger.lock:
            outcomes = [entry.outcome for entry in self._entries]
            estimates = [entry.estimate for entry in self._entries]
            versions = {entry.version for entry in self._entries}
            inputs = [outcome.input_tokens if outcome else None for outcome in outcomes]
            outputs = [outcome.output_tokens if outcome else None for outcome in outcomes]
            reported = _money_total(
                [outcome.reported_vnd if outcome else None for outcome in outcomes]
            )
            return Usage(
                model_attempts=len(outcomes),
                model_successes=sum(outcome.model_successes for outcome in outcomes if outcome),
                model_failures=sum(outcome.model_failures for outcome in outcomes if outcome),
                input_tokens=_token_total(inputs),
                output_tokens=_token_total(outputs),
                estimated_vnd=_money_total(estimates),
                reported_vnd=reported,
                pricing_version=next(iter(versions)) if len(versions) == 1 else None,
                retrieval_calls=self._retrievals,
                tool_calls=len(self._tool_ids),
                latency_ms=max(0, int((self._monotonic() - self._start) * 1000)),
            )


def _token_total(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    total = sum(known)
    return total if values and len(known) == len(values) and total <= 10**12 else None


def _money_total(values: list[Decimal | None]) -> Decimal | None:
    known = [value for value in values if value is not None]
    total = sum(known, start=_ZERO)
    return (
        total if values and len(known) == len(values) and total < Decimal("1000000000000") else None
    )


class _PortBudget:
    def __init__(self, budget: TurnBudget) -> None:
        self._budget = budget

    @property
    def limits(self) -> BudgetLimits:
        return self._budget.limits

    @property
    def cancelled(self) -> bool:
        return self._budget.cancelled

    async def usage(self) -> Usage:
        return await self._budget.usage()

    async def reserve_model(self, estimated_vnd: Vnd | None) -> BudgetDecision:
        return _decision("wrong_budget")

    async def reserve_tool(self, call_id: Identifier) -> BudgetDecision:
        return _decision("wrong_budget")

    async def reserve_round(self) -> BudgetDecision:
        return _decision("wrong_budget")


class ModelAttempt(_PortBudget):
    def __init__(
        self,
        budget: TurnBudget,
        estimate: Decimal | None,
        version: Identifier | None,
    ) -> None:
        super().__init__(budget)
        self._estimate = estimate
        self._version = version
        self._entry: _ModelEntry | None = None

    @property
    def reserved(self) -> bool:
        return self._entry is not None

    async def reserve_model(self, estimated_vnd: Vnd | None) -> BudgetDecision:
        with self._budget._ledger.lock:
            if self.reserved:
                return _decision("model_already_reserved")
            decision, self._entry = self._budget._reserve_model(self._estimate, self._version)
            return decision

    def finish(self, outcome: Usage) -> None:
        with self._budget._ledger.lock:
            if self._entry is not None:
                self._budget._finish_model(self._entry, outcome)


class ToolAttempt(_PortBudget):
    def __init__(self, budget: TurnBudget, call_id: Identifier, semantic_key: str) -> None:
        super().__init__(budget)
        self._call_id = call_id
        self._semantic_key = semantic_key
        self._admitted = False
        self._claimed = False

    @property
    def turn_identity(self) -> TurnBudget:
        return self._budget

    async def admit(self) -> bool:
        with self._budget._ledger.lock:
            if self._admitted:
                return False
            self._admitted = self._budget._reserve_tool(self._call_id, self._semantic_key).allowed
            return self._admitted

    async def reserve_tool(self, call_id: Identifier) -> BudgetDecision:
        with self._budget._ledger.lock:
            if reason := self._budget._blocked():
                return _decision(reason)
            if not self._admitted or call_id != self._call_id:
                return _decision("wrong_budget")
            if self._claimed:
                return _decision("duplicate_tool")
            self._claimed = True
            return _decision("allowed")
