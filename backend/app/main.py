"""Personal Notion API: страницы, AI-разбор, AI-чат и закрытый доступ."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .ai import chat, enrich
from .auth import (
    COOKIE_NAME,
    SESSION_TTL_S,
    authenticate,
    create_token,
    current_user,
    require_user,
)
from .settings import Settings
from .store import PageStore

settings = Settings.load()
store = PageStore(settings.db_path)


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
    try:
        enrichment = await enrich(payload.text, settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    page = store.create(
        title=payload.title or enrichment.title,
        summary=enrichment.summary,
        tags=enrichment.tags,
        blocks=enrichment.blocks,
    )
    return {"page": page, "ai_mode": enrichment.mode}


@app.post("/api/chat")
async def ai_chat(payload: ChatRequest, _user: str = Depends(_require_auth)) -> dict[str, Any]:
    # Каноническая история хранится в SQLite и общая для web/mobile.
    history = [
        {"role": item["role"], "content": item["content"]}
        for item in store.list_chat_messages(12)
    ]
    try:
        result = await chat(payload.message, history, settings)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    store.add_chat_exchange(payload.message, result.reply)
    return {"reply": result.reply, "model": result.model}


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
