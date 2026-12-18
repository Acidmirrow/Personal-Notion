"""Маскирование явных реквизитов на границе между заметками, чатом и моделью."""
import re


_FIELD = r"(?:пароль|логин|токен|password|login|token|api[_ -]?key)"
# В свободном тексте JSON может быть вложен в другую строку: тогда и кавычки,
# и обратные слеши внутри значения экранированы ещё раз.
# При обрезке события вместо закрывающей кавычки возможен конец ввода
# с незаконченной escape-последовательностью (до трёх слешей во вложенном JSON).
_JSON_PRIVATE = re.compile(
    rf'\\?"{_FIELD}\\?"\s*:\s*'
    r'(?:"(?:[^"\\]|\\.)*(?:"|\\?\Z)'
    r'|\\"(?:[^\\]|\\\\(?:\\.|[^\\]))*(?:\\"|\\{0,3}\Z)'
    r'|[^\s,}\]"\\]+)', re.I,
)
_PRIVATE = re.compile(
    rf"[\w.+-]+@[\w.-]+\.[\w-]+|\b(?:bearer\s+|{_FIELD}\s*[:=]\s*)\S+"
    r"|\b(?:sk-|oc_sk_)[A-Za-z0-9_-]{10,}|(?<!\w)\+\d[\d ()-]{8,}\d(?!\w)", re.I,
)


def redact(text: str) -> str:
    text = _JSON_PRIVATE.sub("[скрыто]", text)
    return _PRIVATE.sub("[скрыто]", text)


def safe_fields(value):
    if isinstance(value, dict):
        return {key: safe_fields(v) for key, v in value.items()}
    if isinstance(value, list):
        return [safe_fields(v) for v in value]
    return redact(value) if isinstance(value, str) else value
