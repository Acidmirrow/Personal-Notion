# Personal Notion

**Personal Notion** — AI-инбокс: входящие заметки превращаются в Notion-подобные страницы с заголовком, summary, тегами, задачами и блоками `heading / paragraph / task`.

Код приложения живёт в этом репозитории отдельно от AI Challenge. В AI Challenge остаётся только вкладка урока 31, которая синхронизирует и деплоит этот репозиторий.

## Архитектура

```text
web (Vite/React) ─┐                  ┌─ backend FastAPI :8031
                  ├─ @ai-inbox/shared┤   ├─ AI proxy (ключ только здесь)
mobile (Expo) ────┘   types + client │   ├─ SQLite (/data/inbox.db)
                                     │   └─ StaticFiles(web/dist)
                                     └─ AI-провайдер
```

Один процесс FastAPI отдаёт и `/api/*`, и собранный frontend на порту `8031`.

## Структура

```text
backend/              # FastAPI, SQLite, AI-разбор, pytest
web/                  # Vite + React
mobile/               # Expo + React Native
packages/shared/      # общие TypeScript-типы и createInboxClient
deploy/native/        # restart.sh для VPS без Docker
.github/workflows/    # deploy.yml: build + SSH → VPS
```

## API

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/health` | статус сервиса и AI-режима |
| GET | `/api/pages` | список страниц |
| GET | `/api/pages/{id}` | одна страница с блоками |
| POST | `/api/pages` | AI-разбор текста и создание страницы |

`POST /api/pages`:

```json
{"text": "Встреча с клиентом завтра. Задача: отправить смету до пятницы."}
```

Ответ содержит `page` с `title`, `summary`, `tags`, `blocks`, `created_at`. Ключ AI-провайдера остаётся только на сервере.

## Локальный запуск

```bash
npm install
npm --workspace web run dev
# http://localhost:8531

cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
AI_MOCK=1 INBOX_DB_PATH=/tmp/inbox.db .venv/bin/uvicorn app.main:app --port 8031
```

Production-сборка frontend:

```bash
npm run typecheck
npm run build:web
```

## Деплой на VPS без Docker

GitHub Actions workflow `.github/workflows/deploy.yml` запускается на push в `main` и по `workflow_dispatch`:

1. собирает web, mobile bundle и автономный Linux-бинарник backend (PyInstaller);
2. копирует бинарник, `web/dist` и `deploy/native/` по SSH;
3. пишет `.env` на сервере с правами `600`;
4. запускает `deploy/native/restart.sh` (порт `8031`, cron `@reboot`);
5. проверяет `<INBOX_PUBLIC_URL>/api/health`.

Secrets репозитория:

| Secret | Назначение |
|---|---|
| `VPS_HOST` | IP/hostname VPS |
| `VPS_USER` | SSH-пользователь |
| `VPS_SSH_KEY` | приватный SSH-ключ деплоя |
| `VPS_PATH` | каталог приложения на сервере |
| `INBOX_PUBLIC_URL` | публичный URL приложения |
| `INBOX_AI_BASE_URL` | OpenAI-совместимый endpoint |
| `INBOX_AI_API_KEY` | ключ AI-провайдера |
| `INBOX_AI_MODEL` | модель |

Ручной перезапуск на VPS:

```bash
cd "$VPS_PATH"
bash deploy/native/restart.sh
```

## Мобильное приложение

```bash
EXPO_PUBLIC_API_BASE_URL=http://<VPS>:8031 npm --workspace mobile run export
# артефакт: mobile/dist
```

## Проверка

```bash
npm run typecheck
npm run build:web
cd backend && python3 -m pytest -q
```

На VPS проверено: `/api/health` отвечает `live`, `/` отдаёт web, `POST /api/pages` создаёт страницу; cron `@reboot` настроен.

## Безопасность

Секреты и ключи не хранятся в репозитории. В `.env.example` только имена переменных. UI, статусы и логи не выводят пароли, логины, токены и персональные данные.
