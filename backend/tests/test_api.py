"""Тесты AI Inbox в mock-режиме (без внешнего AI)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ["AI_MOCK"] = "1"
os.environ["INBOX_DB_PATH"] = str(Path(tempfile.gettempdir()) / "ai_inbox_test.db")
Path(os.environ["INBOX_DB_PATH"]).unlink(missing_ok=True)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def test_health_and_ai_mode() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["service"] == "personal-notion"
    assert payload["ai"]["mode"] == "mock"


def test_create_inbox_page_enriches_blocks_and_tasks() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/pages",
            json={
                "text": "Встреча с клиентом\nОбсудить запуск AI Inbox\nЗадача: отправить смету до пятницы"
            },
        )
        assert response.status_code == 200
        page = response.json()["page"]
        assert page["id"]
        assert page["tags"]
        assert any(block["type"] == "task" for block in page["blocks"])
        listed = client.get("/api/pages").json()["pages"]
        assert any(item["id"] == page["id"] for item in listed)
