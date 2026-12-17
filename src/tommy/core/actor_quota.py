"""Persistent per-verified-actor daily chat turn quota (100/day, Asia/Ho_Chi_Minh).

Cannot be reset by logout/login because accounting is keyed by verified actor_id
in SQLite with atomic BEGIN IMMEDIATE reservations and idempotency keys.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic

VN_TZ = timezone(timedelta(hours=7))


@dataclass(frozen=True, slots=True)
class QuotaDecision:
    allowed: bool
    reason: str
    used_today: int
    daily_limit: int
    remaining: int
    day_vn: str


class SQLiteActorQuota:
    """Atomic persistent actor quota: 100 chat turns/day (Asia/Ho_Chi_Minh), 10/min, 1 active."""

    def __init__(
        self,
        db_path: Path,
        *,
        daily_limit: int = 100,
        per_minute_limit: int = 10,
        now_utc: Callable[[], datetime] = lambda: datetime.now(UTC),
        mono: Callable[[], float] = monotonic,
    ) -> None:
        self.db_path = db_path
        self.daily_limit = max(1, daily_limit)
        self.per_minute_limit = max(1, per_minute_limit)
        self._now_utc = now_utc
        self._mono = mono
        self._minute_hits: dict[str, list[float]] = {}
        self._active_actors: set[str] = set()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS actor_daily_turns (
                    actor_id TEXT NOT NULL,
                    day_vn TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    PRIMARY KEY (actor_id, day_vn, idempotency_key)
                )
                """
            )

    def _day_vn(self) -> str:
        return self._now_utc().astimezone(VN_TZ).date().isoformat()

    def reserve_turn(self, actor_id: str, idempotency_key: str) -> QuotaDecision:
        day = self._day_vn()
        # 1. Per-actor concurrency guard (1 active turn/actor)
        if actor_id in self._active_actors:
            used = self.count_today(actor_id)
            return QuotaDecision(
                allowed=False,
                reason="actor_turn_in_progress",
                used_today=used,
                daily_limit=self.daily_limit,
                remaining=max(0, self.daily_limit - used),
                day_vn=day,
            )

        # 2. Per-minute sliding burst guard (10/min/actor)
        now_m = self._mono()
        hits = [t for t in self._minute_hits.get(actor_id, []) if now_m - t < 60.0]
        if len(hits) >= self.per_minute_limit:
            self._minute_hits[actor_id] = hits
            used = self.count_today(actor_id)
            return QuotaDecision(
                allowed=False,
                reason="per_minute_limit",
                used_today=used,
                daily_limit=self.daily_limit,
                remaining=max(0, self.daily_limit - used),
                day_vn=day,
            )

        # 3. Persistent atomic daily quota in SQLite (survives logout/login/restart)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            already = conn.execute(
                "SELECT 1 FROM actor_daily_turns WHERE actor_id = ? AND day_vn = ? AND idempotency_key = ?",
                (actor_id, day, idempotency_key),
            ).fetchone()
            used_row = conn.execute(
                "SELECT COUNT(*) FROM actor_daily_turns WHERE actor_id = ? AND day_vn = ?",
                (actor_id, day),
            ).fetchone()
            used = int(used_row[0]) if used_row else 0
            if already is not None:
                return QuotaDecision(
                    allowed=True,
                    reason="idempotent_replay",
                    used_today=used,
                    daily_limit=self.daily_limit,
                    remaining=max(0, self.daily_limit - used),
                    day_vn=day,
                )
            if used >= self.daily_limit:
                return QuotaDecision(
                    allowed=False,
                    reason="daily_quota_exhausted",
                    used_today=used,
                    daily_limit=self.daily_limit,
                    remaining=0,
                    day_vn=day,
                )
            conn.execute(
                "INSERT INTO actor_daily_turns (actor_id, day_vn, idempotency_key, recorded_at) VALUES (?, ?, ?, ?)",
                (actor_id, day, idempotency_key, self._now_utc().isoformat()),
            )
            used += 1

        hits.append(now_m)
        self._minute_hits[actor_id] = hits
        self._active_actors.add(actor_id)
        return QuotaDecision(
            allowed=True,
            reason="allowed",
            used_today=used,
            daily_limit=self.daily_limit,
            remaining=max(0, self.daily_limit - used),
            day_vn=day,
        )

    def release_active(self, actor_id: str) -> None:
        self._active_actors.discard(actor_id)

    def count_today(self, actor_id: str) -> int:
        day = self._day_vn()
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM actor_daily_turns WHERE actor_id = ? AND day_vn = ?",
                (actor_id, day),
            ).fetchone()
            return int(row[0]) if row else 0
