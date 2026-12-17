"""AI-разбор, вызовы модели, кэш, очередь и обработка отказов."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable
from weakref import WeakKeyDictionary

import httpx

from . import monitoring
from .settings import Settings

AI_HEADERS = {
    "Accept": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

# Версия версии промпта в коде: из промпта убрано поле blocks — оно не влияло
# на результат (_blocks_from строит блоки по title/summary/tasks).
PROMPT_VERSION = monitoring.PROMPT_VERSION

SYSTEM = """Ты AI Inbox. Верни только JSON без markdown:
{"title": "краткий заголовок", "summary": "1-2 предложения", "tags": ["тег"], "tasks": ["задача"]}
Не выдумывай факты. Не дублируй задачи в summary. Если задач нет — пустой tasks."""

MOCK_TAGS = {
    "встреч": "встречи",
    "созвон": "встречи",
    "клиент": "клиенты",
    "заказ": "клиенты",
    "todo": "задачи",
    "задач": "задачи",
    "идея": "идеи",
}

_RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}
Record = Callable[[dict[str, Any]], Any]

_limiters: WeakKeyDictionary = WeakKeyDictionary()
_locks: WeakKeyDictionary = WeakKeyDictionary()


class QueueTimeout(Exception):
    """Ожидание слота очереди превысило лимит."""


@dataclass
class Enrichment:
    title: str
    summary: str
    tags: list[str]
    tasks: list[str]
    blocks: list[dict[str, Any]]
    mode: str = "mock"


def _clean_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        raw = raw[start : end + 1]
    return json.loads(raw)


def _key_lock(key: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    by_key = _locks.get(loop)
    if by_key is None:
        by_key = {}
        _locks[loop] = by_key
    lock = by_key.get(key)
    if lock is None:
        lock = asyncio.Lock()
        by_key[key] = lock
    return lock


def _limiter(settings: Settings) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    by_limit = _limiters.get(loop)
    if by_limit is None:
        by_limit = {}
        _limiters[loop] = by_limit
    size = max(1, settings.ai_max_concurrency)
    limiter = by_limit.get(size)
    if limiter is None:
        limiter = asyncio.Semaphore(size)
        by_limit[size] = limiter
    return limiter


async def _acquire_slot(settings: Settings, started: float) -> tuple[asyncio.Semaphore, int]:
    limiter = _limiter(settings)
    queue_started = time.perf_counter()
    try:
        await asyncio.wait_for(limiter.acquire(), timeout=max(0.05, settings.ai_queue_timeout_s))
    except asyncio.TimeoutError as exc:
        raise QueueTimeout(str(int(round((time.perf_counter() - started) * 1000)))) from exc
    return limiter, int(round((time.perf_counter() - queue_started) * 1000))


def _provider_message(exc: BaseException) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "AI-провайдер не ответил вовремя. Повторите запрос позже."
    if isinstance(exc, httpx.HTTPStatusError):
        return "AI-провайдер вернул ошибку. Повторите запрос позже."
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        return "AI-провайдер вернул некорректный ответ. Повторите запрос позже."
    return "AI-провайдер временно недоступен. Повторите запрос позже."


def _record_event(
    record: Record | None,
    *,
    kind: str,
    settings: Settings,
    model: str,
    started: float,
    status: str,
    usage: Any = None,
    tools: list[str] | None = None,
    error_type: str | None = None,
    retries: int = 0,
    queue_ms: int = 0,
) -> None:
    if record is None:
        return
    prompt, completion, total = monitoring.usage_tokens(usage)
    try:
        record(
            {
                "kind": kind,
                "model": model,
                "status": status,
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": total,
                "cost_usd": monitoring.calculate_cost(settings, prompt, completion, model),
                "duration_ms": int(round((time.perf_counter() - started) * 1000)),
                "queue_ms": max(0, int(queue_ms)),
                "tools": tools or [],
                "error_type": error_type,
                "retries": retries,
            }
        )
    except Exception:  # noqa: BLE001
        # Метрики не должны ломать основной ответ.
        pass


def _tool_names(message: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        function = call.get("function")
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            names.append(function["name"])
    return names


async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    *,
    body: dict[str, Any],
    headers: dict[str, str],
    retries_box: list[int],
) -> httpx.Response:
    for attempt in range(2):
        try:
            response = await client.post(url, json=body, headers=headers)
            if response.status_code in _RETRYABLE_STATUS and attempt == 0:
                retries_box[0] += 1
                await asyncio.sleep(0.5)
                continue
            response.raise_for_status()
            return response
        except httpx.TransportError:
            if attempt == 0:
                retries_box[0] += 1
                await asyncio.sleep(0.5)
                continue
            raise
    raise RuntimeError("AI-провайдер временно недоступен. Повторите запрос позже.")


def _mock(text: str) -> Enrichment:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    title = (lines[0] if lines else "Без названия")[:90]
    tasks = []
    body_lines = []
    for index, line in enumerate(lines):
        match = re.match(r"^(?:[-*]\s*)?(?:\[\s?\]\s*)?(?:todo|задача)\s*[:\-]\s*(.+)$", line, re.IGNORECASE)
        if match:
            tasks.append(match.group(1).strip())
        elif index:
            body_lines.append(line)
    lowered = text.lower()
    tags = [tag for key, tag in MOCK_TAGS.items() if key in lowered]
    if not tags:
        tags = ["inbox"]
    summary = " ".join(body_lines)[:240]
    blocks: list[dict[str, Any]] = [{"type": "heading", "text": title}]
    if summary:
        blocks.append({"type": "paragraph", "text": summary})
    blocks.extend({"type": "task", "text": task} for task in tasks)
    return Enrichment(
        title=title,
        summary=summary,
        tags=list(dict.fromkeys(tags))[:5],
        tasks=tasks[:10],
        blocks=blocks,
        mode="mock",
    )


def _blocks_from(enrichment: dict[str, Any], fallback_title: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    title = str(enrichment.get("title") or fallback_title).strip()
    summary = str(enrichment.get("summary") or "").strip()
    if title:
        result.append({"type": "heading", "text": title})
    if summary:
        result.append({"type": "paragraph", "text": summary})
    for task in enrichment.get("tasks") or []:
        if isinstance(task, str) and task.strip():
            result.append({"type": "task", "text": task.strip()})
    return result


def enrich_model(settings: Settings) -> str:
    return settings.ai_cheap_model or settings.ai_model


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).casefold()


def enrich_cache_key(settings: Settings, text: str) -> str:
    raw = f"enrich|{PROMPT_VERSION}|{enrich_model(settings)}|{_normalize(text)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def enrich(text: str, settings: Settings, record: Record | None = None) -> Enrichment:
    if settings.ai_mock:
        return _mock(text)
    started = time.perf_counter()
    retries_box = [0]
    usage: Any = None
    model = enrich_model(settings)
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": text[:12_000]},
        ],
        "temperature": 0.1,
        "max_tokens": 800,
    }
    headers = {"Authorization": f"Bearer {settings.ai_api_key}", **AI_HEADERS}
    if "opencode.ai" in settings.ai_base_url:
        headers.update(
            {
                "x-opencode-session": "ai-inbox-service",
                "HTTP-Referer": "https://ai-inbox.local",
                "X-Title": "AI Inbox Service",
            }
        )
    try:
        limiter, queue_ms = await _acquire_slot(settings, started)
    except QueueTimeout as exc:
        queue_ms = int(exc.args[0]) if exc.args else 0
        _record_event(
            record, kind="enrich", settings=settings, model=model, started=started,
            status="error", error_type="QueueTimeout", queue_ms=queue_ms,
        )
        raise RuntimeError("Сервис занят. Повторите запрос через несколько секунд.") from exc
    try:
        async with httpx.AsyncClient(timeout=settings.ai_timeout_s) as client:
            response = await _post_with_retry(
                client, f"{settings.ai_base_url}/chat/completions", body=body, headers=headers,
                retries_box=retries_box,
            )
        data = response.json()
        usage = data.get("usage")
        content = data["choices"][0]["message"]["content"]
        parsed = _clean_json(content)
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
        _record_event(
            record, kind="enrich", settings=settings, model=model, started=started,
            status="error", usage=usage, error_type=type(exc).__name__,
            retries=retries_box[0], queue_ms=queue_ms,
        )
        raise RuntimeError(_provider_message(exc)) from exc
    else:
        _record_event(
            record, kind="enrich", settings=settings, model=model, started=started,
            status="ok", usage=usage, retries=retries_box[0], queue_ms=queue_ms,
        )
        title = str(parsed.get("title") or "Без названия").strip()[:140]
        summary = str(parsed.get("summary") or "").strip()
        tags = [str(item).strip() for item in parsed.get("tags") or [] if str(item).strip()][:6]
        tasks = [str(item).strip() for item in parsed.get("tasks") or [] if str(item).strip()][:12]
        blocks = _blocks_from({"title": title, "summary": summary, "tasks": tasks}, title)
        return Enrichment(
            title=title,
            summary=summary,
            tags=tags or ["inbox"],
            tasks=tasks,
            blocks=blocks,
            mode="live",
        )
    finally:
        limiter.release()


async def enrich_cached(text: str, settings: Settings, store) -> tuple[Enrichment, str]:
    """Разбор заметки с кэшем повторяющихся текстов (ключ без пользовательских данных)."""
    if settings.ai_mock or not settings.cache_enabled:
        enrichment = await enrich(text, settings, record=store.record_ai_event)
        return enrichment, enrichment.mode
    key = enrich_cache_key(settings, text)
    cached = store.cache_get(key, "enrich")
    if cached:
        return Enrichment(**cached), "cache"
    # Single-flight: одновременные одинаковые запросы ждут один вызов модели и получают кэш.
    async with _key_lock("enrich:" + key):
        cached = store.cache_get(key, "enrich")
        if cached:
            return Enrichment(**cached), "cache"
        events: list[dict[str, Any]] = []

        def capture(event: dict[str, Any]) -> None:
            events.append(event)
            store.record_ai_event(event)

        enrichment = await enrich(text, settings, record=capture)
        if events and events[-1].get("status") == "ok":
            event = events[-1]
            store.cache_put(
                key, kind="enrich", model=str(event.get("model") or enrich_model(settings)),
                value=asdict(enrichment), ttl_s=settings.cache_ttl_s,
                unit_tokens=int(event.get("total_tokens") or 0),
                unit_cost_usd=float(event.get("cost_usd") or 0.0),
            )
        return enrichment, enrichment.mode


async def complete(
    messages: list[dict],
    settings: Settings,
    tools=None,
    record: Record | None = None,
    kind: str = "chat",
    model: str | None = None,
) -> dict:
    """Один ход модели. В тестовом режиме сетевых обращений нет."""
    if settings.ai_mock:
        from .offline import respond
        return respond(messages)
    started = time.perf_counter()
    retries_box = [0]
    usage: Any = None
    model = model or settings.ai_model
    body = {"model": model, "messages": messages, "temperature": 0.1,
            "max_tokens": 2400}
    if tools:
        body.update(tools=tools, tool_choice="auto", parallel_tool_calls=False)
    headers = {"Authorization": f"Bearer {settings.ai_api_key}", **AI_HEADERS}
    if "opencode.ai" in settings.ai_base_url:
        headers.update(
            {
                "x-opencode-session": "personal-notion-chat",
                "HTTP-Referer": "https://personal-notion.local",
                "X-Title": "Personal Notion Chat",
            }
        )
    try:
        limiter, queue_ms = await _acquire_slot(settings, started)
    except QueueTimeout as exc:
        queue_ms = int(exc.args[0]) if exc.args else 0
        _record_event(
            record, kind=kind, settings=settings, model=model, started=started,
            status="error", error_type="QueueTimeout", queue_ms=queue_ms,
        )
        raise RuntimeError("Сервис занят. Повторите запрос через несколько секунд.") from exc
    try:
        async with httpx.AsyncClient(timeout=settings.ai_timeout_s) as client:
            response = await _post_with_retry(
                client, f"{settings.ai_base_url}/chat/completions", body=body, headers=headers,
                retries_box=retries_box,
            )
        data = response.json()
        usage = data.get("usage")
        message = data["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
        _record_event(
            record, kind=kind, settings=settings, model=model, started=started,
            status="error", usage=usage, error_type=type(exc).__name__,
            retries=retries_box[0], queue_ms=queue_ms,
        )
        raise RuntimeError(_provider_message(exc)) from exc
    else:
        _record_event(
            record, kind=kind, settings=settings, model=model, started=started, status="ok",
            usage=usage, tools=_tool_names(message), retries=retries_box[0], queue_ms=queue_ms,
        )
        return message
    finally:
        limiter.release()
