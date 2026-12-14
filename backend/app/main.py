"""AI Inbox API: Notion-подобные страницы + AI-разбор входящего текста."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .ai import enrich
from .settings import Settings
from .store import PageStore

settings = Settings.load()
store = PageStore(settings.db_path)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield


app = FastAPI(title="AI Inbox", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreatePageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    title: str | None = Field(default=None, max_length=180)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "personal-notion",
        "ai": settings.public(),
    }


@app.get("/api/pages")
async def list_pages(limit: int = 50) -> dict[str, Any]:
    return {"pages": store.list_pages(min(max(limit, 1), 100))}


@app.get("/api/pages/{page_id}")
async def get_page(page_id: str) -> dict[str, Any]:
    page = store.get(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")
    return {"page": page}


@app.post("/api/pages")
async def create_page(payload: CreatePageRequest) -> dict[str, Any]:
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


# В нативном деплое backend отдаёт и собранный web, и API на одном порту.
_web_dir = os.getenv("WEB_DIST_DIR", "").strip()
if _web_dir and Path(_web_dir).is_dir():
    app.mount("/", StaticFiles(directory=_web_dir, html=True), name="web")
