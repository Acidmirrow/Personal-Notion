"""Маскирование явных реквизитов на границе между заметками, чатом и моделью."""
import re


_PRIVATE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[\w-]+|\b(?:bearer\s+|(?:пароль|логин|токен|password|login|token|api[_ -]?key)\s*[:=]\s*)\S+"
    r"|\b(?:sk-|oc_sk_)[A-Za-z0-9_-]{10,}|(?<!\w)\+\d[\d ()-]{8,}\d(?!\w)", re.I,
)


def redact(text: str) -> str:
    return _PRIVATE.sub("[скрыто]", text)


def safe_fields(value):
    if isinstance(value, dict):
        return {key: safe_fields(v) for key, v in value.items()}
    if isinstance(value, list):
        return [safe_fields(v) for v in value]
    return redact(value) if isinstance(value, str) else value
