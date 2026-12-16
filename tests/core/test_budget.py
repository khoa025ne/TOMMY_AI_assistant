import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from tommy.contracts.model import BudgetLimits
from tommy.contracts.turns import Usage
from tommy.core.budget.ledger import BudgetLedger, Price, PriceTable, TurnBudget


def test_reservation_and_cancel():
    async def run():
        budget = TurnBudget(BudgetLimits(), BudgetLedger(), "pm")
        decisions = await asyncio.gather(*(budget.reserve_model(None) for _ in range(4)))
        assert [entry.allowed for entry in decisions] == [True, True, True, False]
        budget.cancel()
        assert not (await budget.reserve_model(None)).allowed
        assert not (await budget.reserve_tool("call-1")).allowed
        assert (await budget.usage()).model_attempts == 3

    asyncio.run(run())


def test_unknown_billing():
    async def run():
        limits = BudgetLimits(max_vnd=Decimal("20"))
        ledger = BudgetLedger()
        budget = TurnBudget(limits, ledger, "pm")
        assert not (await budget.reserve_model(None)).allowed
        assert (await budget.usage()).model_attempts == 0
        attempt = budget.model_attempt(Decimal("11.8"), "price-v1")
        assert (await attempt.reserve_model(None)).allowed
        assert not (await attempt.reserve_model(None)).allowed
        attempt.finish(Usage(model_attempts=1, model_failures=1))
        usage = await budget.usage()
        assert usage.input_tokens is None and usage.reported_vnd is None
        assert usage.model_failures == 1 and usage.estimated_vnd == Decimal("11.8")
        assert usage.pricing_version == "price-v1"
        assert not (await budget.reserve_model(Decimal("11.8"))).allowed

    asyncio.run(run())


def test_versioned_prices_and_daily_monthly_boundaries():
    now = datetime(2026, 12, 31, 16, 59, tzinfo=UTC)
    change = datetime(2026, 12, 31, 17, tzinfo=UTC)
    table = PriceTable(
        (
            Price("v1", now, "VND", per_request=Decimal("11.8")),
            Price(
                "v2",
                change,
                "VND",
                input_per_token=Decimal("0.00003"),
                output_per_token=Decimal("0.00006"),
            ),
        )
    )
    assert table.quote(now, 1, 1) == (Decimal("11.8000"), "v1")
    assert table.quote(change, 1, 1) == (Decimal("0.0001"), "v2")

    async def run():
        current = now
        ledger = BudgetLedger(now=lambda: current)
        limits = BudgetLimits(user_daily_vnd=Decimal("15"), total_monthly_vnd=Decimal("25"))
        first = TurnBudget(limits, ledger, "pm")
        second = TurnBudget(limits, ledger, "pm")
        assert (await first.reserve_model(Decimal("11.8"))).allowed
        assert not (await second.reserve_model(Decimal("11.8"))).allowed
        current = change
        assert (await second.reserve_model(Decimal("11.8"))).allowed
        assert (await first.usage()).estimated_vnd == Decimal("11.8")
        assert not (await TurnBudget(limits, ledger, "sup").reserve_model(Decimal("15"))).allowed

    asyncio.run(run())


def test_tool_identity_round_limits_and_monotonic_timeout():
    async def run():
        current = 0.0
        budget = TurnBudget(
            BudgetLimits(max_tool_calls=2, max_tool_rounds=1, timeout_ms=100),
            BudgetLedger(),
            "pm",
            monotonic=lambda: current,
        )
        assert (await budget.reserve_round()).allowed
        assert not (await budget.reserve_round()).allowed
        tool = budget.tool_attempt("call-1", "semantic-key")
        assert await tool.admit()
        assert (await tool.reserve_tool("call-1")).allowed
        assert not (await tool.reserve_tool("call-1")).allowed
        assert not (await tool.reserve_tool("unrelated")).allowed
        assert not await budget.tool_attempt("call-2", "semantic-key").admit()
        current = 0.2
        assert not (await budget.reserve_model(None)).allowed
        assert (await budget.usage()).tool_calls == 1

    asyncio.run(run())


def test_same_account_concurrent_turns_share_money_limit():
    async def run():
        ledger = BudgetLedger()
        limits = BudgetLimits(user_monthly_vnd=Decimal("10.0000"))
        budgets = [TurnBudget(limits, ledger, "pm") for _ in range(2)]
        decisions = await asyncio.gather(
            *(budget.reserve_model(Decimal("10.0000")) for budget in budgets)
        )
        assert [decision.allowed for decision in decisions] == [True, False]

    asyncio.run(run())
