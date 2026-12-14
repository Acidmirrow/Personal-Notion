# Personal Notion

**Personal Notion** — AI-инбокс: входящие заметки превращаются в Notion-подобные страницы с заголовком, summary, тегами, задачами и блоками `heading / paragraph / task`. Доступ к интерфейсу закрыт логином и паролем; регистрации нет. Встроенный AI-чат работает только с моделью `deepseek-v4.1-flash`.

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

## История AI-чата

История AI-чата хранится в SQLite на backend (`chat_messages`) и общая для веб- и
мобильного фронтов. Оба клиента загружают `/api/chat/history` после входа и
синхронизируют её каждые 4 секунды; сообщение, отправленное из мобильного фронта,
появляется в веб-фронте, и наоборот. Контекст для модели тоже берётся из общей истории.

## Веб-фронт и мобильный фронт

В веб-интерфейсе Personal Notion есть переключатель вкладок:

- **Веб-фронт** — основной интерфейс;
- **Мобильный фронт · эмуляция** — отдельная мобильная сборка внутри телефонной рамки (`/mobile.html`).

Оба фронта используют один backend API (`/api/auth`, `/api/pages`, `/api/chat`) и общий
`@ai-inbox/shared`, поэтому один и тот же запрос (вход, создание заметки, AI-чат)
работает из обоих слоёв. Мобильный фронт — отдельная Vite-страница, собирается вместе с
web (`web/dist/mobile.html`) и доступна в production по `/mobile.html`.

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
| GET | `/api/health` | публичный статус сервиса и AI-режима |
| POST | `/api/auth/login` | вход по логину и паролю; регистрации нет |
| GET | `/api/auth/me` | проверка текущей сессии |
| POST | `/api/auth/logout` | выход |
| POST | `/api/chat` | AI-чат, только `deepseek-v4.1-flash`; сообщения сохраняются в SQLite |
| GET | `/api/chat/history` | общая история чата для web и mobile |
| DELETE | `/api/chat/history` | очистка общей истории чата |
| GET | `/api/pages` | список страниц (нужна авторизация) |
| GET | `/api/pages/{id}` | одна страница с блоками (нужна авторизация) |
| POST | `/api/pages` | AI-разбор текста и создание страницы (нужна авторизация) |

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
# Для локального входа задайте серверные APP_USERNAME/APP_PASSWORD_HASH/APP_SESSION_SECRET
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
3. проверяет наличие server-side `.env` (не перезаписывает ключ и пароль);
4. запускает `deploy/native/restart.sh` (порт `8031`, cron `@reboot`);
5. проверяет `<INBOX_PUBLIC_URL>/api/health`.

Secrets репозитория (только доступ к VPS и публичный URL):

| Secret | Назначение |
|---|---|
| `VPS_HOST` | IP/hostname VPS |
| `VPS_USER` | SSH-пользователь |
| `VPS_SSH_KEY` | приватный SSH-ключ деплоя |
| `VPS_PATH` | каталог приложения на сервере |
| `INBOX_PUBLIC_URL` | публичный URL приложения |

Ключ AI-провайдера, пароль и сессионный секрет **не хранятся в GitHub Secrets и
не попадают в репозиторий**: они лежат только в server-side `.env` на VPS с
правами `600`. Workflow проверяет наличие `.env` и не перезаписывает его.

Ручной перезапуск на VPS:

```bash
cd "$VPS_PATH"
bash deploy/native/restart.sh
```

### Bootstrap с нуля одной командой

Workflow публикует latest release с `ai-inbox-server`, `web.tar.gz` и
`native.tar.gz`. На чистом Linux VPS достаточно одной команды (нужны `curl` и
`tar`; Docker, Node и pip не требуются):

```bash
curl -fsSL https://raw.githubusercontent.com/Acidmirrow/Personal-Notion/main/deploy/native/bootstrap.sh \
  | bash -s -- /path/to/server.env
```

`server.env` — это server-side файл с секретами (`AI_API_KEY`,
`APP_USERNAME`, `APP_PASSWORD_HASH`, `APP_SESSION_SECRET`), который не хранится
в репозитории. Скрипт скачивает release, раскладывает файлы в `~/ai-inbox`,
подставляет правильные пути, запускает сервис на `8031` и добавляет `@reboot`
в crontab. Порт можно изменить: `AI_INBOX_PORT=8032`. Повторный запуск сохраняет
существующий `.env` и обновляет только код и пути.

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

Секреты и ключи не хранятся в репозитории. В `.env.example` только имена переменных. Ключ AI, hash пароля и `APP_SESSION_SECRET` находятся только в `/var/www/ai/data/ai-inbox/.env` на VPS (режим 600). Пароль хранится как PBKDF2-SHA256 hash. Формы регистрации нет; API страниц и AI-чата требуют авторизацию. UI, статусы и логи не выводят пароли, логины, токены и персональные данные.
