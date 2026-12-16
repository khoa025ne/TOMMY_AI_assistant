"""Persist conservative service-wide cost reservations as exact VND amounts."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal, DecimalException
from pathlib import Path

from tommy.contracts.model import BudgetDecision, BudgetLimits
from tommy.contracts.turns import Usage

from .ledger import BudgetLedger

_APPLICATION_ID = 0x544F4D42


class SQLiteBudgetLedger(BudgetLedger):
    def __init__(
        self, path: Path, *, now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        super().__init__(now=now)
        self.path = path

    def book(
        self, account: str, amount: Decimal | None, turn_total: Decimal, limits: BudgetLimits,
        *, reservation_id: str | None = None, price_version: str | None = None,
    ) -> BudgetDecision:
        if amount is None:
            decision = super().book(account, amount, turn_total, limits)
            if not decision.allowed or reservation_id is None:
                return decision
        instant = self.now()
        if instant.utcoffset() is None:
            raise ValueError("ledger clock must be timezone-aware")
        day = instant.astimezone(self._timezone).date().isoformat()
        month = day[:7]
        try:
            if not self.path.is_absolute() or self.path.is_symlink():
                raise ValueError("invalid budget ledger path")
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.execute("PRAGMA synchronous = FULL")
                db.execute("BEGIN IMMEDIATE")
                self._initialize(db)
                latest = db.execute("SELECT day FROM budget_clock WHERE id = 1").fetchone()
                if latest and day < latest[0]:
                    return BudgetDecision(allowed=False, reason="clock_regressed")
                if reservation_id is not None and db.execute(
                    "SELECT 1 FROM budget_attempt WHERE reservation_id = ?", (reservation_id,),
                ).fetchone():
                    return BudgetDecision(allowed=False, reason="duplicate_reservation")
                keys = (("user_day", account, day), ("user_month", account, month), ("total_month", "", month))
                totals = []
                charge = amount if amount is not None else Decimal(0)
                for key in keys:
                    previous = db.execute(
                        "SELECT amount FROM budget_total WHERE kind = ? AND account = ? AND period = ?", key,
                    ).fetchone()
                    totals.append((Decimal(previous[0]) if previous else Decimal(0)) + charge)
                for reason, cap, proposed in (
                    ("turn_vnd", limits.max_vnd, turn_total + charge),
                    ("daily_vnd", limits.user_daily_vnd, totals[0]),
                    ("monthly_vnd", limits.user_monthly_vnd, totals[1]),
                    ("total_vnd", limits.total_monthly_vnd, totals[2]),
                ):
                    if cap is not None and proposed > cap:
                        return BudgetDecision(allowed=False, reason=reason)
                db.executemany(
                    """INSERT INTO budget_total VALUES (?, ?, ?, ?)
                       ON CONFLICT(kind, account, period) DO UPDATE SET amount = excluded.amount""",
                    ((*key, str(total)) for key, total in zip(keys, totals, strict=True)),
                )
                db.execute(
                    "INSERT INTO budget_clock VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET day = excluded.day", (day,),
                )
                if reservation_id is not None:
                    db.execute(
                        """INSERT INTO budget_attempt (reservation_id, day, estimated_vnd, price_version)
                           VALUES (?, ?, ?, ?)""",
                        (reservation_id, day, str(amount) if amount is not None else None, price_version),
                    )
        except (OSError, ValueError, sqlite3.Error, DecimalException):
            return BudgetDecision(allowed=False, reason="ledger_unavailable")
        return BudgetDecision(allowed=True, reason="allowed")

    def settle(self, reservation_id: str, outcome: Usage) -> None:
        try:
            if not self.path.is_absolute() or self.path.is_symlink():
                return
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=2)) as db, db:
                db.execute("PRAGMA synchronous = FULL")
                db.execute("BEGIN IMMEDIATE")
                self._initialize(db)
                db.execute(
                    """UPDATE budget_attempt SET reported_vnd = ?, outcome = ?
                       WHERE reservation_id = ? AND outcome IS NULL""",
                    (
                        str(outcome.reported_vnd) if outcome.reported_vnd is not None else None,
                        "success" if outcome.model_successes else "failure",
                        reservation_id,
                    ),
                )
        except (OSError, ValueError, sqlite3.Error):
            # The committed estimate stays reserved if an outcome cannot be persisted.
            return

    @staticmethod
    def _initialize(db: sqlite3.Connection) -> None:
        application_id = db.execute("PRAGMA application_id").fetchone()[0]
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if (application_id, version) == (_APPLICATION_ID, 2):
            return
        if (application_id, version) != (_APPLICATION_ID, 1):
            if application_id or version or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("unrecognized budget ledger")
            db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            db.execute("CREATE TABLE budget_clock (id INTEGER PRIMARY KEY, day TEXT NOT NULL) STRICT")
            db.execute("""CREATE TABLE budget_total (
                kind TEXT NOT NULL, account TEXT NOT NULL, period TEXT NOT NULL, amount TEXT NOT NULL,
                PRIMARY KEY (kind, account, period)
            ) STRICT""")
        db.execute("""CREATE TABLE budget_attempt (
            reservation_id TEXT PRIMARY KEY NOT NULL,
            day TEXT NOT NULL,
            estimated_vnd TEXT,
            price_version TEXT,
            reported_vnd TEXT,
            outcome TEXT CHECK (outcome IN ('success', 'failure'))
        ) STRICT""")
        db.execute("PRAGMA user_version = 2")
