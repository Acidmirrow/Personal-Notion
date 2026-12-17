"""Урок 34: кэш, дешёвая модель, лимиты, очередь и отказы модели."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.ai as ai
from app.settings import Settings
from app.store import PageStore


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_MOCK", "1")
    monkeypatch.setenv("WATCHER_ENABLED", "0")
    monkeypatch.setenv("INBOX_DB_PATH", str(tmp_path / "test.db"))
    from app import main

    monkeypatch.setattr(main, "settings", Settings.load())
    monkeypatch.setattr(main, "store", PageStore(tmp_path / "owner.db", "a"))
    with TestClient(main.app) as client:
        main.app.dependency_overrides[main._require_auth] = lambda: "a"
        try:
            yield client, main.store, main, monkeypatch
        finally:
            main.app.dependency_overrides.clear()


def live_settings(main, **overrides):
    settings = replace(
        main.settings,
        ai_mock=False,
        ai_api_key="test-key",
        ai_base_url="https://provider.test/v1",
        cache_enabled=True,
        user_daily_limit=200,
        daily_budget_usd=5.0,
        ai_max_concurrency=3,
        ai_queue_timeout_s=5.0,
        ai_timeout_s=2.0,
    )
    return replace(settings, **overrides)


def provider(monkeypatch, replies, *, delay: float = 0.0):
    calls: list[dict] = []

    async def post(self, url, json, headers):
        calls.append(json)
        if delay:
            await asyncio.sleep(delay)
        reply = replies[min(len(calls) - 1, len(replies) - 1)]
        if callable(reply):
            reply = reply(json)
        message = {"role": "assistant", "content": reply} if isinstance(reply, str) else reply
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": message}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return calls


ENRICH_OK = json.dumps(
    {"title": "Встреча", "summary": "Клиент ждёт смету", "tags": ["клиенты"], "tasks": ["Отправить смету"]},
    ensure_ascii=False,
)


def test_enrich_cache_and_prompt_cost_reduction(api):
    client, db, main, monkeypatch = api
    monkeypatch.setattr(main, "settings", live_settings(main))
    calls = provider(monkeypatch, [ENRICH_OK])
    payload = {"text": "Встреча с клиентом\nЗадача: Отправить смету"}
    first = client.post("/api/pages", json=payload)
    second = client.post("/api/pages", json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["ai_mode"] == "live"
    assert second.json()["ai_mode"] == "cache"
    assert len(calls) == 1
    request = calls[0]
    assert request["model"] == "deepseek-v4.1-flash-fast"
    assert "blocks" not in request["messages"][0]["content"]
    assert "tasks" in request["messages"][0]["content"]
    assert db.cache_stats()["hits"] == 1
    assert db.cache_stats()["saved_tokens"] == 150
    summary = client.get("/api/monitoring/summary?period=24h").json()
    assert summary["cache"]["hits"] == 1
    assert summary["cache"]["saved_cost_usd"] > 0
    assert "personal_notion_ai_cache_hits_total 1" in client.get("/metrics").text


def test_chat_routes_simple_to_cheap_model_and_caches(api):
    client, db, main, monkeypatch = api
    monkeypatch.setattr(main, "settings", live_settings(main))
    calls = provider(monkeypatch, ["Здравствуйте!", "План готов."])
    first = client.post("/api/chat", json={"message": "Привет"})
    second = client.post("/api/chat", json={"message": "Привет"})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["model"] == "deepseek-v4.1-flash-fast"
    assert second.json()["cached"] is True
    assert len(calls) == 1
    assert calls[0]["model"] == "deepseek-v4.1-flash-fast"
    complex_chat = client.post("/api/chat", json={"message": "Помоги составить план"})
    assert complex_chat.status_code == 200
    assert complex_chat.json()["model"] == "deepseek-v4.1-flash"
    assert calls[1]["model"] == "deepseek-v4.1-flash"


def test_user_daily_limit_and_clear_message(api):
    client, db, main, monkeypatch = api
    monkeypatch.setattr(main, "settings", live_settings(main, user_daily_limit=1, daily_budget_usd=0))
    provider(monkeypatch, ["Здравствуйте!"])
    assert client.post("/api/chat", json={"message": "Привет"}).status_code == 200
    blocked = client.post("/api/chat", json={"message": "Привет"})
    assert blocked.status_code == 429
    assert "дневной лимит" in blocked.json()["detail"]
    assert int(blocked.headers["Retry-After"]) > 0
    assert client.post("/api/pages", json={"text": "Текст"}).status_code == 429
    status = client.get("/api/limits/status").json()
    assert status["user_requests_today"] == 1
    assert status["limited_requests_today"] >= 2
    assert status["requests_remaining"] == 0


def test_daily_budget_blocks_and_explains(api):
    client, db, main, _monkeypatch = api
    from app import main as _main
    _main.settings = live_settings(_main, user_daily_limit=0, daily_budget_usd=0.000001)
    db.record_ai_event({
        "kind": "chat", "model": "deepseek-v4.1-flash", "status": "ok",
        "prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500,
        "cost_usd": 1.0, "duration_ms": 10, "tools": [],
    })
    blocked = client.post("/api/chat", json={"message": "Привет"})
    assert blocked.status_code == 429
    assert "бюджет" in blocked.json()["detail"].lower()
    status = client.get("/api/limits/status").json()
    assert status["daily_cost_usd"] >= 1.0
    assert status["budget_remaining_usd"] == 0


def test_provider_error_has_clear_answer_and_retries_recorded(api):
    client, db, main, monkeypatch = api
    monkeypatch.setattr(main, "settings", live_settings(main, user_daily_limit=0))
    attempts = 0

    async def post(self, url, json, headers):
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("secret-provider-detail")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    response = client.post("/api/chat", json={"message": "Привет"})
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "AI-провайдер" in detail and "Повторите" in detail
    assert "secret-provider-detail" not in response.text
    assert attempts == 2
    event = db.list_ai_events()[-1]
    assert event["status"] == "error" and event["error_type"] == "ConnectError"
    assert event["retries"] == 1


def test_model_timeout_message_and_retry(api):
    _client, db, main, monkeypatch = api
    settings = live_settings(main)

    async def post(self, url, json, headers):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    recorded = []
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(ai.complete([{"role": "user", "content": "hi"}], settings, record=recorded.append))
    assert "не ответил вовремя" in str(exc.value)
    assert recorded[0]["error_type"] == "ReadTimeout" and recorded[0]["retries"] == 1


def test_parallel_requests_share_queue_without_overlap(api):
    _client, _db, main, monkeypatch = api
    settings = live_settings(main, ai_max_concurrency=1, ai_queue_timeout_s=1.0, ai_timeout_s=1.0)
    active = 0
    max_active = 0
    recorded = []

    async def post(self, url, json, headers):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.12)
        active -= 1
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                  "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    async def run():
        return await asyncio.gather(
            ai.complete([{"role": "user", "content": "1"}], settings, record=recorded.append),
            ai.complete([{"role": "user", "content": "2"}], settings, record=recorded.append),
        )

    results = asyncio.run(run())
    assert len(results) == 2 and all(item["content"] == "ok" for item in results)
    assert max_active == 1
    assert any(item["queue_ms"] > 0 for item in recorded)


def test_queue_timeout_gives_clear_message(api):
    _client, _db, main, monkeypatch = api
    settings = live_settings(main, ai_max_concurrency=1, ai_queue_timeout_s=0.02, ai_timeout_s=1.0)
    recorded = []

    async def post(self, url, json, headers):
        await asyncio.sleep(0.15)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    async def run():
        return await asyncio.gather(
            ai.complete([{"role": "user", "content": "1"}], settings, record=recorded.append),
            ai.complete([{"role": "user", "content": "2"}], settings, record=recorded.append),
            return_exceptions=True,
        )

    results = asyncio.run(run())
    errors = [item for item in results if isinstance(item, Exception)]
    assert len(errors) == 1 and "Сервис занят" in str(errors[0])
    assert any(item.get("error_type") == "QueueTimeout" for item in recorded)


def test_parallel_same_enrich_is_single_flight(api, monkeypatch):
    _client, db, main, monkeypatch = api
    settings = live_settings(main)
    calls = provider(monkeypatch, [ENRICH_OK], delay=0.12)

    async def run():
        return await asyncio.gather(
            ai.enrich_cached("Одинаковый текст\nЗадача: Проверить", settings, db),
            ai.enrich_cached("Одинаковый текст\nЗадача: Проверить", settings, db),
        )

    results = asyncio.run(run())
    assert len(calls) == 1
    assert sorted(mode for _enrichment, mode in results) == ["cache", "live"]
    assert db.cache_stats()["hits"] == 1


def test_measure_endpoint_returns_baseline_and_checks(api):
    client, db, main, monkeypatch = api
    monkeypatch.setattr(main, "settings", live_settings(main))
    provider(monkeypatch, [ENRICH_OK])
    payload = {"text": "Замер кнопкой\nЗадача: Проверить"}
    assert client.post("/api/pages", json=payload).status_code == 200
    assert client.post("/api/pages", json=payload).status_code == 200
    response = client.post("/api/monitoring/measure")
    assert response.status_code == 200
    report = response.json()
    assert report["baseline_day33"]["requests"] == 28
    assert report["current"]["requests"] == 1
    assert report["checks"]["cache"]["hits"] == 1
    assert report["checks"]["cheap_model"]["requests"] == 1
    assert report["checks"]["prompt"] == {"version": "enrich-v2", "blocks_removed": True}
    assert report["comparison"]["cost_per_request_before"] > 0
    assert report["comparison"]["cost_per_request_after"] > 0
