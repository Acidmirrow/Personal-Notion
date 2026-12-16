"""Настройки Personal Notion: ключ AI и пароль остаются только на сервере."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

FIXED_AI_MODEL = "deepseek-v4.1-flash"


@dataclass(frozen=True)
class Settings:
    ai_base_url: str
    ai_api_key: str
    ai_model: str
    ai_timeout_s: float
    ai_mock: bool
    db_path: Path
    app_username: str
    app_password_hash: str
    app_session_secret: str
    cookie_secure: bool

    @classmethod
    def load(cls) -> "Settings":
        key = os.getenv("AI_API_KEY", "").strip()
        return cls(
            ai_base_url=os.getenv("AI_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip("/"),
            ai_api_key=key,
            # Модель жёстко зафиксирована: другие модели через интерфейс недоступны.
            ai_model=FIXED_AI_MODEL,
            ai_timeout_s=float(os.getenv("AI_TIMEOUT", "120")),
            # Только явный тестовый флаг: в production всегда live-модель.
            ai_mock=os.getenv("AI_MOCK", "0").strip() == "1",
            db_path=Path(os.getenv("INBOX_DB_PATH", "/data/inbox.db")),
            app_username=os.getenv("APP_USERNAME", "").strip(),
            app_password_hash=os.getenv("APP_PASSWORD_HASH", "").strip(),
            app_session_secret=os.getenv("APP_SESSION_SECRET", "").strip()
            or secrets.token_urlsafe(48),
            cookie_secure=os.getenv("COOKIE_SECURE", "0").strip() == "1",
        )

    @property
    def ai_mode(self) -> str:
        return "mock" if self.ai_mock else "live"

    @property
    def auth_configured(self) -> bool:
        return bool(self.app_username and self.app_password_hash)

    def public(self) -> dict[str, object]:
        return {
            "model": self.ai_model,
            "mode": self.ai_mode,
            "configured": bool(self.ai_api_key),
        }
