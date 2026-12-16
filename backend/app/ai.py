"""AI-разбор входящего текста в Notion-подобные блоки."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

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


async def enrich(text: str, settings: Settings) -> Enrichment:
    if settings.ai_mock:
        return _mock(text)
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
            response = await client.post(
                f"{settings.ai_base_url}/chat/completions", json=body, headers=headers
            )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        parsed = _clean_json(content)
    except (httpx.HTTPError, KeyError, ValueError, IndexError) as exc:
        raise RuntimeError("AI-провайдер недоступен. Повторите запрос позже.") from exc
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


async def complete(messages: list[dict], settings: Settings, tools=None) -> dict:
    """Один ход модели. В тестовом режиме сетевых обращений нет."""
    if settings.ai_mock:
        from .offline import respond
        return respond(messages)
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
            response = await client.post(
                f"{settings.ai_base_url}/chat/completions", json=body, headers=headers
            )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
        if not isinstance(message, dict):
            raise ValueError
        return message
    except (httpx.HTTPError, KeyError, ValueError, IndexError, TypeError) as exc:
        raise RuntimeError("AI-провайдер недоступен. Повторите запрос позже.") from exc
