"""Тесты Personal Notion: auth, AI-чат и страницы (mock AI)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ["AI_MOCK"] = "1"
os.environ["WATCHER_ENABLED"] = "0"
os.environ["INBOX_DB_PATH"] = str(Path(tempfile.gettempdir()) / "personal_notion_test.db")
Path(os.environ["INBOX_DB_PATH"]).unlink(missing_ok=True)
os.environ["APP_USERNAME"] = "test-user"
os.environ["APP_SESSION_SECRET"] = "test-session-secret"

from app.auth import hash_password  # noqa: E402

os.environ["APP_PASSWORD_HASH"] = hash_password("test-pass")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/auth/login", json={"username": "test-user", "password": "test-pass"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["authenticated"] is True
    return payload["access_token"]


def test_health_is_public_and_model_is_fixed() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["service"] == "personal-notion"
    assert payload["ai"]["model"] == "deepseek-v4.1-flash"
    assert payload["ai"]["mode"] == "mock"


def test_api_requires_login_and_has_no_registration() -> None:
    with TestClient(app) as client:
        assert client.get("/api/pages").status_code == 401
        assert client.post("/api/chat", json={"message": "Привет"}).status_code == 401
        assert client.post(
            "/api/auth/register", json={"username": "x", "password": "y"}
        ).status_code in {404, 405}
        bad = client.post(
            "/api/auth/login", json={"username": "test-user", "password": "wrong"}
        )
        assert bad.status_code == 401


def test_login_creates_page_and_chat_uses_only_fixed_model() -> None:
    with TestClient(app) as client:
        token = _login(client)
        headers = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/auth/me", headers=headers).json() == {"authenticated": True}
        created = client.post(
            "/api/pages",
            headers=headers,
            json={"text": "Встреча с клиентом\nЗадача: отправить смету до пятницы"},
        )
        assert created.status_code == 200
        page = created.json()["page"]
        assert any(block["type"] == "task" for block in page["blocks"])
        assert client.get("/api/pages", headers=headers).json()["pages"]
        chat = client.post(
            "/api/chat",
            headers=headers,
            json={"message": "Помоги составить план", "history": []},
        )
        assert chat.status_code == 200
        assert chat.json()["model"] == "deepseek-v4.1-flash"
        assert chat.json()["reply"]
        # Модель нельзя подменить полем запроса; простое приветствие идёт на дешёвую модель.
        forced = client.post(
            "/api/chat",
            headers=headers,
            json={"message": "Привет", "model": "gpt-4", "history": []},
        )
        assert forced.status_code == 200
        assert forced.json()["model"] == "deepseek-v4.1-flash-fast"
        history = client.get("/api/chat/history", headers=headers)
        assert history.status_code == 200
        messages = history.json()["messages"]
        assert [item["role"] for item in messages] == [
            "user",
            "assistant",
            "user",
            "assistant",
        ]
        assert messages[0]["content"] == "Помоги составить план"
        assert messages[-2]["content"] == "Привет"
        # История общая: второй клиент с тем же токеном видит те же сообщения.
        second = TestClient(app)
        shared = second.get(
            "/api/chat/history", headers={"Authorization": f"Bearer {token}"}
        )
        assert shared.status_code == 200
        assert shared.json()["messages"] == messages
        cleared = second.delete(
            "/api/chat/history", headers={"Authorization": f"Bearer {token}"}
        )
        assert cleared.status_code == 200
        assert client.get("/api/chat/history", headers=headers).json()["messages"] == []
