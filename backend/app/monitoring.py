"""Метрики запросов к модели, Prometheus-экспорт и клиент monitoring API.

Модуль не хранит тексты запросов и ответов: только служебные поля (время,
токены, стоимость, инструменты, тип ошибки). Этого достаточно для сводок и
диагностики без утечки пользовательских данных.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .auth import create_token
from .settings import Settings
from .store import PageStore

_PERIODS = {
    "15m": 15,
    "1h": 60,
    "6h": 360,
    "24h": 24 * 60,
    "7d": 7 * 24 * 60,
    "30d": 30 * 24 * 60,
}
PERIODS = tuple(_PERIODS)
PROMPT_VERSION = "enrich-v2"

#: Снимок метрик Дня 33 до оптимизаций (для кнопочного замера в UI).
DAY33_BASELINE = {
    "period": "7d",
    "requests": 28,
    "errors": 0,
    "error_rate": 0.0,
    "retries": 0,
    "total_tokens": 128872,
    "cost_usd": 0.037472,
    "avg_duration_ms": 4559,
    "p95_duration_ms": 9161,
    "captured_at": "2026-12-16",
}

_DURATION_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0)


def parse_period(period: str) -> str:
    """Вернуть ISO-время начала периода; неизвестный формат — ValueError."""
    if period not in _PERIODS:
        raise ValueError("Неизвестный период")
    start = datetime.now(timezone.utc) - timedelta(minutes=_PERIODS[period])
    return start.isoformat(timespec="microseconds")


def calculate_cost(
    settings: Settings,
    prompt_tokens: int,
    completion_tokens: int,
    model: str | None = None,
) -> float:
    """Расчётная стоимость по тарифу модели за 1 млн токенов."""
    cheap = bool(model and settings.ai_cheap_model and model == settings.ai_cheap_model)
    price_in = settings.cheap_price_input_per_1m if cheap else settings.price_input_per_1m
    price_out = settings.cheap_price_output_per_1m if cheap else settings.price_output_per_1m
    cost = prompt_tokens / 1_000_000 * price_in + completion_tokens / 1_000_000 * price_out
    return round(cost, 6)


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def usage_tokens(usage: Any) -> tuple[int, int, int]:
    """Достать токены из ответа OpenAI-совместимого провайдера."""
    if not isinstance(usage, dict):
        return 0, 0, 0
    prompt = _int(usage.get("prompt_tokens", usage.get("input_tokens")))
    completion = _int(usage.get("completion_tokens", usage.get("output_tokens")))
    total = _int(usage.get("total_tokens")) or prompt + completion
    return prompt, completion, total


def _request_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "created_at": row.get("created_at"),
        "kind": row.get("kind"),
        "model": row.get("model"),
        "status": row.get("status"),
        "prompt_tokens": int(row.get("prompt_tokens") or 0),
        "completion_tokens": int(row.get("completion_tokens") or 0),
        "total_tokens": int(row.get("total_tokens") or 0),
        "cost_usd": round(float(row.get("cost_usd") or 0.0), 6),
        "duration_ms": int(row.get("duration_ms") or 0),
        "queue_ms": int(row.get("queue_ms") or 0),
        "tools": row.get("tools") or [],
        "error_type": row.get("error_type") or None,
        "retries": int(row.get("retries") or 0),
    }


def summarize(
    events: list[dict[str, Any]], period: str, cache_stats: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Собрать сводку по уже отфильтрованным событиям периода."""
    requests_rows = [_request_public(row) for row in events]
    total = len(requests_rows)
    errors = sum(1 for row in requests_rows if row["status"] != "ok")
    retries = sum(row["retries"] for row in requests_rows)
    prompt_tokens = sum(row["prompt_tokens"] for row in requests_rows)
    completion_tokens = sum(row["completion_tokens"] for row in requests_rows)
    total_tokens = sum(row["total_tokens"] for row in requests_rows)
    cost = round(sum(row["cost_usd"] for row in requests_rows), 6)
    durations = sorted(row["duration_ms"] for row in requests_rows)
    avg_ms = round(sum(durations) / total) if total else 0
    p95_ms = durations[min(len(durations) - 1, int(round(0.95 * (len(durations) - 1))))] if durations else 0

    tools: dict[str, int] = {}
    kinds: dict[str, int] = {}
    for row in requests_rows:
        kinds[row["kind"]] = kinds.get(row["kind"], 0) + 1
        for tool in row["tools"]:
            tools[tool] = tools.get(tool, 0) + 1
    tool_rows = [{"tool": name, "count": count} for name, count in sorted(tools.items())]
    top_expensive = sorted(requests_rows, key=lambda r: (-r["cost_usd"], -r["total_tokens"]))[:5]
    top_slowest = sorted(requests_rows, key=lambda r: (-r["duration_ms"], r["created_at"] or ""))[:5]
    return {
        "period": period,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 0.0,
        "retries": retries,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost,
        "avg_duration_ms": avg_ms,
        "p95_duration_ms": p95_ms,
        "tools": tool_rows,
        "kinds": kinds,
        "top_expensive": top_expensive,
        "top_slowest": top_slowest,
        "avg_queue_ms": round(
            sum(int(row.get("queue_ms") or 0) for row in events) / total
        ) if total else 0,
        "max_queue_ms": max((int(row.get("queue_ms") or 0) for row in events), default=0),
        "cache": cache_stats or {
            "hits": 0,
            "saved_tokens": 0,
            "saved_cost_usd": 0.0,
            "entries": 0,
        },
    }


