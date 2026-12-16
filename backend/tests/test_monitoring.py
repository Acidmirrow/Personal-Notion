"""Проверки метрик, Prometheus-экспорта, API мониторинга и наблюдателя."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("WATCHER_ENABLED", "0")


def _event(db, **overrides):
    event = {
        "kind": "chat",
        "model": "deepseek-v4.1-flash",
        "status": "ok",
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "cost_usd": 0.00005,
        "duration_ms": 1200,
        "tools": [],
        "retries": 0,
        "error_type": None,
    }
    event.update(overrides)
    return db.record_ai_event(event)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCHER_ENABLED", "0")
    monkeypatch.setenv("AI_MOCK", "1")
    monkeypatch.setenv("INBOX_DB_PATH", str(tmp_path / "test.db"))
    from app import main
    from app.settings import Settings
    from app.store import PageStore

    monkeypatch.setattr(main, "settings", Settings.load())
    monkeypatch.setattr(main, "store", PageStore(tmp_path / "owner.db", "a"))
    with TestClient(main.app) as client:
        main.app.dependency_overrides[main._require_auth] = lambda: "a"
        try:
            yield client, main.store
        finally:
            main.app.dependency_overrides.clear()


def test_monitoring_summary_requests_errors_and_metrics(api):
    client, db = api
    _event(db, tools=["rag_search", "count_tasks"], cost_usd=0.0002, duration_ms=2400)
    _event(db, kind="enrich", status="ok", prompt_tokens=200, completion_tokens=100,
           total_tokens=300, cost_usd=0.0001, duration_ms=700)
    _event(db, status="error", prompt_tokens=0, completion_tokens=0, total_tokens=0,
           cost_usd=0.0, duration_ms=500, error_type="HTTPStatusError", retries=1)
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="microseconds")
    _event(db, created_at=old, cost_usd=9.0, duration_ms=99999)

    from app import main
    overrides = main.app.dependency_overrides
    main.app.dependency_overrides = {}
    try:
        assert client.get("/api/monitoring/summary").status_code == 401
    finally:
        main.app.dependency_overrides = overrides
    response = client.get("/api/monitoring/summary?period=24h")
    assert response.status_code == 200
    summary = response.json()
    assert summary["requests"] == 3
    assert summary["errors"] == 1
    assert summary["error_rate"] == pytest.approx(0.3333)
    assert summary["retries"] == 1
    assert summary["total_tokens"] == 450
    assert summary["cost_usd"] == pytest.approx(0.0003)
    assert summary["top_expensive"][0]["duration_ms"] == 2400
    assert summary["top_slowest"][0]["duration_ms"] == 2400
    assert {item["tool"]: item["count"] for item in summary["tools"]} == {
        "rag_search": 1, "count_tasks": 1,
    }
    slow = client.get("/api/monitoring/requests?period=24h&sort=duration&limit=2")
    assert slow.status_code == 200
    assert slow.json()["requests"][0]["duration_ms"] == 2400
    errors = client.get("/api/monitoring/errors?period=24h")
    assert errors.status_code == 200
    assert errors.json()["errors"] == 1
    assert errors.json()["by_type"][0]["error_type"] == "HTTPStatusError"
    assert client.get("/api/monitoring/summary?period=bad").status_code == 422

    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    text = metrics.text
    assert 'personal_notion_ai_requests_total{kind="chat",status="error"' in text
    assert 'personal_notion_ai_tokens_total{kind="chat",model="deepseek-v4.1-flash",type="total"} 300' in text
    assert 'personal_notion_ai_tool_calls_total{tool="rag_search"} 1' in text
    assert 'personal_notion_ai_retries_total{kind="chat"} 1' in text
    assert 'personal_notion_ai_errors_total{kind="chat",error_type="HTTPStatusError"} 1' in text
    assert 'personal_notion_ai_duration_seconds_bucket{kind="chat",model="deepseek-v4.1-flash",le="+Inf"} 3' in text
    assert "секрет" not in text and "пользовательский" not in text


class FakeMonitor:
    def __init__(self, summaries):
        self.summaries = summaries

    async def summary(self, period="24h"):
        return self.summaries[period]

    async def requests(self, period="24h", sort="cost", limit=5):
        return {"period": period, "sort": sort, "requests": self.summaries[period]["top_expensive"][:limit]}

    async def errors(self, period="24h"):
        return {"period": period, "errors": self.summaries[period]["errors"], "by_type": []}

    async def alerts(self, limit=10):
        return {"alerts": []}


def _summary(period, **overrides):
    base = {
        "period": period,
        "requests": 5,
        "errors": 0,
        "error_rate": 0.0,
        "retries": 0,
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "cost_usd": 0.01,
        "avg_duration_ms": 500,
        "p95_duration_ms": 900,
        "tools": [{"tool": "monitoring_summary", "count": 1}],
        "top_expensive": [],
        "top_slowest": [],
    }
    base.update(overrides)
    return base


def test_agent_monitoring_tools_and_prompt(api):
    client, db = api
    from app import agent
    from app.tools import TOOLS, Tools

    names = {tool["function"]["name"] for tool in TOOLS}
    assert {"monitoring_summary", "monitoring_requests", "monitoring_errors", "monitoring_alerts"} <= names
    assert "monitoring_summary" in agent.SYSTEM
    fake = FakeMonitor({"24h": _summary("24h")})
    tools = Tools(db, fake)
    result = asyncio.run(tools.run("monitoring_summary", json.dumps({"period": "24h"})))
    assert result["requests"] == 5
    listed = asyncio.run(tools.run("monitoring_requests", json.dumps({"period": "24h", "sort": "duration", "limit": 3})))
    assert listed["sort"] == "duration"
    failed = Tools(db, None)
    with pytest.raises(Exception):
        asyncio.run(failed.run("monitoring_summary", json.dumps({"period": "24h"})))


def test_watcher_report_and_alerts_without_duplicates(api):
    client, db = api
    from app.watcher import Watcher

    from app import main

    settings = replace(
        main.settings,
        watcher_enabled=True,
        watcher_report_interval_s=3600,
        watcher_budget_usd=1.0,
        watcher_error_rate_threshold=0.2,
        watcher_min_requests=3,
        watcher_alert_cooldown_s=900,
        watcher_webhook_url="",
    )
    fake = FakeMonitor({
        "15m": _summary("15m", requests=5, errors=3, error_rate=0.6),
        "24h": _summary("24h", cost_usd=2.0),
    })
    watcher = Watcher(settings, db, client=fake)
    report = asyncio.run(watcher.generate_report(force=True))
    assert report["channel"] == "in_app" and report["delivered"] is True
    assert "расход" in report["text"] and "Время ответа" in report["text"]
    assert db.list_watch_reports(1)[0]["id"] == report["id"]
    first = asyncio.run(watcher.check_alerts())
    assert {item["kind"] for item in first} == {"error_spike", "budget"}
    second = asyncio.run(watcher.check_alerts())
    assert second == []
    assert len(db.list_watch_alerts()) == 2
    reports = client.get("/api/monitoring/reports").json()["reports"]
    alerts = client.get("/api/monitoring/alerts").json()["alerts"]
    assert reports and alerts
    status = client.get("/api/monitoring/status").json()
    assert status["watcher"]["webhook_configured"] is False
    assert status["latest_report"]["id"] == report["id"]
    from app import main
    main.app.state.watcher = watcher
    manual = client.post("/api/monitoring/report")
    assert manual.status_code == 200 and manual.json()["report"]["kind"] == "manual"


def test_ai_calls_record_tokens_tools_retries_and_errors(monkeypatch):
    from app import main
    import app.ai as ai

    settings = replace(main.settings, ai_mock=False, ai_api_key="test-key",
                       ai_base_url="https://provider.test/v1")
    recorded = []
    calls = []

    async def post(self, url, json, headers):
        calls.append(json)
        if len(calls) == 1:
            raise httpx.ConnectError("temporary")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok", "tool_calls": [
                    {"id": "c1", "type": "function",
                     "function": {"name": "monitoring_summary", "arguments": "{}"}}
                ]}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    message = asyncio.run(
        ai.complete([{"role": "user", "content": "hi"}], settings, record=recorded.append, kind="chat")
    )
    assert message["content"] == "ok"
    assert len(calls) == 2
    assert len(recorded) == 1
    event = recorded[0]
    assert event["status"] == "ok" and event["retries"] == 1
    assert event["prompt_tokens"] == 1000 and event["completion_tokens"] == 500
    assert event["tools"] == ["monitoring_summary"]
    assert event["cost_usd"] == pytest.approx(0.00028 * 1 + 0.00021, abs=1e-6)

    async def broken(self, url, json, headers):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(httpx.AsyncClient, "post", broken)
    recorded.clear()
    with pytest.raises(RuntimeError):
        asyncio.run(ai.complete([{"role": "user", "content": "hi"}], settings, record=recorded.append))
    assert recorded[0]["status"] == "error" and recorded[0]["error_type"] == "ConnectError"
    assert recorded[0]["retries"] == 1


def test_agent_asks_monitoring_api_and_uses_result(api, monkeypatch):
    client, db = api
    from dataclasses import replace as dc_replace
    from app import agent, main

    fake = FakeMonitor({"24h": _summary(
        "24h", requests=5, errors=2, error_rate=0.4, cost_usd=0.1234,
        tools=[{"tool": "monitoring_summary", "count": 1}],
    )})
    monkeypatch.setattr(agent, "monitoring_client", lambda settings, store: fake)
    monkeypatch.setattr(main, "settings", dc_replace(main.settings, ai_mock=False))
    turns = [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "call_mon", "type": "function",
             "function": {"name": "monitoring_summary", "arguments": json.dumps({"period": "24h"})}}
        ]},
        {"role": "assistant", "content": "В сервисе 2 ошибки из 5 запросов."},
    ]
    requests = []

    async def post(self, url, json, headers):
        requests.append(json)
        turn = turns[len(requests) - 1]
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": turn}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    response = client.post("/api/chat", json={"message": "Что с сервисом?"})
    assert response.status_code == 200
    data = response.json()
    assert data["tools"] == ["monitoring_summary"]
    assert "2 ошибки" in data["reply"]
    assert json.loads(requests[1]["messages"][-1]["content"])["requests"] == 5
