"""SQLite-хранилище страниц AI Inbox."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .privacy import redact


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class Conflict(Exception):
    """Пользователь подтвердил неактуальную версию данных."""


class PageStore:
    def __init__(self, path: Path, owner: str = "") -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.owner = hashlib.sha256(owner.encode()).hexdigest()
        with self._write() as connection:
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

            connection.execute("CREATE TABLE IF NOT EXISTS generations (owner TEXT PRIMARY KEY, rev INTEGER)")
            connection.execute("INSERT OR IGNORE INTO generations VALUES (?,0)", (self.owner,))
            for table in ("pages", "chat_messages"):
                columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                if "owner" not in columns:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN owner TEXT")
                if table == "chat_messages" and "meta" not in columns:
                    connection.execute("ALTER TABLE chat_messages ADD COLUMN meta TEXT NOT NULL DEFAULT '{}'")
                if owner:
                    # Старая установка обслуживала ровно один аккаунт.
                    connection.execute(f"UPDATE {table} SET owner=? WHERE owner IS NULL", (self.owner,))
            connection.execute("""CREATE TABLE IF NOT EXISTS proposals (
                id TEXT PRIMARY KEY, owner TEXT UNIQUE, message_id INTEGER, expires INTEGER,
                page_id TEXT, preview TEXT, payload TEXT)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS ai_events (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, owner TEXT NOT NULL,
                kind TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                tools TEXT NOT NULL DEFAULT '[]',
                error_type TEXT, retries INTEGER NOT NULL DEFAULT 0,
                request_id TEXT)""")
            connection.execute("""CREATE INDEX IF NOT EXISTS idx_ai_events_owner_time
                ON ai_events(owner, created_at)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS watch_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
                created_at TEXT NOT NULL, kind TEXT NOT NULL, period TEXT NOT NULL,
                text TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
                channel TEXT NOT NULL DEFAULT 'in_app', delivered INTEGER NOT NULL DEFAULT 0,
                delivery_error TEXT)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS watch_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
                created_at TEXT NOT NULL, kind TEXT NOT NULL, severity TEXT NOT NULL,
                message TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
                channel TEXT NOT NULL DEFAULT 'in_app', delivered INTEGER NOT NULL DEFAULT 0,
                delivery_error TEXT)""")
            connection.execute("""CREATE TABLE IF NOT EXISTS watch_state (
                owner TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                PRIMARY KEY(owner, key))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS ai_cache (
                owner TEXT NOT NULL, key TEXT NOT NULL, kind TEXT NOT NULL,
                model TEXT NOT NULL, created_at TEXT NOT NULL, expires_at REAL NOT NULL,
                value TEXT NOT NULL, unit_tokens INTEGER NOT NULL DEFAULT 0,
                unit_cost_usd REAL NOT NULL DEFAULT 0, hits INTEGER NOT NULL DEFAULT 0,
                saved_tokens_total INTEGER NOT NULL DEFAULT 0,
                saved_cost_total REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(owner, key))""")
            connection.execute("""CREATE TABLE IF NOT EXISTS request_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
                created_at TEXT NOT NULL, endpoint TEXT NOT NULL,
                outcome TEXT NOT NULL, reason TEXT)""")
            connection.execute("""CREATE INDEX IF NOT EXISTS idx_request_log_owner_time
                ON request_log(owner, created_at)""")
            event_columns = {row[1] for row in connection.execute("PRAGMA table_info(ai_events)")}
            if "queue_ms" not in event_columns:
                connection.execute("ALTER TABLE ai_events ADD COLUMN queue_ms INTEGER NOT NULL DEFAULT 0")
            connection.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                owner UNINDEXED, page_id UNINDEXED, title, fragment, tokenize='unicode61')""")
            # Старые фрагменты могли содержать незамаскированные поля JSON.
            # Обновляем производные данные одного владельца, не меняя оригиналы.
            connection.execute("""CREATE TABLE IF NOT EXISTS fts_versions (
                owner TEXT PRIMARY KEY, version INTEGER NOT NULL)""")
            if not connection.execute("SELECT 1 FROM fts_versions WHERE owner=? AND version>=1",
                                      (self.owner,)).fetchone():
                connection.execute("DELETE FROM notes_fts WHERE owner=?", (self.owner,))
                connection.execute("DELETE FROM ai_cache WHERE owner=? AND kind='chat'", (self.owner,))
                connection.execute("INSERT OR REPLACE INTO fts_versions VALUES (?,1)", (self.owner,))
            for row in connection.execute("""SELECT * FROM pages WHERE owner=? AND id NOT IN
                    (SELECT page_id FROM notes_fts WHERE owner=?)""", (self.owner, self.owner)):
                self._index(connection, self._row(row))

    @contextmanager
    def _write(self):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _index(self, db, page):
        key = (self.owner, page["id"])
        db.execute("DELETE FROM notes_fts WHERE owner=? AND page_id=?", key)
        archived = any(b.get("decision", {}).get("superseded_by") for b in page["blocks"])
        parts = [] if archived else [page["summary"], " ".join(page["tags"])]
        for block in page["blocks"]:
            if block["type"] == "task":
                status = "Готово" if block.get("checked") else "Открыто"
                parts.append(f'{status}: {block["text"]}')
            elif not archived and block["type"] != "heading":
                parts.append(block["text"])
        if archived and not parts:
            return
        text = "\n".join(dict.fromkeys(filter(None, parts))) or page["title"]
        text = redact(text)
        db.executemany("INSERT INTO notes_fts VALUES (?,?,?,?)", [
            (*key, "Задачи" if archived else redact(page["title"]), text[i:i+600])
            for i in range(0, len(text), 520)
        ])

    def retrieve(self, query: str, limit: int = 4, *, page_ids: list[str] | None = None) -> list[dict]:
        words = re.findall(r"[^\W_]+", query.lower())
        skip = {"что", "как", "где", "для", "когда", "это", "про", "мне", "найди", "какие", "было", "или"}
        tokens = [w for w in dict.fromkeys(words) if w not in skip and (len(w) > 1 or w.isdigit())][:16]
        if not tokens:
            return []
        match = " OR ".join(f'"{w}"*' for w in tokens)
        scope = ""
        if page_ids is not None:
            if not page_ids:
                return []
            scope = " AND f.page_id IN (" + ",".join("?" for _ in page_ids) + ")"
        with self._connect() as db:
            rows = db.execute("""SELECT f.page_id, f.title, f.fragment, p.updated_at
                FROM notes_fts AS f JOIN pages AS p ON p.id=f.page_id AND p.owner=f.owner
                WHERE f.owner=? AND notes_fts MATCH ?""" + scope + " ORDER BY rank LIMIT ?",
                (self.owner, match, *(page_ids or []), limit))
            return [dict(row) for row in rows]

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
        generation: int | None = None,
    ) -> dict[str, Any]:
        with self._write() as db:
            self._check_generation(db, generation)
            return self._insert(db, title, summary, tags, blocks)

    def _insert(self, db, title, summary, tags, blocks):
        page_id = uuid.uuid4().hex[:12]
        timestamp = _now()
        prepared = [{"id": uuid.uuid4().hex, **block} for block in blocks]
        db.execute("""INSERT INTO pages (id,title,summary,tags,blocks,created_at,updated_at,source,owner)
            VALUES (?,?,?,?,?,?,?,?,?)""", (page_id, title, summary, json.dumps(tags),
            json.dumps(prepared), timestamp, timestamp, "ai", self.owner))
        page = self._fetch(db, page_id)
        self._index(db, page)
        return page

    def _fetch(self, db, page_id):
        row = db.execute("SELECT * FROM pages WHERE id=? AND owner=?", (page_id, self.owner)).fetchone()
        return self._row(row) if row else None

    def get(self, page_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            return self._fetch(db, page_id)

    def list_pages(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM pages WHERE owner=? ORDER BY updated_at DESC LIMIT ?",
                              (self.owner, limit))
            return [self._row(row) for row in rows]

    def generation(self):
        with self._connect() as db:
            return db.execute("SELECT rev FROM generations WHERE owner=?", (self.owner,)).fetchone()[0]

    def _check_generation(self, db, rev):
        if rev is not None and not db.execute("SELECT 1 FROM generations WHERE owner=? AND rev=?",
                                              (self.owner, rev)).fetchone():
            raise Conflict

    def _current(self, db, page_id, version):
        page = self._fetch(db, page_id)
        if not page or version != page["updated_at"]:
            raise Conflict
        return page

    def _save(self, db, page):
        page["updated_at"] = _now()
        db.execute("""UPDATE pages SET title=?,summary=?,tags=?,blocks=?,updated_at=?
                      WHERE id=? AND owner=?""", (page["title"], page["summary"], json.dumps(page["tags"]),
                      json.dumps(page["blocks"]), page["updated_at"], page["id"], self.owner))
        self._index(db, page)

    def remove(self, page_id, version, task_id=None):
        with self._write() as db:
            page = self._current(db, page_id, version)
            db.execute("DELETE FROM proposals WHERE owner=? AND page_id=?", (self.owner, page_id))
            if task_id is not None:
                task = next((b for b in page["blocks"] if b["type"] == "task" and b["id"] == task_id), None)
                if not task:
                    raise Conflict
                page["blocks"].remove(task)
                # Старый mock склеивал строки пробелами: граница задачи — следующий маркер или конец.
                summary = page["summary"]
                paragraph = next((b for b in page["blocks"] if b["type"] == "paragraph" and b["text"] == summary), None)
                if paragraph:
                    marker = r"(?:[-*]\s*)?(?:\[\s?\]\s*)?(?i:todo|задача)\s*[:-]\s*"
                    pattern = rf"(?:^| ){marker}{re.escape(task['text'])}(?=$| {marker})"
                    cleaned, count = re.subn(pattern, "", summary, count=1)
                    if count:
                        page["summary"] = paragraph["text"] = cleaned.lstrip(" ")
                        if not page["summary"]:
                            page["blocks"].remove(paragraph)
                self._save(db, page)
            else:
                db.execute("DELETE FROM notes_fts WHERE owner=? AND page_id=?", (self.owner, page_id))
                db.execute("DELETE FROM pages WHERE owner=? AND id=?", (self.owner, page_id))
            db.execute("UPDATE generations SET rev=rev+1 WHERE owner=?", (self.owner,))

    def _message(self, db, role, content, meta=None):
        return db.execute("""INSERT INTO chat_messages (role,content,created_at,owner,meta)
            VALUES (?,?,?,?,?)""", (role, content, _now(), self.owner, json.dumps(meta or {}))).lastrowid

    def add_chat_exchange(self, user_text, assistant_text, *, generation=None, meta=None, proposal=None):
        with self._write() as db:
            self._check_generation(db, generation)
            self._message(db, "user", user_text)
            mid = self._message(db, "assistant", assistant_text, meta)
            # У владельца только один активный черновик. Новая реплика отменяет старый.
            db.execute("DELETE FROM proposals WHERE owner=?", (self.owner,))
            if proposal:
                action = {"id": uuid.uuid4().hex, "preview": proposal["preview"]}
                db.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?)", (
                    action["id"], self.owner, mid, int(time.time()) + 600,
                    proposal.get("page_id"), action["preview"], json.dumps(proposal)))
                return action

    def decide(self, action_id, approve):
        with self._write() as db:
            row = db.execute("SELECT * FROM proposals WHERE owner=? AND id=? AND expires>?",
                             (self.owner, action_id, time.time())).fetchone()
            if row is None:
                raise Conflict
            proposal = json.loads(row["payload"])
            db.execute("DELETE FROM proposals WHERE owner=?", (self.owner,))
            page = None
            if approve:
                changes = proposal["changes"]
                if proposal["name"] in {"create_page", "create_pages"}:
                    items = changes.get("pages") if proposal["name"] == "create_pages" else [changes]
                    created = [self._insert(db, **item) for item in (items or [])]
                    page = created[0] if created else None
                    reply = (
                        f"Создано заметок: {len(created)}."
                        if len(created) > 1
                        else "Изменения сохранены."
                    )
                else:
                    page = self._current(db, row["page_id"], proposal["version"])
                    page.update(changes)
                    self._save(db, page)
                    reply = "Изменения сохранены."
                db.execute("UPDATE generations SET rev=rev+1 WHERE owner=?", (self.owner,))
            else:
                reply = "Отменено. Данные не изменены."
            receipt_id = self._message(db, "assistant", reply)
            return reply, page, proposal, receipt_id

    def annotate_receipt(self, receipt_id, content):
        # Не восстанавливаем историю, если её очистили, пока модель отвечала.
        with self._write() as db:
            db.execute("UPDATE chat_messages SET content=? WHERE owner=? AND id=? AND role='assistant'",
                       (content, self.owner, receipt_id))

    def list_chat_messages(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("""SELECT * FROM (
                SELECT m.id, m.role, m.content, m.created_at, m.meta, p.id AS action_id, p.preview
                FROM chat_messages m LEFT JOIN proposals p
                ON p.owner=m.owner AND p.message_id=m.id AND p.expires>?
                WHERE m.owner=? ORDER BY m.id DESC LIMIT ?) ORDER BY id ASC""",
                (time.time(), self.owner, limit))
            return [self._chat_row(row) for row in rows]

    def clear_chat_messages(self, *, workspace=False) -> None:
        with self._write() as connection:
            connection.execute("DELETE FROM proposals WHERE owner=?", (self.owner,))
            if workspace:
                connection.execute("DELETE FROM notes_fts WHERE owner=?", (self.owner,))
                connection.execute("DELETE FROM pages WHERE owner=?", (self.owner,))
            connection.execute("UPDATE generations SET rev=rev+1 WHERE owner=?", (self.owner,))
            connection.execute("DELETE FROM chat_messages WHERE owner=?", (self.owner,))
            if workspace:
                connection.execute("DELETE FROM ai_cache WHERE owner=?", (self.owner,))
            else:
                connection.execute("DELETE FROM ai_cache WHERE owner=? AND kind='chat'", (self.owner,))

    @staticmethod
    def _chat_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            **json.loads(row["meta"]),
            **({"action": {"id": row["action_id"], "preview": row["preview"]}} if row["action_id"] else {}),
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
        }

    # ---------- мониторинг и наблюдатель ----------

    def record_ai_event(self, event: dict[str, Any]) -> dict[str, Any]:
        """Сохранить служебные метрики одного запроса к модели (без текста)."""
        tools = event.get("tools") or []
        if not isinstance(tools, list):
            tools = []
        row = {
            "id": str(event.get("id") or uuid.uuid4().hex),
            "created_at": str(event.get("created_at") or _now()),
            "kind": str(event.get("kind") or "chat")[:40],
            "model": str(event.get("model") or "")[:120],
            "status": str(event.get("status") or "ok")[:20],
            "prompt_tokens": max(0, int(event.get("prompt_tokens") or 0)),
            "completion_tokens": max(0, int(event.get("completion_tokens") or 0)),
            "total_tokens": max(0, int(event.get("total_tokens") or 0)),
            "cost_usd": max(0.0, float(event.get("cost_usd") or 0.0)),
            "duration_ms": max(0, int(event.get("duration_ms") or 0)),
            "tools": json.dumps([str(t)[:80] for t in tools], ensure_ascii=False),
            "error_type": (str(event.get("error_type"))[:80] if event.get("error_type") else None),
            "retries": max(0, int(event.get("retries") or 0)),
            "queue_ms": max(0, int(event.get("queue_ms") or 0)),
            "request_id": (str(event.get("request_id"))[:64] if event.get("request_id") else None),
        }
        with self._write() as db:
            db.execute(
                """INSERT INTO ai_events
                   (id, created_at, owner, kind, model, status, prompt_tokens,
                    completion_tokens, total_tokens, cost_usd, duration_ms, tools,
                    error_type, retries, queue_ms, request_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["id"], row["created_at"], self.owner, row["kind"], row["model"],
                    row["status"], row["prompt_tokens"], row["completion_tokens"],
                    row["total_tokens"], row["cost_usd"], row["duration_ms"],
                    row["tools"], row["error_type"], row["retries"], row["queue_ms"],
                    row["request_id"],
                ),
            )
        return {**row, "tools": tools}

    def list_ai_events(self, *, since: str | None = None, limit: int = 5000) -> list[dict[str, Any]]:
        with self._connect() as db:
            if since:
                rows = db.execute(
                    """SELECT * FROM ai_events WHERE owner=? AND created_at>=?
                       ORDER BY created_at ASC LIMIT ?""",
                    (self.owner, since, max(1, int(limit))),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM ai_events WHERE owner=? ORDER BY created_at ASC LIMIT ?",
                    (self.owner, max(1, int(limit))),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["tools"] = json.loads(item.get("tools") or "[]")
            except ValueError:
                item["tools"] = []
            result.append(item)
        return result

    def add_watch_report(
        self,
        *,
        kind: str,
        period: str,
        text: str,
        payload: dict[str, Any],
        channel: str = "in_app",
        delivered: bool = False,
        delivery_error: str | None = None,
    ) -> dict[str, Any]:
        with self._write() as db:
            cursor = db.execute(
                """INSERT INTO watch_reports
                   (owner, created_at, kind, period, text, payload, channel, delivered, delivery_error)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    self.owner, _now(), kind, period, text, json.dumps(payload, ensure_ascii=False),
                    channel, int(bool(delivered)), delivery_error,
                ),
            )
            row = db.execute("SELECT * FROM watch_reports WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._watch_row(row)

    def list_watch_reports(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM watch_reports WHERE owner=? ORDER BY id DESC LIMIT ?""",
                (self.owner, min(max(1, int(limit)), 100)),
            ).fetchall()
        return [self._watch_row(row) for row in rows]

    def add_watch_alert(
        self,
        *,
        kind: str,
        severity: str,
        message: str,
        payload: dict[str, Any],
        channel: str = "in_app",
        delivered: bool = False,
        delivery_error: str | None = None,
    ) -> dict[str, Any]:
        with self._write() as db:
            cursor = db.execute(
                """INSERT INTO watch_alerts
                   (owner, created_at, kind, severity, message, payload, channel, delivered, delivery_error)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    self.owner, _now(), kind, severity, message,
                    json.dumps(payload, ensure_ascii=False), channel,
                    int(bool(delivered)), delivery_error,
                ),
            )
            row = db.execute("SELECT * FROM watch_alerts WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._watch_row(row)

    def list_watch_alerts(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM watch_alerts WHERE owner=? ORDER BY id DESC LIMIT ?""",
                (self.owner, min(max(1, int(limit)), 100)),
            ).fetchall()
        return [self._watch_row(row) for row in rows]

    def get_watch_state(self, key: str) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM watch_state WHERE owner=? AND key=?", (self.owner, key)
            ).fetchone()
        return str(row["value"]) if row else None

    def set_watch_state(self, key: str, value: str) -> None:
        with self._write() as db:
            db.execute(
                """INSERT INTO watch_state(owner, key, value) VALUES (?,?,?)
                   ON CONFLICT(owner, key) DO UPDATE SET value=excluded.value""",
                (self.owner, key, value),
            )

    # ---------- кэш и лимиты (урок 34) ----------

    def cache_get(self, key: str, kind: str | None = None) -> dict[str, Any] | None:
        now = time.time()
        with self._write() as db:
            row = db.execute(
                "SELECT * FROM ai_cache WHERE owner=? AND key=?", (self.owner, key)
            ).fetchone()
            if row is None:
                return None
            if kind and row["kind"] != kind:
                return None
            if float(row["expires_at"]) <= now:
                db.execute("DELETE FROM ai_cache WHERE owner=? AND key=?", (self.owner, key))
                return None
            db.execute(
                """UPDATE ai_cache SET hits=hits+1,
                   saved_tokens_total=saved_tokens_total+unit_tokens,
                   saved_cost_total=saved_cost_total+unit_cost_usd
                   WHERE owner=? AND key=?""",
                (self.owner, key),
            )
        try:
            value = json.loads(row["value"])
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def cache_put(
        self,
        key: str,
        *,
        kind: str,
        model: str,
        value: dict[str, Any],
        ttl_s: float,
        unit_tokens: int = 0,
        unit_cost_usd: float = 0.0,
    ) -> None:
        if ttl_s <= 0:
            return
        with self._write() as db:
            db.execute(
                """INSERT INTO ai_cache
                   (owner, key, kind, model, created_at, expires_at, value,
                    unit_tokens, unit_cost_usd)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(owner, key) DO UPDATE SET
                     kind=excluded.kind, model=excluded.model,
                     created_at=excluded.created_at, expires_at=excluded.expires_at,
                     value=excluded.value, unit_tokens=excluded.unit_tokens,
                     unit_cost_usd=excluded.unit_cost_usd""",
                (
                    self.owner, key, kind, model, _now(), time.time() + float(ttl_s),
                    json.dumps(value, ensure_ascii=False), max(0, int(unit_tokens)),
                    max(0.0, float(unit_cost_usd)),
                ),
            )

    def cache_stats(self, since: str | None = None) -> dict[str, Any]:
        with self._connect() as db:
            if since:
                row = db.execute(
                    """SELECT COALESCE(SUM(hits),0) AS hits,
                       COALESCE(SUM(saved_tokens_total),0) AS saved_tokens,
                       COALESCE(SUM(saved_cost_total),0) AS saved_cost_usd,
                       COUNT(*) AS entries
                       FROM ai_cache WHERE owner=? AND created_at>=?""",
                    (self.owner, since),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT COALESCE(SUM(hits),0) AS hits,
                       COALESCE(SUM(saved_tokens_total),0) AS saved_tokens,
                       COALESCE(SUM(saved_cost_total),0) AS saved_cost_usd,
                       COUNT(*) AS entries
                       FROM ai_cache WHERE owner=?""",
                    (self.owner,),
                ).fetchone()
        return {
            "hits": int(row["hits"] or 0),
            "saved_tokens": int(row["saved_tokens"] or 0),
            "saved_cost_usd": round(float(row["saved_cost_usd"] or 0.0), 6),
            "entries": int(row["entries"] or 0),
        }

    def daily_cost_usd(self) -> float:
        start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat(timespec="microseconds")
        with self._connect() as db:
            row = db.execute(
                "SELECT COALESCE(SUM(cost_usd),0) AS cost FROM ai_events WHERE owner=? AND created_at>=?",
                (self.owner, start),
            ).fetchone()
        return round(float(row["cost"] or 0.0), 6)

    def requests_today(self) -> int:
        start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat(timespec="microseconds")
        with self._connect() as db:
            row = db.execute(
                """SELECT COUNT(*) AS count FROM request_log
                   WHERE owner=? AND created_at>=? AND outcome='allowed'""",
                (self.owner, start),
            ).fetchone()
        return int(row["count"] or 0)

    def reserve_request(
        self, *, user_daily_limit: int, daily_budget_usd: float, endpoint: str
    ) -> tuple[bool, str | None, int]:
        """Проверить лимиты и записать запрос атомарно. Возвращает (allowed, reason, retry_after)."""
        now = datetime.now(timezone.utc)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="microseconds")
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        retry_after = max(1, int((tomorrow - now).total_seconds()))
        with self._write() as db:
            count = db.execute(
                """SELECT COUNT(*) FROM request_log
                   WHERE owner=? AND created_at>=? AND outcome='allowed'""",
                (self.owner, start),
            ).fetchone()[0]
            if user_daily_limit > 0 and count >= user_daily_limit:
                db.execute(
                    "INSERT INTO request_log(owner,created_at,endpoint,outcome,reason) VALUES (?,?,?,?,?)",
                    (self.owner, _now(), endpoint[:80], "limited", "user_daily_limit"),
                )
                return False, "user_daily_limit", retry_after
            cost = db.execute(
                "SELECT COALESCE(SUM(cost_usd),0) FROM ai_events WHERE owner=? AND created_at>=?",
                (self.owner, start),
            ).fetchone()[0]
            if daily_budget_usd > 0 and float(cost) >= daily_budget_usd:
                db.execute(
                    "INSERT INTO request_log(owner,created_at,endpoint,outcome,reason) VALUES (?,?,?,?,?)",
                    (self.owner, _now(), endpoint[:80], "limited", "daily_budget"),
                )
                return False, "daily_budget", retry_after
            db.execute(
                "INSERT INTO request_log(owner,created_at,endpoint,outcome) VALUES (?,?,?,?)",
                (self.owner, _now(), endpoint[:80], "allowed"),
            )
        return True, None, 0

    def limits_status(self, *, user_daily_limit: int, daily_budget_usd: float) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="microseconds")
        tomorrow = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        with self._connect() as db:
            used = db.execute(
                """SELECT COUNT(*) FROM request_log
                   WHERE owner=? AND created_at>=? AND outcome='allowed'""",
                (self.owner, start),
            ).fetchone()[0]
            limited = db.execute(
                """SELECT COUNT(*) FROM request_log
                   WHERE owner=? AND created_at>=? AND outcome='limited'""",
                (self.owner, start),
            ).fetchone()[0]
        cost = self.daily_cost_usd()
        return {
            "user_requests_today": int(used or 0),
            "user_daily_limit": user_daily_limit,
            "requests_remaining": max(0, user_daily_limit - int(used or 0)) if user_daily_limit > 0 else None,
            "limited_requests_today": int(limited or 0),
            "daily_cost_usd": cost,
            "daily_budget_usd": daily_budget_usd,
            "budget_remaining_usd": round(max(0.0, daily_budget_usd - cost), 6) if daily_budget_usd > 0 else None,
            "reset_at": tomorrow.isoformat(timespec="seconds"),
        }

    @staticmethod
    def _watch_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["payload"] = json.loads(item.get("payload") or "{}")
        except ValueError:
            item["payload"] = {}
        item["delivered"] = bool(item.get("delivered"))
        return item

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
