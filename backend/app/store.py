"""SQLite-хранилище страниц AI Inbox."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PageStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS pages (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    blocks TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    source TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def create(
        self,
        *,
        title: str,
        summary: str,
        tags: list[str],
        blocks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        page_id = uuid.uuid4().hex[:12]
        timestamp = _now()
        prepared = []
        for block in blocks:
            item = dict(block)
            item.setdefault("id", uuid.uuid4().hex)
            item.setdefault("type", "paragraph")
            item.setdefault("text", "")
            prepared.append(item)
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO pages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    page_id,
                    title,
                    summary,
                    json.dumps(tags, ensure_ascii=False),
                    json.dumps(prepared, ensure_ascii=False),
                    timestamp,
                    timestamp,
                    "ai",
                ),
            )
        return self.get(page_id) or {}

    def get(self, page_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
        return self._row(row) if row else None

    def list_pages(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM pages ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(row) for row in rows]

    def add_chat_exchange(self, user_text: str, assistant_text: str) -> None:
        timestamp = _now()
        with self._lock, self._connect() as connection:
            connection.executemany(
                "INSERT INTO chat_messages (role, content, created_at) VALUES (?, ?, ?)",
                [
                    ("user", user_text, timestamp),
                    ("assistant", assistant_text, timestamp),
                ],
            )

    def list_chat_messages(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM (
                    SELECT id, role, content, created_at
                    FROM chat_messages
                    ORDER BY id DESC
                    LIMIT ?
                ) ORDER BY id ASC
                """,
                (limit,),
            ).fetchall()
        return [self._chat_row(row) for row in rows]

    def clear_chat_messages(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM chat_messages")

    @staticmethod
    def _chat_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "summary": row["summary"],
            "tags": json.loads(row["tags"]),
            "blocks": json.loads(row["blocks"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "source": row["source"],
        }
