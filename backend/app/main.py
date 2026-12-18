"""Personal Notion API: страницы, AI-разбор, AI-чат и закрытый доступ."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, StrictBool, ConfigDict

from .ai import enrich_cached
from . import agent, butterfly, monitoring
from .auth import (
    COOKIE_NAME,
    SESSION_TTL_S,
    authenticate,
    create_token,
    current_user,
    require_user,
)
from .privacy import redact, safe_fields
from .settings import Settings
from .store import Conflict, PageStore
from .watcher import Watcher

settings = Settings.load()
store = PageStore(settings.db_path, settings.app_username)


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    watcher = None
    if settings.watcher_enabled:
        watcher = Watcher(settings, store)
        app_instance.state.watcher = watcher
        await watcher.start()
    yield
    if watcher is not None:
        await watcher.stop()


app = FastAPI(title="Personal Notion", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _require_auth(request: Request) -> str:
    return require_user(request, settings)


class CreatePageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    title: str | None = Field(default=None, max_length=180)


class BulkCreatePagesRequest(BaseModel):
    pages: list[CreatePageRequest] = Field(min_length=1, max_length=12)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=500)


class ChatHistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    history: list[ChatHistoryItem] = Field(default_factory=list, max_length=20)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "personal-notion",
        "ai": settings.public(),
        "monitoring": {
            "enabled": settings.watcher_enabled,
            "metrics": "/metrics",
            "webhook_configured": bool(settings.watcher_webhook_url),
        },
    }


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> str:
    """Prometheus scrape endpoint: агрегаты без пользовательских текстов."""
    return monitoring.prometheus_text(store.list_ai_events(), store.cache_stats())


def _period_start(period: str) -> str:
    try:
        return monitoring.parse_period(period)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Неизвестный период") from exc


@app.get("/api/monitoring/summary")
async def monitoring_summary(period: str = "24h", _user: str = Depends(_require_auth)) -> dict[str, Any]:
    start = _period_start(period)
    return monitoring.summarize(
        store.list_ai_events(since=start), period, store.cache_stats(since=start)
    )


@app.post("/api/monitoring/measure")
async def monitoring_measure_now(_user: str = Depends(_require_auth)) -> dict[str, Any]:
    """Кнопка «Замерить»: снимок метрик и сравнение с базой Дня 33 без вызова модели."""
    return monitoring.measure_lesson34(store, settings)


@app.get("/api/limits/status")
async def limits_status(_user: str = Depends(_require_auth)) -> dict[str, Any]:
    return store.limits_status(
        user_daily_limit=settings.user_daily_limit,
        daily_budget_usd=settings.daily_budget_usd,
    )


def _require_capacity(endpoint: str) -> None:
    allowed, reason, retry_after = store.reserve_request(
        user_daily_limit=settings.user_daily_limit,
        daily_budget_usd=settings.daily_budget_usd,
        endpoint=endpoint,
    )
    if allowed:
        return
    if reason == "user_daily_limit":
        detail = "Достигнут дневной лимит запросов. Попробуйте завтра."
    else:
        detail = "Дневной бюджет сервиса исчерпан. Попробуйте завтра."
    raise HTTPException(status_code=429, detail=detail, headers={"Retry-After": str(retry_after)})


@app.get("/api/monitoring/requests")
async def monitoring_requests(
    period: str = "24h",
    sort: Literal["cost", "duration"] = "cost",
    limit: int = 10,
    _user: str = Depends(_require_auth),
) -> dict[str, Any]:
    start = _period_start(period)
    return {
        "period": period,
        "sort": sort,
        "requests": monitoring.select_requests(
            store.list_ai_events(since=start), sort, min(max(limit, 1), 50)
        ),
    }


@app.get("/api/monitoring/errors")
async def monitoring_errors(period: str = "24h", _user: str = Depends(_require_auth)) -> dict[str, Any]:
    start = _period_start(period)
    return monitoring.errors_summary(store.list_ai_events(since=start), period)


@app.get("/api/monitoring/reports")
async def monitoring_reports(
    limit: int = 10, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    return {"reports": store.list_watch_reports(min(max(limit, 1), 50))}


@app.get("/api/monitoring/alerts")
async def monitoring_alerts(
    limit: int = 20, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    return {"alerts": store.list_watch_alerts(min(max(limit, 1), 50))}


@app.post("/api/monitoring/report")
async def monitoring_report_now(_user: str = Depends(_require_auth)) -> dict[str, Any]:
    watcher = getattr(app.state, "watcher", None) or Watcher(settings, store)
    report = await watcher.generate_report(force=True)
    return {"report": report}


@app.post("/api/monitoring/check")
async def monitoring_check_now(_user: str = Depends(_require_auth)) -> dict[str, Any]:
    watcher = getattr(app.state, "watcher", None) or Watcher(settings, store)
    return {"alerts": await watcher.check_alerts()}


@app.get("/api/monitoring/status")
async def monitoring_status(_user: str = Depends(_require_auth)) -> dict[str, Any]:
    reports = store.list_watch_reports(1)
    alerts = store.list_watch_alerts(1)
    return {
        "status": "ok",
        "service": "personal-notion",
        "watcher": {
            "enabled": settings.watcher_enabled,
            "check_interval_s": settings.watcher_check_interval_s,
            "report_interval_s": settings.watcher_report_interval_s,
            "error_rate_threshold": settings.watcher_error_rate_threshold,
            "min_requests": settings.watcher_min_requests,
            "alert_cooldown_s": settings.watcher_alert_cooldown_s,
            "budget_usd": settings.watcher_budget_usd,
            "webhook_configured": bool(settings.watcher_webhook_url),
        },
        "prometheus": {
            "metrics_path": "/metrics",
            "scrape_interval_s": 15,
            "ready": True,
        },
        "latest_report": reports[0] if reports else None,
        "latest_alert": alerts[0] if alerts else None,
        "limits": store.limits_status(
            user_daily_limit=settings.user_daily_limit,
            daily_budget_usd=settings.daily_budget_usd,
        ),
        "cache": store.cache_stats(),
    }


@app.post("/api/auth/login")
async def login(payload: LoginRequest, response: Response) -> dict[str, Any]:
    if not authenticate(payload.username, payload.password, settings):
        raise HTTPException(status_code=401, detail="Неверное имя пользователя или пароль")
    token = create_token(settings.app_username, settings)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_S,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )
    return {"authenticated": True, "access_token": token}


@app.get("/api/auth/me")
async def me(request: Request) -> dict[str, bool]:
    return {"authenticated": current_user(request, settings) is not None}


@app.post("/api/auth/logout")
async def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@app.get("/api/pages")
async def list_pages(
    limit: int = 50, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    # Клиенты используют заголовок и описание для события. Маскируем до обрезки в UI,
    # не меняя оригиналы и версии, которые понадобятся при подтверждении плана.
    return {"pages": safe_fields(store.list_pages(min(max(limit, 1), 100)))}


@app.get("/api/pages/{page_id}")
async def get_page(page_id: str, _user: str = Depends(_require_auth)) -> dict[str, Any]:
    page = store.get(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    return {"page": safe_fields(page)}


@app.post("/api/pages")
async def create_page(
    payload: CreatePageRequest, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    _require_capacity("pages")
    generation = store.generation()
    try:
        enrichment, mode = await enrich_cached(redact(payload.text), settings, store)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    page = store.create(
        title=payload.title or enrichment.title,
        summary=enrichment.summary,
        tags=enrichment.tags,
        blocks=enrichment.blocks,
        generation=generation,
    )
    return {"page": safe_fields(page), "ai_mode": mode}


@app.post("/api/pages/bulk")
async def create_pages(
    payload: BulkCreatePagesRequest, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    _require_capacity("pages/bulk")
    generation = store.generation()
    created: list[dict[str, Any]] = []
    modes: set[str] = set()
    for item in payload.pages:
        try:
            enrichment, mode = await enrich_cached(redact(item.text), settings, store)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        page = store.create(
            title=item.title or enrichment.title,
            summary=enrichment.summary,
            tags=enrichment.tags,
            blocks=enrichment.blocks,
            generation=generation,
        )
        created.append(page)
        modes.add(mode)
    combined = "live" if "live" in modes else "cache" if "cache" in modes else "mock"
    return {"pages": safe_fields(created), "ai_mode": combined}


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _exc: RequestValidationError):
    # Не отражаем содержимое полей формы, включая данные авторизации.
    return JSONResponse(status_code=422, content={"detail": "Проверьте обязательные поля и формат данных."})


@app.exception_handler(Conflict)
async def conflict(_request: Request, _exc: Conflict):
    return JSONResponse(status_code=409, content={"detail": "Данные изменились или подтверждение устарело. Повторите запрос."})


class ManualDelete(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: StrictBool = Field(...)


class DeleteItem(ManualDelete):
    version: str = Field(min_length=1, max_length=50)


def _check_delete(payload: ManualDelete):
    if not payload.confirm:
        raise HTTPException(422, "Требуется подтверждение удаления")


@app.delete("/api/workspace")
async def reset_workspace(payload: ManualDelete, _user: str = Depends(_require_auth)):
    _check_delete(payload)
    store.clear_chat_messages(workspace=True)
    return {"ok": True}


@app.delete("/api/pages/{page_id}")
async def delete_page(page_id: str, payload: DeleteItem, _user: str = Depends(_require_auth)):
    _check_delete(payload)
    store.remove(page_id, payload.version)
    return {"ok": True}


@app.delete("/api/pages/{page_id}/tasks/{task_id}")
async def delete_task(page_id: str, task_id: str, payload: DeleteItem, _user: str = Depends(_require_auth)):
    _check_delete(payload)
    store.remove(page_id, payload.version, task_id)
    return {"ok": True}


@app.post("/api/butterfly/analyze")
async def analyze_impact(payload: butterfly.Analysis, _user: str = Depends(_require_auth)):
    if not payload.manual:
        _require_capacity("butterfly")
    return await butterfly.analyze(payload, store, settings)


@app.post("/api/butterfly/preview")
def preview_impact(payload: butterfly.Plan, _user: str = Depends(_require_auth)):
    return butterfly.preview(payload, store, settings)


@app.post("/api/butterfly/apply")
def apply_impact(payload: butterfly.Approval, _user: str = Depends(_require_auth)):
    return butterfly.apply(payload, store, settings)


@app.post("/api/chat")
async def ai_chat(payload: ChatRequest, _user: str = Depends(_require_auth)) -> dict[str, Any]:
    _require_capacity("chat")
    try:
        return safe_fields(await agent.respond(payload.message, settings, store))
    except RuntimeError as exc:
        detail = str(exc) if str(exc) else "Не удалось получить ответ модели. Повторите запрос позже."
        raise HTTPException(503, detail) from exc


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    approve: StrictBool


@app.post("/api/chat/decision")
async def decide(payload: Decision, _user: str = Depends(_require_auth)):
    return safe_fields(await agent.decide(payload.id, payload.approve, settings, store))


@app.get("/api/chat/history")
async def chat_history(
    limit: int = 100, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    return {"messages": safe_fields(store.list_chat_messages(min(max(limit, 1), 200)))}


@app.delete("/api/chat/history")
async def clear_chat_history(_user: str = Depends(_require_auth)) -> dict[str, bool]:
    store.clear_chat_messages()
    return {"ok": True}


# В нативном деплое backend отдаёт и собранный web, и API на одном порту.
_web_dir = os.getenv("WEB_DIST_DIR", "").strip()
if _web_dir and Path(_web_dir).is_dir():
    app.mount("/", StaticFiles(directory=_web_dir, html=True), name="web")
