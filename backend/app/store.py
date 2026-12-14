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
