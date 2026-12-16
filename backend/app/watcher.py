"""Агент-наблюдатель: ходит в monitoring API, шлёт сводки и тревоги."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from .monitoring import MonitoringClient, compose_report
from .settings import Settings
from .store import PageStore


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Watcher:
    """Фоновый наблюдатель. Забирает метрики через HTTP API, не из БД напрямую."""

    def __init__(self, settings: Settings, store: PageStore, client: Any = None) -> None:
        self.settings = settings
        self.store = store
        self.client = client or MonitoringClient(settings, store)
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name="personal-notion-watcher")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        await asyncio.sleep(2)
        while not self._stop_event.is_set():
            try:
                await self.cycle()
            except Exception:  # noqa: BLE001
                # Наблюдатель не должен ронять сервис; следующая попытка по расписанию.
                pass
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=max(1.0, self.settings.watcher_check_interval_s)
                )
            except asyncio.TimeoutError:
                continue

    async def cycle(self) -> None:
        async with self._lock:
            await self.generate_report(force=False)
            await self.check_alerts()

    async def _deliver(self, text: str) -> tuple[str, bool, str | None]:
        webhook = self.settings.watcher_webhook_url.strip()
        if not webhook:
            return "in_app", True, None
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(webhook, json={"text": text, "source": "personal-notion"})
            if response.status_code >= 400:
                return "webhook", False, f"HTTP {response.status_code}"
            return "webhook", True, None
        except (httpx.HTTPError, ValueError):
            return "webhook", False, "webhook недоступен"

    async def generate_report(self, *, force: bool = False) -> dict[str, Any] | None:
        now = time.time()
        last_raw = self.store.get_watch_state("last_report_at")
        if not force and last_raw:
            try:
                if now - float(last_raw) < self.settings.watcher_report_interval_s:
                    return None
            except ValueError:
                pass
        period = "24h"
        summary = await self.client.summary(period)
        text = compose_report(summary)
        channel, delivered, delivery_error = await self._deliver(text)
        report = self.store.add_watch_report(
            kind="scheduled" if not force else "manual",
            period=period,
            text=text,
            payload=summary,
            channel=channel,
            delivered=delivered,
            delivery_error=delivery_error,
        )
        self.store.set_watch_state("last_report_at", str(now))
        return report

    async def _cooldown_expired(self, key: str, now: float) -> bool:
        raw = self.store.get_watch_state(key)
        if not raw:
            return True
        try:
            return now - float(raw) >= self.settings.watcher_alert_cooldown_s
        except ValueError:
            return True

    async def check_alerts(self) -> list[dict[str, Any]]:
        now = time.time()
        created: list[dict[str, Any]] = []

        summary = await self.client.summary("15m")
        requests = int(summary.get("requests") or 0)
        errors = int(summary.get("errors") or 0)
        rate = float(summary.get("error_rate") or 0.0)
        if (
            requests >= self.settings.watcher_min_requests
            and rate >= self.settings.watcher_error_rate_threshold
            and await self._cooldown_expired("alert_error_spike_at", now)
        ):
            message = (
                f"Рост ошибок модели: {errors} из {requests} запросов "
                f"({rate * 100:.0f}%) за 15 мин. Проверьте ошибки и повторные запросы."
            )
            channel, delivered, delivery_error = await self._deliver(message)
            alert = self.store.add_watch_alert(
                kind="error_spike",
                severity="critical",
                message=message,
                payload={"period": "15m", "requests": requests, "errors": errors, "error_rate": rate},
                channel=channel,
                delivered=delivered,
                delivery_error=delivery_error,
            )
            self.store.set_watch_state("alert_error_spike_at", str(now))
            created.append(alert)

        budget_summary = await self.client.summary("24h")
        cost = float(budget_summary.get("cost_usd") or 0.0)
        budget = float(self.settings.watcher_budget_usd)
        if (
            budget > 0
            and cost >= budget
            and await self._cooldown_expired("alert_budget_at", now)
        ):
            message = (
                f"Превышен бюджет расходов на модель: ${cost:.4f} за 24ч "
                f"при лимите ${budget:.2f}."
            )
            channel, delivered, delivery_error = await self._deliver(message)
            alert = self.store.add_watch_alert(
                kind="budget",
                severity="warning",
                message=message,
                payload={
                    "period": "24h",
                    "cost_usd": cost,
                    "budget_usd": budget,
                    "top_expensive": budget_summary.get("top_expensive", []),
                },
                channel=channel,
                delivered=delivered,
                delivery_error=delivery_error,
            )
            self.store.set_watch_state("alert_budget_at", str(now))
            created.append(alert)
        return created
