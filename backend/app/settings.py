"""Настройки Personal Notion: ключ AI и пароль остаются только на сервере."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

FIXED_AI_MODEL = "deepseek-v4.1-flash"
# Разрешённая пользователем модель для простых сценариев (урок 34).
CHEAP_AI_MODEL = "deepseek-v4.1-flash-fast"


@dataclass(frozen=True)
class Settings:
    ai_base_url: str
    ai_api_key: str
    ai_model: str
    ai_cheap_model: str
    ai_timeout_s: float
    ai_max_concurrency: int
    ai_queue_timeout_s: float
    ai_mock: bool
    db_path: Path
    app_username: str
    app_password_hash: str
    app_session_secret: str
    cookie_secure: bool
    price_input_per_1m: float
    price_output_per_1m: float
    cheap_price_input_per_1m: float
    cheap_price_output_per_1m: float
    cache_enabled: bool
    cache_ttl_s: float
    chat_cache_ttl_s: float
    user_daily_limit: int
    daily_budget_usd: float
    monitoring_base_url: str
    monitoring_timeout_s: float
    watcher_enabled: bool
    watcher_check_interval_s: float
    watcher_report_interval_s: float
    watcher_error_rate_threshold: float
    watcher_min_requests: int
    watcher_alert_cooldown_s: float
    watcher_budget_usd: float
    watcher_webhook_url: str

    @classmethod
    def load(cls) -> "Settings":
        key = os.getenv("AI_API_KEY", "").strip()

        def number(name: str, default: float) -> float:
            try:
                return float(os.getenv(name, str(default)))
            except ValueError:
                return default

        return cls(
            ai_base_url=os.getenv("AI_BASE_URL", "https://opencode.ai/zen/go/v1").rstrip("/"),
            ai_api_key=key,
            # Модель жёстко зафиксирована: другие модели через интерфейс недоступны.
            ai_model=FIXED_AI_MODEL,
            ai_cheap_model=os.getenv("AI_CHEAP_MODEL", CHEAP_AI_MODEL).strip() or CHEAP_AI_MODEL,
            ai_timeout_s=number("AI_TIMEOUT", 45),
            ai_max_concurrency=max(1, int(number("AI_MAX_CONCURRENCY", 3))),
            ai_queue_timeout_s=number("AI_QUEUE_TIMEOUT_S", 25),
            # Только явный тестовый флаг: в production всегда live-модель.
            ai_mock=os.getenv("AI_MOCK", "0").strip() == "1",
            db_path=Path(os.getenv("INBOX_DB_PATH", "/data/inbox.db")),
            app_username=os.getenv("APP_USERNAME", "").strip(),
            app_password_hash=os.getenv("APP_PASSWORD_HASH", "").strip(),
            app_session_secret=os.getenv("APP_SESSION_SECRET", "").strip()
            or secrets.token_urlsafe(48),
            cookie_secure=os.getenv("COOKIE_SECURE", "0").strip() == "1",
            price_input_per_1m=number("AI_PRICE_INPUT_PER_1M", 0.28),
            price_output_per_1m=number("AI_PRICE_OUTPUT_PER_1M", 0.42),
            cheap_price_input_per_1m=number("AI_CHEAP_PRICE_INPUT_PER_1M", 0.14),
            cheap_price_output_per_1m=number("AI_CHEAP_PRICE_OUTPUT_PER_1M", 0.21),
            cache_enabled=os.getenv("CACHE_ENABLED", "1").strip() == "1",
            cache_ttl_s=number("CACHE_TTL_S", 7 * 24 * 3600),
            chat_cache_ttl_s=number("CHAT_CACHE_TTL_S", 300),
            user_daily_limit=max(0, int(number("USER_DAILY_LIMIT", 200))),
            daily_budget_usd=number("AI_DAILY_BUDGET_USD", 5.0),
            monitoring_base_url=os.getenv("MONITORING_BASE_URL", "http://127.0.0.1:8031").rstrip("/"),
            monitoring_timeout_s=number("MONITORING_TIMEOUT", 15),
            watcher_enabled=os.getenv("WATCHER_ENABLED", "1").strip() == "1",
            watcher_check_interval_s=number("WATCHER_CHECK_INTERVAL_S", 30),
            watcher_report_interval_s=number("WATCHER_REPORT_INTERVAL_S", 6 * 3600),
            watcher_error_rate_threshold=number("WATCHER_ERROR_RATE_THRESHOLD", 0.2),
            watcher_min_requests=int(number("WATCHER_MIN_REQUESTS", 3)),
            watcher_alert_cooldown_s=number("WATCHER_ALERT_COOLDOWN_S", 900),
            watcher_budget_usd=number("WATCHER_BUDGET_USD", 5.0),
            watcher_webhook_url=os.getenv("WATCHER_WEBHOOK_URL", "").strip(),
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
            "cheap_model": self.ai_cheap_model,
            "mode": self.ai_mode,
            "configured": bool(self.ai_api_key),
            "cache_enabled": self.cache_enabled,
            "max_concurrency": self.ai_max_concurrency,
        }
