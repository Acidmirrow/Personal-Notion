#!/usr/bin/env python3
"""Нагрузочный прогон Personal Notion.

Запускает серию параллельных запросов и печатает JSON-сводку по статусам,
задержкам и ошибкам. Пароль/токен не выводятся; можно передать готовый токен
через LOAD_TOKEN или логин/пароль через LOAD_USERNAME/LOAD_PASSWORD.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
from typing import Any

import httpx


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return round(ordered[index], 1)


async def main() -> int:
    parser = argparse.ArgumentParser(description="Параллельный нагрузочный прогон Personal Notion")
    parser.add_argument("--base-url", default=os.getenv("PN_BASE_URL", "http://127.0.0.1:8031"))
    parser.add_argument("--mode", choices=["pages", "chat", "chat-same"], default="pages")
    parser.add_argument("--requests", type=int, default=10)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--text", default="")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    token = os.getenv("LOAD_TOKEN", "").strip()
    async with httpx.AsyncClient(timeout=args.timeout) as client:
        if not token:
            username = os.getenv("LOAD_USERNAME", "").strip()
            password = os.getenv("LOAD_PASSWORD", "")
            if not username or not password:
                print(json.dumps({"error": "нужен LOAD_TOKEN или LOAD_USERNAME/LOAD_PASSWORD"}, ensure_ascii=False))
                return 2
            login = await client.post(
                f"{base}/api/auth/login", json={"username": username, "password": password}
            )
            if login.status_code != 200:
                print(json.dumps({"error": "login_failed", "status": login.status_code}))
                return 1
            token = str(login.json().get("access_token") or "")
        headers = {"Authorization": f"Bearer {token}"}
        semaphore = asyncio.Semaphore(max(1, args.concurrency))
        started = time.perf_counter()

        async def one(index: int) -> dict[str, Any]:
            async with semaphore:
                began = time.perf_counter()
                try:
                    if args.mode == "pages":
                        text = args.text or "Нагрузочный тест\nЗадача: Проверить очередь и кэш"
                        response = await client.post(
                            f"{base}/api/pages", headers=headers, json={"text": text}
                        )
                    else:
                        text = args.text or "Что с сервисом?"
                        if args.mode == "chat-same":
                            text = args.text or "Привет"
                        response = await client.post(
                            f"{base}/api/chat", headers=headers, json={"message": text}
                        )
                    elapsed_ms = round((time.perf_counter() - began) * 1000, 1)
                    detail = ""
                    if response.status_code >= 400:
                        try:
                            detail = str(response.json().get("detail") or "")[:160]
                        except ValueError:
                            detail = ""
                    return {
                        "index": index,
                        "status": response.status_code,
                        "elapsed_ms": elapsed_ms,
                        "detail": detail,
                    }
                except httpx.HTTPError as exc:
                    return {
                        "index": index,
                        "status": 0,
                        "elapsed_ms": round((time.perf_counter() - began) * 1000, 1),
                        "detail": type(exc).__name__,
                    }

        results = await asyncio.gather(*(one(i) for i in range(args.requests)))

    latencies = [item["elapsed_ms"] for item in results]
    statuses: dict[str, int] = {}
    for item in results:
        statuses[str(item["status"])] = statuses.get(str(item["status"]), 0) + 1
    summary = {
        "base_url": base,
        "mode": args.mode,
        "requests": len(results),
        "concurrency": args.concurrency,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "statuses": statuses,
        "ok": sum(1 for item in results if item["status"] == 200),
        "errors": sum(1 for item in results if item["status"] != 200),
        "avg_ms": round(statistics.mean(latencies), 1) if latencies else 0.0,
        "p95_ms": _percentile(latencies, 0.95),
        "max_ms": round(max(latencies), 1) if latencies else 0.0,
        "error_details": sorted({item["detail"] for item in results if item["detail"]})[:10],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
