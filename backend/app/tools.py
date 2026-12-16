"""Закрытый перечень инструментов. Операции записи возвращают только проект изменения."""
import uuid
from collections import Counter
from copy import deepcopy
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .store import PageStore

Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Tags = Annotated[list[Short], Field(max_length=12)]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Query(Args):
    query: Short


class Filter(Args):
    tag: Short | None = None
    created_from: date | None = None
    created_to: date | None = None
    checked: bool | None = None


class Page(Args):
    page_id: Short


class Count(Args):
    page_ids: list[Short] | None = Field(default=None, min_length=1, max_length=40)
    checked: bool | None = None
    previous_results: bool = False


class Create(Args):
    title: Short
    text: Text
    tags: Tags = Field(default_factory=list)
    tasks: list[Text] = Field(default_factory=list, max_length=12)


class CreatePages(Args):
    pages: list[Create] = Field(min_length=1, max_length=12)


class Edit(Page):
    title: Short | None = None
    text: Text | None = None
    tags: Tags | None = None


class AddTask(Page):
    text: Text


class AddTasks(Page):
    tasks: list[Text] = Field(min_length=1, max_length=20)


class EditTask(Page):
    task_id: Short
    text: Text | None = None
    checked: bool | None = None


Period = Literal["15m", "1h", "6h", "24h", "7d", "30d"]


class MonitoringSummary(Args):
    period: Period = "24h"


class MonitoringRequests(Args):
    period: Period = "24h"
    sort: Literal["cost", "duration"] = "cost"
    limit: int = Field(default=5, ge=1, le=20)


class MonitoringErrors(Args):
    period: Period = "24h"


class MonitoringAlerts(Args):
    limit: int = Field(default=10, ge=1, le=20)


REGISTRY = {
    "search_pages": (Query, "Найти заметки по подстроке в названии, тексте, тегах и задачах."),
    "filter_pages": (Filter, "Фильтр заметок по тегу, датам создания включительно (YYYY-MM-DD), наличию задач со статусом checked."),
    "get_page": (Page, "Прочитать заметку и ID задач. Обязательно перед изменением существующей заметки или задачи."),
    "count_tasks": (Count, "Посчитать задачи. checked=false — открытые. previous_results=true — все результаты последнего поиска/фильтра, иначе page_ids или все страницы."),
    "rag_search": (Query, "Найти фрагменты заметок для ответа на вопрос о фактах. Используй ключевые слова."),
    "create_page": (Create, "Предложить новую заметку с заголовком, текстом, тегами и задачами."),
    "create_pages": (CreatePages, "Предложить несколько новых заметок за один раз; каждая может содержать свои теги и несколько задач."),
    "update_page": (Edit, "Предложить заменить только указанные заголовок, текст или теги. Не меняет задачи."),
    "add_task": (AddTask, "Предложить новую задачу в заметке."),
    "add_tasks": (AddTasks, "Предложить несколько новых задач в одной заметке за один раз."),
    "update_task": (EditTask, "Предложить новое название или статус задачи. checked=true — выполнена."),
    "monitoring_summary": (MonitoringSummary, "Получить сводку мониторинга сервиса за период через API: расход, токены, время ответа, доля ошибок, самые дорогие и медленные запросы и инструменты."),
    "monitoring_requests": (MonitoringRequests, "Получить запросы к модели за период через API мониторинга с сортировкой по стоимости или длительности."),
    "monitoring_errors": (MonitoringErrors, "Получить разрез ошибок модели за период через API мониторинга."),
    "monitoring_alerts": (MonitoringAlerts, "Получить последние тревоги наблюдателя: всплеск ошибок или превышение бюджета."),
}
TOOLS = [{"type": "function", "function": {"name": name, "description": desc,
          "parameters": schema.model_json_schema()}} for name, (schema, desc) in REGISTRY.items()]


class Ask(Exception):
    """Требуется уточнение или операция недоступна."""


def tasks(page):
    return [b for b in page["blocks"] if b["type"] == "task"]


def matches(page, args):
    if isinstance(args, Query):
        parts = [page["title"], page["summary"], *page["tags"], *(b["text"] for b in page["blocks"])]
        return any(args.query.casefold() in part.casefold() for part in parts)
    created = page["created_at"][:10]
    return ((not args.tag or args.tag.casefold() in {t.casefold() for t in page["tags"]})
            and (not args.created_from or created >= args.created_from.isoformat())
            and (not args.created_to or created <= args.created_to.isoformat())
            and (args.checked is None or any(bool(t.get("checked")) == args.checked for t in tasks(page))))


