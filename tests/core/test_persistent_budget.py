import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from tommy.contracts.model import BudgetLimits
from tommy.contracts.turns import Usage
from tommy.core.budget.ledger import TurnBudget
from tommy.core.budget.persistent import SQLiteBudgetLedger


def test_budget_cap_shared_by_workers_and_reopened_ledger(tmp_path: Path) -> None:
    path = tmp_path / "model-budget.db"
    now = datetime(2026, 12, 16, tzinfo=UTC)
    limits = BudgetLimits(user_daily_vnd=Decimal("0.6"), total_monthly_vnd=Decimal("0.6"))

    def book(account: str, at: datetime = now):
        return SQLiteBudgetLedger(path, now=lambda: at).book(account, Decimal("0.6"), Decimal(0), limits)

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(book, ["demo-pm", "demo-sup"]))
    assert sum(result.allowed for result in results) == 1
    assert book("other-account").reason == "total_vnd"
    assert book("other-account", datetime(2027, 1, 1, tzinfo=UTC)).allowed
    assert book("other-account").reason == "clock_regressed"


def test_budget_unknown_price_does_not_book_or_create_database(tmp_path: Path) -> None:
    path = tmp_path / "model-budget.db"
    ledger = SQLiteBudgetLedger(path)
    result = ledger.book("demo-pm", None, Decimal(0), BudgetLimits(user_daily_vnd=Decimal(10)))
    assert result.reason == "unknown_price"
    assert not path.exists()


def test_model_attempt_settles_once_and_keeps_cancellation_reserved(tmp_path: Path) -> None:
    path = tmp_path / "model-budget.db"
    limits = BudgetLimits(total_monthly_vnd=Decimal("4.0001"))

    async def run() -> None:
        ledger = SQLiteBudgetLedger(path)
        turn = TurnBudget(limits, ledger, "demo-pm")
        attempt = turn.model_attempt(Decimal("1.0001"), "fixture-price")
        assert (await attempt.reserve_model(None)).allowed
        assert not (await attempt.reserve_model(None)).allowed
        attempt.finish(Usage(model_attempts=1, model_successes=1, reported_vnd=Decimal("0.75")))
        attempt.finish(Usage(model_attempts=1, model_failures=1, reported_vnd=Decimal("1")))
        pending = turn.model_attempt(Decimal("3.0"), "fixture-price")
        assert (await pending.reserve_model(None)).allowed
        turn.cancel()
        turn.fail_pending()
        pending.finish(Usage(model_attempts=1, model_successes=1, reported_vnd=Decimal("1")))
        assert (await turn.model_attempt(Decimal(0), None).reserve_model(None)).reason == "cancelled"

    asyncio.run(run())
    with closing(sqlite3.connect(path)) as database:
        assert database.execute("""
            SELECT estimated_vnd, price_version, reported_vnd, outcome FROM budget_attempt
            ORDER BY rowid
        """).fetchall() == [
            ("1.0001", "fixture-price", "0.75", "success"),
            ("3.0", "fixture-price", None, "failure"),
        ]
    ledger = SQLiteBudgetLedger(path)
    assert ledger.book("demo-sup", Decimal("0.0001"), Decimal(0), limits).reason == "total_vnd"


def test_version_one_totals_remain_reserved_after_ledger_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "model-budget.db"
    instant = datetime(2026, 12, 16, tzinfo=UTC)
    with closing(sqlite3.connect(path)) as database, database:
        database.executescript("""
            PRAGMA application_id = 1414483266;
            PRAGMA user_version = 1;
            CREATE TABLE budget_clock (id INTEGER PRIMARY KEY, day TEXT NOT NULL) STRICT;
            CREATE TABLE budget_total (
                kind TEXT NOT NULL, account TEXT NOT NULL, period TEXT NOT NULL, amount TEXT NOT NULL,
                PRIMARY KEY (kind, account, period)
            ) STRICT;
            INSERT INTO budget_clock VALUES (1, '2026-12-16');
            INSERT INTO budget_total VALUES ('total_month', '', '2026-12', '5.5');
        """)

    ledger = SQLiteBudgetLedger(path, now=lambda: instant)
    limits = BudgetLimits(total_monthly_vnd=Decimal("6.0"))
    assert ledger.book("demo-pm", Decimal("0.6"), Decimal(0), limits).reason == "total_vnd"
    assert ledger.book(
        "demo-pm", Decimal("0.5"), Decimal(0), limits, reservation_id="old-ledger",
    ).allowed
    same_path = SQLiteBudgetLedger(path, now=lambda: instant)
    assert same_path.book(
        "demo-pm", Decimal("0.5"), Decimal(0), limits, reservation_id="old-ledger",
    ).reason == "duplicate_reservation"
    same_path.settle("old-ledger", Usage(model_attempts=1, model_failures=1))
    with closing(sqlite3.connect(path)) as database:
        assert database.execute("PRAGMA user_version").fetchone() == (2,)
        assert database.execute("SELECT outcome, reported_vnd FROM budget_attempt").fetchone() == (
            "failure", None,
        )