def select_requests(events: list[dict[str, Any]], sort: str = "cost", limit: int = 10) -> list[dict[str, Any]]:
    rows = [_request_public(row) for row in events]
    if sort == "duration":
        rows.sort(key=lambda r: (-r["duration_ms"], r["created_at"] or ""))
    else:
        rows.sort(key=lambda r: (-r["cost_usd"], -r["total_tokens"]))
    return rows[: min(max(1, int(limit)), 50)]


def errors_summary(events: list[dict[str, Any]], period: str) -> dict[str, Any]:
    rows = [_request_public(row) for row in events]
    failed = [row for row in rows if row["status"] != "ok"]
    counts: dict[tuple[str, str], int] = {}
    for row in failed:
        key = (row["kind"], row["error_type"] or "unknown")
        counts[key] = counts.get(key, 0) + 1
    by_type = [
        {"kind": kind, "error_type": error_type, "count": count}
        for (kind, error_type), count in sorted(counts.items(), key=lambda item: -item[1])
    ]
    return {
        "period": period,
        "total_requests": len(rows),
        "errors": len(failed),
        "error_rate": round(len(failed) / len(rows), 4) if rows else 0.0,
        "by_type": by_type,
        "recent": failed[-10:],
    }


def compose_report(summary: dict[str, Any]) -> str:
    """Текст сводки для канала доставки и панели мониторинга."""
    period = summary.get("period", "24h")
    lines = [
        f"📊 Personal Notion · сводка за {period}",
        (
            f"Запросов к модели: {summary.get('requests', 0)} · "
            f"ошибок: {summary.get('errors', 0)} "
            f"({float(summary.get('error_rate') or 0) * 100:.1f}%) · "
            f"повторов: {summary.get('retries', 0)}"
        ),
        (
            f"Токены: {summary.get('total_tokens', 0)} "
            f"(вход {summary.get('prompt_tokens', 0)} / выход {summary.get('completion_tokens', 0)}) · "
            f"расход: ${float(summary.get('cost_usd') or 0):.4f}"
        ),
        (
            f"Время ответа: среднее {summary.get('avg_duration_ms', 0)} мс · "
            f"p95 {summary.get('p95_duration_ms', 0)} мс"
        ),
    ]
    cache = summary.get("cache") or {}
    if int(cache.get("hits") or 0) > 0:
        lines.append(
            f"Кэш: {cache.get('hits', 0)} попаданий · сохранено "
            f"${float(cache.get('saved_cost_usd') or 0):.4f} · {cache.get('saved_tokens', 0)} токенов"
        )
    tools = summary.get("tools") or []
    if tools:
        lines.append(
            "Инструменты: " + ", ".join(f"{item['tool']} ×{item['count']}" for item in tools)
        )
    else:
        lines.append("Инструменты: пока не вызывались")

    def request_line(row: dict[str, Any]) -> str:
        tools_text = ", ".join(row.get("tools") or []) or "—"
        return (
            f"- {row.get('created_at', '')} · {row.get('kind', '')} · "
            f"{row.get('duration_ms', 0)} мс · ${float(row.get('cost_usd') or 0):.4f} · "
            f"{row.get('total_tokens', 0)} ток. · инструменты: {tools_text}"
        )

    expensive = summary.get("top_expensive") or []
    if expensive:
        lines.append("Самые дорогие запросы:")
        lines.extend(request_line(row) for row in expensive[:3])
    slowest = summary.get("top_slowest") or []
    if slowest:
        lines.append("Самые медленные запросы:")
        lines.extend(request_line(row) for row in slowest[:3])
    errors = summary.get("errors", 0)
    if errors:
        lines.append(f"Внимание: зафиксировано ошибок — {errors}. Проверьте разрез ошибок.")
    return "\n".join(lines)