class Tools:
    def __init__(self, store: PageStore, monitor=None):
        self.store = store
        self.monitor = monitor
        self.found = None
        self.ambiguous = set()
        self.opened = {}
        self.sources = []
        self.proposal = None

    async def run(self, name, raw):
        if name not in REGISTRY:
            raise Ask("Инструмент недоступен. Удалять данные можно только вручную.")
        args = REGISTRY[name][0].model_validate_json(raw)
        if name.startswith("monitoring_"):
            if self.monitor is None:
                raise Ask("Мониторинг недоступен. Проверьте настройки наблюдателя.")
            try:
                if name == "monitoring_summary":
                    return await self.monitor.summary(args.period)
                if name == "monitoring_requests":
                    return await self.monitor.requests(args.period, args.sort, args.limit)
                if name == "monitoring_errors":
                    return await self.monitor.errors(args.period)
                return await self.monitor.alerts(args.limit)
            except RuntimeError as exc:
                raise Ask("Мониторинг недоступен. Не удалось получить метрики. Повторите запрос позже.") from exc
        if name == "rag_search":
            self.sources = self.store.retrieve(args.query)
            if not self.sources:
                raise Ask("В заметках не нашёл подтверждения. Какие ключевые слова стоит проверить?")
            return {"sources": self.sources}
        if isinstance(args, (Query, Filter)):
            pages = [p for p in self.store.list_pages(-1) if matches(p, args)]
            self.found = {p["id"] for p in pages}
            counts = Counter(p["title"].casefold() for p in pages)
            self.ambiguous = {p["id"] for p in pages if counts[p["title"].casefold()] > 1}
            return {"total": len(pages), "pages": [{"id": p["id"], "title": p["title"],
                    "created_at": p["created_at"]} for p in pages[:40]]}
        if isinstance(args, Count):
            ids = set(args.page_ids or []) if args.page_ids else None
            if args.previous_results:
                if self.found is None or ids is not None:
                    raise Ask("По какой выборке посчитать задачи?")
                ids = self.found
            pages = [p for p in self.store.list_pages(-1) if ids is None or p["id"] in ids]
            if ids is not None and len(ids) != len(pages):
                raise Ask("Одна из заметок не найдена. Повторите поиск.")
            return {"count": sum(1 for p in pages for t in tasks(p)
                                 if args.checked is None or bool(t.get("checked")) == args.checked)}
        if name == "get_page":
            page = self.store.get(args.page_id)
            if page is None:
                raise Ask("Заметка не найдена. Уточните название.")
            self.opened[args.page_id] = page
            return {"id": page["id"], "title": page["title"], "text": page["summary"][:3000],
                    "tags": page["tags"], "tasks": [{"id": t["id"], "text": t["text"][:240],
                    "checked": bool(t.get("checked"))} for t in tasks(page)[:40]]}
        self.proposal = self._prepare(name, args)
        return {"pending": True}

    def _prepare(self, name, args):
        def block(kind, text):
            return {"id": uuid.uuid4().hex, "type": kind, "text": text}

        if isinstance(args, Create):
            blocks = [block("heading", args.title), block("paragraph", args.text)]
            blocks.extend(block("task", task) for task in args.tasks)
            changes = dict(title=args.title, summary=args.text, tags=args.tags, blocks=blocks)
            lines = [f"Создать заметку «{args.title}»", args.text]
            if args.tags:
                lines.append("Теги: " + ", ".join(args.tags))
            lines.extend("+ Задача: " + task for task in args.tasks)
            return {"name": name, "preview": "\n".join(lines), "changes": changes}

        if isinstance(args, CreatePages):
            prepared = []
            lines = []
            for index, item in enumerate(args.pages, 1):
                blocks = [block("heading", item.title), block("paragraph", item.text)]
                blocks.extend(block("task", task) for task in item.tasks)
                prepared.append(
                    dict(title=item.title, summary=item.text, tags=item.tags, blocks=blocks)
                )
                lines.append(f"{index}. Создать заметку «{item.title}»")
                lines.append(item.text)
                if item.tags:
                    lines.append("   Теги: " + ", ".join(item.tags))
                lines.extend("   + Задача: " + task for task in item.tasks)
            return {
                "name": name,
                "preview": "\n".join(lines),
                "changes": {"pages": prepared},
            }

        if args.page_id in self.ambiguous:
            raise Ask("Есть несколько заметок с таким названием. Уточните дату или тег нужной заметки?")
        page = self.opened.get(args.page_id)
        if not page:
            raise Ask("Какую заметку нужно изменить? Уточните её название.")
        blocks = deepcopy(page["blocks"])
        changes = {"blocks": blocks}
        lines = [f'Заметка «{page["title"]}»']
        if isinstance(args, Edit):
            for field, value, kind, label in [("title", args.title, "heading", "Название"),
                                               ("summary", args.text, "paragraph", "Текст"),
                                               ("tags", args.tags, None, "Теги")]:
                if value is None or value == page[field]:
                    continue
                old = page[field]
                changes[field] = value
                if kind:
                    item = next((b for b in blocks if b["type"] == kind), None)
                    if item:
                        item["text"] = value
                    else:
                        blocks.insert(0 if kind == "heading" else 1, block(kind, value))
                else:
                    old, value = ", ".join(old) or "—", ", ".join(value) or "—"
                lines.append(f"{label}: {old} → {value}")
        elif isinstance(args, AddTask):
            blocks.append(block("task", args.text))
            lines.append("+ Задача: " + args.text)
        elif isinstance(args, AddTasks):
            for task_text in args.tasks:
                blocks.append(block("task", task_text))
                lines.append("+ Задача: " + task_text)
        elif isinstance(args, EditTask):
            task = next((b for b in blocks if b["type"] == "task" and b["id"] == args.task_id), None)
            if task is None:
                raise Ask("Задача не найдена. Как она называется?")
            if sum(t["text"] == task["text"] for t in tasks(page)) > 1:
                raise Ask("В заметке несколько одинаковых задач. Какую из них нужно изменить?")
            if args.text and args.text != task["text"]:
                lines.append(f'Задача: {task["text"]} → {args.text}')
                task["text"] = args.text
            if args.checked is not None and args.checked != bool(task.get("checked")):
                status = "открыта → выполнена" if args.checked else "выполнена → открыта"
                lines.append(f'{task["text"]}: {status}')
                task["checked"] = args.checked
        if len(lines) == 1:
            raise Ask("Что именно нужно изменить? Новые значения не указаны или совпадают с текущими.")
        return {"name": name, "page_id": args.page_id, "version": page["updated_at"],
                "preview": "\n".join(lines), "changes": changes}
