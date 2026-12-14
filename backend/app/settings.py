"""Настройки AI Inbox: ключ AI остаётся только на сервере."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    ai_base_url: str
    ai_api_key: str
    ai_model: str
    ai_timeout_s: float
    ai_mock: bool
    db_path: Path

    @classmethod
    def load(cls) -> "Settings":
        key = os.getenv("AI_API_KEY", "").strip()
        return cls(
            ai_base_url=os.getenv("AI_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip("/"),
            ai_api_key=key,
            ai_model=os.getenv("AI_MODEL", "deepseek-v4.1-flash").strip(),
            ai_timeout_s=float(os.getenv("AI_TIMEOUT", "120")),
            ai_mock=os.getenv("AI_MOCK", "1" if not key else "0").strip() == "1",
            db_path=Path(os.getenv("INBOX_DB_PATH", "/data/inbox.db")),
        )

    @property
    def ai_mode(self) -> str:
        return "mock" if self.ai_mock else "live"

    def public(self) -> dict[str, object]:
        return {
            "model": self.ai_model,
            "mode": self.ai_mode,
            "configured": bool(self.ai_api_key),
        }
