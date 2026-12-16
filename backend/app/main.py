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
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, ConfigDict

from .ai import enrich
from . import agent
from .auth import (
    COOKIE_NAME,
    SESSION_TTL_S,
    authenticate,
    create_token,
    current_user,
    require_user,
)
from .settings import Settings
from .store import Conflict, PageStore

settings = Settings.load()
store = PageStore(settings.db_path, settings.app_username)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield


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
    return {"pages": store.list_pages(min(max(limit, 1), 100))}


@app.get("/api/pages/{page_id}")
async def get_page(page_id: str, _user: str = Depends(_require_auth)) -> dict[str, Any]:
    page = store.get(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    return {"page": page}


@app.post("/api/pages")
async def create_page(
    payload: CreatePageRequest, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    generation = store.generation()
    try:
        enrichment = await enrich(payload.text, settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    page = store.create(
        title=payload.title or enrichment.title,
        summary=enrichment.summary,
        tags=enrichment.tags,
        blocks=enrichment.blocks,
        generation=generation,
    )
    return {"page": page, "ai_mode": enrichment.mode}


@app.post("/api/pages/bulk")
async def create_pages(
    payload: BulkCreatePagesRequest, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    generation = store.generation()
    created: list[dict[str, Any]] = []
    modes: set[str] = set()
    for item in payload.pages:
        try:
            enrichment = await enrich(item.text, settings)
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
        modes.add(enrichment.mode)
    return {"pages": created, "ai_mode": "live" if "live" in modes else "mock"}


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


@app.post("/api/chat")
async def ai_chat(payload: ChatRequest, _user: str = Depends(_require_auth)) -> dict[str, Any]:
    try:
        return await agent.respond(payload.message, settings, store)
    except RuntimeError as exc:
        raise HTTPException(503, "Не удалось получить ответ модели. Повторите запрос позже.") from exc


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    approve: StrictBool


@app.post("/api/chat/decision")
async def decide(payload: Decision, _user: str = Depends(_require_auth)):
    return await agent.decide(payload.id, payload.approve, settings, store)


@app.get("/api/chat/history")
async def chat_history(
    limit: int = 100, _user: str = Depends(_require_auth)
) -> dict[str, Any]:
    return {"messages": store.list_chat_messages(min(max(limit, 1), 200))}


@app.delete("/api/chat/history")
async def clear_chat_history(_user: str = Depends(_require_auth)) -> dict[str, bool]:
    store.clear_chat_messages()
    return {"ok": True}


# В нативном деплое backend отдаёт и собранный web, и API на одном порту.
_web_dir = os.getenv("WEB_DIST_DIR", "").strip()
if _web_dir and Path(_web_dir).is_dir():
    app.mount("/", StaticFiles(directory=_web_dir, html=True), name="web")