def _escape(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def prometheus_text(
    events: list[dict[str, Any]], cache_stats: dict[str, Any] | None = None
) -> str:
    """Prometheus text exposition по событиям (агрегаты all-time)."""
    rows = [_request_public(row) for row in events]
    requests: dict[tuple[str, str, str], int] = {}
    tokens: dict[tuple[str, str], list[int]] = {}
    costs: dict[tuple[str, str], float] = {}
    tools: dict[str, int] = {}
    errors: dict[tuple[str, str], int] = {}
    retries: dict[str, int] = {}
    durations: dict[tuple[str, str], list[int]] = {}
    for row in rows:
        key = (row["kind"], row["status"], row["model"])
        requests[key] = requests.get(key, 0) + 1
        tk = (row["kind"], row["model"])
        bucket = tokens.setdefault(tk, [0, 0, 0])
        bucket[0] += row["prompt_tokens"]
        bucket[1] += row["completion_tokens"]
        bucket[2] += row["total_tokens"]
        costs[tk] = costs.get(tk, 0.0) + row["cost_usd"]
        durations.setdefault(tk, []).append(row["duration_ms"] / 1000.0)
        for tool in row["tools"]:
            tools[tool] = tools.get(tool, 0) + 1
        if row["status"] != "ok":
            ek = (row["kind"], row["error_type"] or "unknown")
            errors[ek] = errors.get(ek, 0) + 1
        retries[row["kind"]] = retries.get(row["kind"], 0) + row["retries"]

    lines = [
        "# HELP personal_notion_up Сервис Personal Notion доступен",
        "# TYPE personal_notion_up gauge",
        "personal_notion_up 1",
        "# HELP personal_notion_ai_requests_total Запросы к модели",
        "# TYPE personal_notion_ai_requests_total counter",
    ]
    for (kind, status, model), count in sorted(requests.items()):
        lines.append(
            f'personal_notion_ai_requests_total{{kind="{_escape(kind)}",status="{_escape(status)}",model="{_escape(model)}"}} {count}'
        )
    lines.extend(
        [
            "# HELP personal_notion_ai_tokens_total Токены запросов к модели",
            "# TYPE personal_notion_ai_tokens_total counter",
        ]
    )
    for (kind, model), (prompt, completion, total) in sorted(tokens.items()):
        for token_type, value in (("prompt", prompt), ("completion", completion), ("total", total)):
            lines.append(
                f'personal_notion_ai_tokens_total{{kind="{_escape(kind)}",model="{_escape(model)}",type="{token_type}"}} {value}'
            )
    lines.extend(
        [
            "# HELP personal_notion_ai_cost_usd_total Расчётная стоимость запросов",
            "# TYPE personal_notion_ai_cost_usd_total counter",
        ]
    )
    for (kind, model), cost in sorted(costs.items()):
        lines.append(
            f'personal_notion_ai_cost_usd_total{{kind="{_escape(kind)}",model="{_escape(model)}"}} {cost:.6f}'
        )
    lines.extend(
        [
            "# HELP personal_notion_ai_duration_seconds Время ответа модели",
            "# TYPE personal_notion_ai_duration_seconds histogram",
        ]
    )
    for (kind, model), values in sorted(durations.items()):
        labels = f'kind="{_escape(kind)}",model="{_escape(model)}"'
        for bound in _DURATION_BUCKETS:
            count = sum(1 for value in values if value <= bound)
            lines.append(f'personal_notion_ai_duration_seconds_bucket{{{labels},le="{bound}"}} {count}')
        lines.append(f'personal_notion_ai_duration_seconds_bucket{{{labels},le="+Inf"}} {len(values)}')
        lines.append(f'personal_notion_ai_duration_seconds_sum{{{labels}}} {sum(values):.6f}')
        lines.append(f'personal_notion_ai_duration_seconds_count{{{labels}}} {len(values)}')
    lines.extend(
        [
            "# HELP personal_notion_ai_tool_calls_total Вызовы инструментов модели",
            "# TYPE personal_notion_ai_tool_calls_total counter",
        ]
    )
    for name, count in sorted(tools.items()):
        lines.append(f'personal_notion_ai_tool_calls_total{{tool="{_escape(name)}"}} {count}')
    lines.extend(
        [
            "# HELP personal_notion_ai_errors_total Ошибки запросов к модели",
            "# TYPE personal_notion_ai_errors_total counter",
        ]
    )
    for (kind, error_type), count in sorted(errors.items()):
        lines.append(
            f'personal_notion_ai_errors_total{{kind="{_escape(kind)}",error_type="{_escape(error_type)}"}} {count}'
        )
    lines.extend(
        [
            "# HELP personal_notion_ai_retries_total Повторные запросы",
            "# TYPE personal_notion_ai_retries_total counter",
        ]
    )
    for kind, count in sorted(retries.items()):
        lines.append(f'personal_notion_ai_retries_total{{kind="{_escape(kind)}"}} {count}')
    cache = cache_stats or {}
    lines.extend(
        [
            "# HELP personal_notion_ai_cache_hits_total Попадания в кэш ответов модели",
            "# TYPE personal_notion_ai_cache_hits_total counter",
            f"personal_notion_ai_cache_hits_total {int(cache.get('hits') or 0)}",
            "# HELP personal_notion_ai_cache_saved_cost_usd_total Сэкономленная стоимость кэша",
            "# TYPE personal_notion_ai_cache_saved_cost_usd_total counter",
            f"personal_notion_ai_cache_saved_cost_usd_total {float(cache.get('saved_cost_usd') or 0):.6f}",
            "# HELP personal_notion_ai_cache_saved_tokens_total Сэкономленные токены кэша",
            "# TYPE personal_notion_ai_cache_saved_tokens_total counter",
            f"personal_notion_ai_cache_saved_tokens_total {int(cache.get('saved_tokens') or 0)}",
        ]
    )
    return "\n".join(lines) + "\n"


def measure_lesson34(store: PageStore, settings: Settings, period: str = "7d") -> dict[str, Any]:
    """Замер текущих показателей и сравнение со снимком Дня 33 (без вызова модели)."""
    start = parse_period(period)
    events = store.list_ai_events(since=start)
    cache_stats = store.cache_stats(since=start)
    summary = summarize(events, period, cache_stats)
    model_counts: dict[str, int] = {}
    for row in events:
        name = str(row.get("model") or "")
        model_counts[name] = model_counts.get(name, 0) + 1
    current = {
        "requests": summary["requests"],
        "errors": summary["errors"],
        "error_rate": summary["error_rate"],
        "retries": summary["retries"],
        "total_tokens": summary["total_tokens"],
        "cost_usd": summary["cost_usd"],
        "avg_duration_ms": summary["avg_duration_ms"],
        "p95_duration_ms": summary["p95_duration_ms"],
        "cache": summary["cache"],
        "avg_queue_ms": summary["avg_queue_ms"],
        "max_queue_ms": summary["max_queue_ms"],
    }
    baseline = dict(DAY33_BASELINE)
    before_cpr = round(baseline["cost_usd"] / baseline["requests"], 6)
    after_cpr = round(current["cost_usd"] / current["requests"], 6) if current["requests"] else 0.0
    delta_pct = (
        round((after_cpr - before_cpr) / before_cpr * 100, 1)
        if current["requests"] and before_cpr else None
    )
    limits = store.limits_status(
        user_daily_limit=settings.user_daily_limit,
        daily_budget_usd=settings.daily_budget_usd,
    )
    return {
        "period": period,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_day33": baseline,
        "current": current,
        "limits": limits,
        "models": model_counts,
        "checks": {
            "cache": {
                "enabled": settings.cache_enabled,
                "hits": summary["cache"]["hits"],
                "saved_cost_usd": summary["cache"]["saved_cost_usd"],
                "saved_tokens": summary["cache"]["saved_tokens"],
            },
            "cheap_model": {
                "model": settings.ai_cheap_model,
                "requests": model_counts.get(settings.ai_cheap_model, 0),
                "configured": bool(settings.ai_cheap_model),
            },
            "prompt": {"version": PROMPT_VERSION, "blocks_removed": True},
            "limits": {
                "user_daily_limit": settings.user_daily_limit,
                "daily_budget_usd": settings.daily_budget_usd,
            },
            "reliability": {
                "errors": summary["errors"],
                "error_rate": summary["error_rate"],
                "retries": summary["retries"],
                "avg_queue_ms": summary["avg_queue_ms"],
                "max_queue_ms": summary["max_queue_ms"],
            },
        },
        "comparison": {
            "cost_per_request_before": before_cpr,
            "cost_per_request_after": after_cpr,
            "delta_pct": delta_pct,
            "note": "Сравнение ориентировочное: трафик Дня 33 и текущий трафик могут отличаться.",
        },
    }


class MonitoringClient:
    """HTTP-клиент monitoring API для агента и наблюдателя."""

    def __init__(self, settings: Settings, store: PageStore | None = None) -> None:
        self.store = store
        self.base_url = settings.monitoring_base_url.rstrip("/")
        self.timeout_s = settings.monitoring_timeout_s
        self.token = create_token(settings.app_username, settings) if settings.app_username else ""

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.get(f"{self.base_url}{path}", params=params, headers=headers)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise RuntimeError("Monitoring API недоступен. Повторите запрос позже.") from exc

    async def summary(self, period: str = "24h") -> dict[str, Any]:
        return await self._get("/api/monitoring/summary", {"period": period})

    async def requests(self, period: str = "24h", sort: str = "cost", limit: int = 5) -> dict[str, Any]:
        return await self._get(
            "/api/monitoring/requests",
            {"period": period, "sort": sort, "limit": limit},
        )

    async def errors(self, period: str = "24h") -> dict[str, Any]:
        return await self._get("/api/monitoring/errors", {"period": period})

    async def alerts(self, limit: int = 10) -> dict[str, Any]:
        return await self._get("/api/monitoring/alerts", {"limit": limit})

    async def status(self) -> dict[str, Any]:
        return await self._get("/api/monitoring/status")


def parse_json(text: str | None, default: Any) -> Any:
    try:
        value = json.loads(text or "")
        return value
    except (TypeError, ValueError):
        return default
