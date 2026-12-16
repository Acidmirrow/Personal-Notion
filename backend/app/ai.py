"""AI-разбор входящего текста в Notion-подобные блоки и вызовы модели."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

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

SYSTEM = """Ты AI Inbox. Преобразуй входящий текст в структуру заметки.
Верни только JSON без markdown:
{"title": "краткий заголовок", "summary": "1-2 предложения", "tags": ["тег"], "tasks": ["задача"], "blocks": [{"type": "heading|paragraph|task", "text": "..."}]}
Не выдумывай факты. Не дублируй задачи в summary. Если в тексте нет задач, верни пустой tasks."""

MOCK_TAGS = {
    "встреч": "встречи",
    "созвон": "встречи",
    "клиент": "клиенты",
    "заказ": "клиенты",
    "todo": "задачи",
    "задач": "задачи",
    "идея": "идеи",
}

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
Record = Callable[[dict[str, Any]], Any]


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


def _record_event(
    record: Record | None,
    *,
    kind: str,
    settings: Settings,
    started: float,
    status: str,
    usage: Any = None,
    tools: list[str] | None = None,
    error_type: str | None = None,
    retries: int = 0,
) -> None:
    if record is None:
        return
    prompt, completion, total = monitoring.usage_tokens(usage)
    try:
        record(
            {
                "kind": kind,
                "model": settings.ai_model,
                "status": status,
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": total,
                "cost_usd": monitoring.calculate_cost(settings, prompt, completion),
                "duration_ms": int(round((time.perf_counter() - started) * 1000)),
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
    raise RuntimeError("AI-провайдер недоступен. Повторите запрос позже.")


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


async def enrich(text: str, settings: Settings, record: Record | None = None) -> Enrichment:
    if settings.ai_mock:
        return _mock(text)
    started = time.perf_counter()
    retries_box = [0]
    usage: Any = None
    body = {
        "model": settings.ai_model,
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
            record, kind="enrich", settings=settings, started=started,
            status="error", usage=usage, error_type=type(exc).__name__, retries=retries_box[0],
        )
        raise RuntimeError("AI-провайдер недоступен. Повторите запрос позже.") from exc
    else:
        _record_event(
            record, kind="enrich", settings=settings, started=started,
            status="ok", usage=usage, retries=retries_box[0],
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


async def complete(
    messages: list[dict],
    settings: Settings,
    tools=None,
    record: Record | None = None,
    kind: str = "chat",
) -> dict:
    """Один ход модели. В тестовом режиме сетевых обращений нет."""
    if settings.ai_mock:
        from .offline import respond
        return respond(messages)
    started = time.perf_counter()
    retries_box = [0]
    usage: Any = None
    body = {"model": settings.ai_model, "messages": messages, "temperature": 0.1,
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
            record, kind=kind, settings=settings, started=started,
            status="error", usage=usage, error_type=type(exc).__name__, retries=retries_box[0],
        )
        raise RuntimeError("AI-провайдер недоступен. Повторите запрос позже.") from exc
    else:
        _record_event(
            record, kind=kind, settings=settings, started=started, status="ok",
            usage=usage, tools=_tool_names(message), retries=retries_box[0],
        )
        return message
