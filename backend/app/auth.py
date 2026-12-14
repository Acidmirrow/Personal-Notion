"""Серверная авторизация Personal Notion: пароль хранится только как hash."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request

from .settings import Settings

COOKIE_NAME = "pn_session"
SESSION_TTL_S = 7 * 24 * 3600
PBKDF2_ITERATIONS = 200_000


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256:{iterations}:{_b64(salt)}:{_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_b64, digest_b64 = encoded.split(":", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        expected = _unb64(digest_b64)
        salt = _unb64(salt_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(iterations)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def authenticate(username: str, password: str, settings: Settings) -> bool:
    if not settings.auth_configured:
        return False
    user_ok = hmac.compare_digest(username, settings.app_username)
    password_ok = verify_password(password, settings.app_password_hash)
    return user_ok and password_ok


def create_token(username: str, settings: Settings) -> str:
    payload = {"sub": username, "exp": int(time.time()) + SESSION_TTL_S}
    encoded = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(
        settings.app_session_secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    return f"{encoded}.{_b64(signature)}"


def verify_token(token: str, settings: Settings) -> str | None:
    try:
        encoded, signature_b64 = token.split(".", 1)
        expected = hmac.new(
            settings.app_session_secret.encode("utf-8"),
            encoded.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(expected, _unb64(signature_b64)):
            return None
        payload: Any = json.loads(_unb64(encoded))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        username = str(payload.get("sub") or "")
        if not username or not hmac.compare_digest(username, settings.app_username):
            return None
        return username
    except (ValueError, KeyError, TypeError):
        return None


def _token_from_request(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE_NAME, "")


def current_user(request: Request, settings: Settings) -> str | None:
    token = _token_from_request(request)
    if not token:
        return None
    return verify_token(token, settings)


def require_user(request: Request, settings: Settings) -> str:
    user = current_user(request, settings)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Требуется авторизация",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
