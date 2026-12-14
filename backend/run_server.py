"""Точка входа для автономного Linux-бинарника AI Inbox (PyInstaller)."""

from __future__ import annotations

import os

import uvicorn

from app.main import app


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("AI_INBOX_PORT", "8031")),
        log_level="info",
    )
