"""Persistent per-actor, per-project conversation history for LIVE RoadGuard sessions.

Strictly isolated by verified actor_id and project_id:
- Never exposes conversations belonging to another actor.
- Deterministic title generation (zero extra model calls).
- Supports list, search, detail, rename, and delete.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def deterministic_title(first_message: str) -> str:
    """Create a clean Vietnamese title from the first user message without an LLM call."""
    cleaned = " ".join(first_message.strip().split())
    if not cleaned:
        return "Hội thoại mới"
    if len(cleaned) <= 56:
        return cleaned
    cut = cleaned[:56].rsplit(" ", 1)[0].strip()
    return (cut or cleaned[:56]) + "…"


class SQLiteLiveHistoryStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS live_conversations (
                    conversation_id TEXT PRIMARY KEY,
                    actor_id TEXT NOT NULL,
                    project_id TEXT,
                    mode TEXT NOT NULL,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_live_conv_actor_updated
                ON live_conversations (actor_id, updated_at DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS live_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES live_conversations(conversation_id) ON DELETE CASCADE,
                    turn_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    status TEXT,
                    response_origin TEXT,
                    citations_json TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )

    def record_turn(
        self,
        *,
        actor_id: str,
        project_id: str | None,
        conversation_id: str,
        turn_id: str,
        mode: str,
        user_message: str,
        assistant_message: str,
        status: str,
        response_origin: str,
        citations: list[dict[str, str]],
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            existing = conn.execute(
                "SELECT actor_id FROM live_conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO live_conversations
                        (conversation_id, actor_id, project_id, mode, title, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conversation_id,
                        actor_id,
                        project_id,
                        mode,
                        deterministic_title(user_message),
                        now,
                        now,
                    ),
                )
            elif existing["actor_id"] != actor_id:
                raise PermissionError("conversation belongs to another actor")
            else:
                conn.execute(
                    "UPDATE live_conversations SET updated_at = ?, project_id = COALESCE(project_id, ?) WHERE conversation_id = ?",
                    (now, project_id, conversation_id),
                )

            conn.execute(
                """
                INSERT INTO live_messages
                    (conversation_id, turn_id, role, content, status, response_origin, citations_json, created_at)
                VALUES (?, ?, 'user', ?, NULL, NULL, NULL, ?)
                """,
                (conversation_id, turn_id, user_message, now),
            )
            conn.execute(
                """
                INSERT INTO live_messages
                    (conversation_id, turn_id, role, content, status, response_origin, citations_json, created_at)
                VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    turn_id,
                    assistant_message,
                    status,
                    response_origin,
                    json.dumps(citations, ensure_ascii=False),
                    now,
                ),
            )

    def list_conversations(
        self,
        actor_id: str,
        *,
        project_id: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT conversation_id, project_id, mode, title, created_at, updated_at
            FROM live_conversations
            WHERE actor_id = ?
        """
        params: list[Any] = [actor_id]
        if project_id:
            sql += " AND (project_id = ? OR project_id IS NULL)"
            params.append(project_id)
        if query and query.strip():
            sql += " AND lower(title) LIKE ?"
            params.append(f"%{query.strip().lower()}%")
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(limit, 100)))
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_conversation(self, actor_id: str, conversation_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            conv = conn.execute(
                """
                SELECT conversation_id, project_id, mode, title, created_at, updated_at
                FROM live_conversations
                WHERE conversation_id = ? AND actor_id = ?
                """,
                (conversation_id, actor_id),
            ).fetchone()
            if conv is None:
                return None
            msgs = conn.execute(
                """
                SELECT turn_id, role, content, status, response_origin, citations_json, created_at
                FROM live_messages
                WHERE conversation_id = ?
                ORDER BY id ASC
                """,
                (conversation_id,),
            ).fetchall()
        formatted: list[dict[str, Any]] = []
        for m in msgs:
            cits = []
            if m["citations_json"]:
                try:
                    cits = json.loads(m["citations_json"])
                except ValueError:
                    cits = []
            formatted.append(
                {
                    "turn_id": m["turn_id"],
                    "role": m["role"],
                    "content": m["content"],
                    "status": m["status"],
                    "response_origin": m["response_origin"],
                    "citations": cits,
                    "created_at": m["created_at"],
                }
            )
        return {**dict(conv), "messages": formatted}

    def rename_conversation(self, actor_id: str, conversation_id: str, new_title: str) -> bool:
        cleaned = " ".join(new_title.strip().split())[:100]
        if not cleaned:
            return False
        now = datetime.now(UTC).isoformat()
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE live_conversations
                SET title = ?, updated_at = ?
                WHERE conversation_id = ? AND actor_id = ?
                """,
                (cleaned, now, conversation_id, actor_id),
            )
            return cur.rowcount > 0

    def delete_conversation(self, actor_id: str, conversation_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM live_conversations WHERE conversation_id = ? AND actor_id = ?",
                (conversation_id, actor_id),
            )
            return cur.rowcount > 0
