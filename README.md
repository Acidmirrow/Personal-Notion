# Personal Notion

**Personal Notion** — AI-инбокс: входящие заметки превращаются в Notion-подобные страницы с заголовком, summary, тегами, задачами и блоками `heading / paragraph / task`. Доступ к интерфейсу закрыт логином и паролем; регистрации нет. Встроенный AI-чат работает только с моделью `deepseek-v4.1-flash`.

Код приложения живёт в этом репозитории отдельно от AI Challenge. В AI Challenge остаются пульт синхронизации и деплоя (31) и описание агента (32).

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
начинают новый опрос через 4 секунды после завершения предыдущего. Сообщения видны
на обоих фронтах. Если предложение сменилось во время просмотра, новое нужно открыть
заново перед подтверждением. Контекст для модели берётся из общей истории.

## Массовое добавление заметок и задач

- В интерфейсе (веб, мобильный фронт и Expo-приложение) несколько заметок можно
  добавить одним действием: разделите их строкой `---`. Каждая заметка разбирается
  AI отдельно, задачи внутри неё задаются строками `Задача: ...`.
- `POST /api/pages/bulk` принимает до 12 заметок за запрос; общий клиентский метод —
  `createPages`.
- В агенте добавлены инструменты `create_pages` (до 12 новых заметок за один
  подтверждаемый черновик) и `add_tasks` (до 20 новых задач в одной заметке).
  Они, как и остальные изменения, требуют подтверждения и не обходят версионирование.

## Агент в чате

В вебе и мобильной эмуляции доступен один помощник. В режиме `live` модель сама выбирает
функции и аргументы, FastAPI проверяет их, выполняет чтение и передаёт результат обратно.
В режиме `AI_MOCK=1` вместо модели работает ограниченный разбор демонстрационных команд.
Хранилище, индекс и подтверждения в обоих режимах одинаковые. Это не проверка живой модели.

- `search_pages`, `filter_pages`, `get_page`, `count_tasks` — поиск, фильтры по тегу,
  дате создания и статусу задач, чтение и точный подсчёт. `previous_results=true`
  считает всю найденную выборку, не только первые 40 записей на экране модели.
- `rag_search` — локальный полнотекстовый поиск SQLite FTS5. В модель поступают до четырёх
  фрагментов по 600 символов, в чате можно развернуть источники. Индекс обновляется в
  транзакции с заметкой. История содержит снимки фрагментов на момент ответа.
- `create_page`, `update_page`, `add_task`, `update_task` — предложение с предварительным
  просмотром. Прочитайте его и нажмите «Подтвердить» или «Отменить». Сервер принимает только
  идентификатор и решение, а не изменённые аргументы. Срок — 10 минут, одно предложение
  на аккаунт. Следующее сообщение заменяет его. Повтор и устаревшая версия дают HTTP 409.
- Удаление недоступно модели. Выберите заметку, затем её саму или вложенную задачу в списке
  и нажмите «Удалить выбранное». «Удалить всё» очищает заметки, задачи, индекс,
  предложения и историю. Оба действия требуют отдельного подтверждения, отменить их после
  записи нельзя. Удаление одной записи не стирает предыдущий диалог.

Первая загрузка привязывает страницы и чат прежней одноаккаунтной базы к настроенному
владельцу. Перед обновлением сделайте резервную копию базы. Нужна SQLite с FTS5.
Ключ модели остаётся на сервере. Локальный поиск не означает локальную генерацию:
в режиме `live` разрешённые результаты инструментов передаются действующему провайдеру.
Не помещайте конфиденциальные данные в заметки и чат.

### Пример локальной проверки

На отдельной базе через «Разобрать в Inbox» создайте заметку из трёх строк:
«Орион», «Релиз в пятницу», «Задача: Смета». В обоих интерфейсах отправьте
«Найди «Орион» и посчитай открытые задачи». Для проверки источников спросите «Когда релиз?».
В вебе отправьте «Добавь задачу «Проверка» в «Орион»», откройте эмуляцию и подтвердите.
Проверьте повторный подсчёт. «Переименуй заметку» требует уточнения.

## Веб-фронт и мобильный фронт

В веб-интерфейсе Personal Notion есть переключатель вкладок:

- **Веб-фронт** — основной интерфейс;
- **Мобильный фронт · эмуляция** — отдельная мобильная сборка внутри телефонной рамки (`/mobile.html`).

Оба фронта используют один backend API (`/api/auth`, `/api/pages`, `/api/chat`) и общий
`@ai-inbox/shared`, поэтому один и тот же запрос (вход, создание заметки, AI-чат)
работает из обоих слоёв. Мобильный фронт — отдельная Vite-страница, собирается вместе с
web (`web/dist/mobile.html`) и доступна в production по `/mobile.html`.

## Мониторинг и агент-наблюдатель (урок 33)

Каждый запрос к модели (разбор заметки, ход агента, follow-up после подтверждения)
оставляет служебную запись в SQLite `ai_events`: модель, вид запроса, токены, расчётная
стоимость, время ответа, вызванные инструменты, тип ошибки и число повторных попыток.
Тексты заметок, сообщений и ключи в метрики не попадают.

- **Prometheus** устанавливается нативный бинарник в `$APP_DIR/monitoring` скриптом
  `deploy/native/start_monitoring.sh` и запускается вместе с сервисом из `restart.sh`
  (включая `@reboot`). Слушает только `127.0.0.1:9090`, scrape-цель — `127.0.0.1:8031/metrics`.
  Конфиг — `deploy/native/monitoring/prometheus.yml.tmpl`; Docker, sudo и pip не нужны.
- **`/metrics`** отдаёт Prometheus-метрики: `personal_notion_ai_requests_total`,
  `personal_notion_ai_tokens_total`, `personal_notion_ai_cost_usd_total`,
  `personal_notion_ai_duration_seconds` (histogram), `personal_notion_ai_tool_calls_total`,
  `personal_notion_ai_errors_total`, `personal_notion_ai_retries_total`.
- **Monitoring API** (требует авторизацию):
  `GET /api/monitoring/summary?period=24h` — сводка: запросы, ошибки, доля ошибок,
  повторы, токены, стоимость, среднее/p95 время, инструменты, топ дорогих и медленных;
  `GET /api/monitoring/requests?period=24h&sort=cost|duration&limit=10`;
  `GET /api/monitoring/errors?period=24h`; `GET /api/monitoring/alerts`,
  `GET /api/monitoring/reports`, `GET /api/monitoring/status`;
  `POST /api/monitoring/report` — сформировать сводку сейчас;
  `POST /api/monitoring/check` — проверить тревоги сейчас.
  Периоды: `15m`, `1h`, `6h`, `24h`, `7d`, `30d`.
- **Watcher** — фоновая asyncio-задача внутри FastAPI. Он сам ходит в monitoring API по
  HTTP и по расписанию (по умолчанию раз в 6 часов, `WATCHER_REPORT_INTERVAL_S`) сохраняет
  сводку и отправляет её в канал. Канал по умолчанию — панель «Мониторинг» в вебе и
  мобильном фронте; если задан `WATCHER_WEBHOOK_URL`, тот же текст отправляется
  POST-запросом `{"text": "..."}` (Slack-совместимый webhook).
- **Тревоги** проверяются каждые 30 секунд (`WATCHER_CHECK_INTERVAL_S`): всплеск ошибок
  (не меньше `WATCHER_MIN_REQUESTS` запросов за 15 минут и доля ошибок не ниже
  `WATCHER_ERROR_RATE_THRESHOLD`, по умолчанию 20%) и превышение бюджета
  (`WATCHER_BUDGET_USD`, по умолчанию $5 за 24 часа). Есть cooldown
  `WATCHER_ALERT_COOLDOWN_S` (900 секунд), чтобы не дублировать тревоги.
- **Агент** получил инструменты `monitoring_summary`, `monitoring_requests`,
  `monitoring_errors`, `monitoring_alerts`; они обращаются к monitoring API, а не к базе
  напрямую. Примеры вопросов: «Что с сервисом?», «Сколько потратили за сутки?»,
  «Какие запросы самые медленные?», «Что сломалось?». Ответ строится по цифрам API.
- **Проверка «сломайте намеренно»**: локально в тестах ошибка провайдера записывается
  как `status=error` с `error_type` и `retries`; watcher формирует тревогу `error_spike`,
  а инструмент `monitoring_errors` возвращает разрез по типам ошибок. В production для
  проверки можно временно ухудшить доступность провайдера или настроить порог, не меняя
  секреты в клиенте.

Переменные окружения мониторинга (значения — только в server-side `.env` на VPS):
`WATCHER_ENABLED`, `MONITORING_BASE_URL`, `WATCHER_CHECK_INTERVAL_S`,
`WATCHER_REPORT_INTERVAL_S`, `WATCHER_ERROR_RATE_THRESHOLD`, `WATCHER_MIN_REQUESTS`,
`WATCHER_ALERT_COOLDOWN_S`, `WATCHER_BUDGET_USD`, `WATCHER_WEBHOOK_URL`,
`AI_PRICE_INPUT_PER_1M`, `AI_PRICE_OUTPUT_PER_1M`.

## Структура

```text
backend/              # FastAPI, SQLite, AI-разбор, pytest
web/                  # Vite + React
mobile/               # Expo + React Native
packages/shared/      # общие TypeScript-типы и createInboxClient
deploy/native/        # restart.sh, start_monitoring.sh и конфиг Prometheus для VPS без Docker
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
| POST | `/api/chat/decision` | подтверждение или отмена предложения (`id`, `approve`) |
| DELETE | `/api/pages/{id}` | удалить выбранную заметку (`confirm: true`, `version` = `updated_at`) |
| DELETE | `/api/pages/{id}/tasks/{task_id}` | удалить задачу из выбранной версии заметки, те же поля |
| DELETE | `/api/workspace` | очистить всё рабочее пространство (`confirm: true`) |
| GET | `/api/chat/history` | общая история чата для web и mobile |
| DELETE | `/api/chat/history` | очистка общей истории чата |
| GET | `/api/pages` | список страниц (нужна авторизация) |
| GET | `/api/pages/{id}` | одна страница с блоками (нужна авторизация) |
| POST | `/api/pages` | AI-разбор текста и создание страницы (нужна авторизация) |
| GET | `/metrics` | Prometheus-метрики сервиса (без пользовательских текстов) |
| GET | `/api/monitoring/summary` | сводка мониторинга за период (нужна авторизация) |
| GET | `/api/monitoring/requests` | запросы к модели, сортировка по цене/времени |
| GET | `/api/monitoring/errors` | ошибки модели по типам и последние ошибки |
| GET | `/api/monitoring/alerts` | тревоги наблюдателя |
| GET | `/api/monitoring/reports` | сводки наблюдателя |
| GET | `/api/monitoring/status` | состояние watcher/Prometheus и последние отчёты |
| POST | `/api/monitoring/report` | сформировать сводку сейчас |
| POST | `/api/monitoring/check` | проверить тревоги сейчас |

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
4. запускает `deploy/native/restart.sh` (порт `8031`, cron `@reboot`) и `start_monitoring.sh` (Prometheus на `127.0.0.1:9090`);
5. проверяет `<INBOX_PUBLIC_URL>/api/health` и готовность Prometheus/`/metrics`.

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

Локальные проверки: тесты backend, проверка типов, сборки web и Expo, Chrome
(веб и `/mobile.html`, в том числе замена предложения и синхронизация на медленной сети).
При выпуске проверяйте работу с реальным провайдером на отдельной базе, а после миграции —
сохранность страниц и истории, доступность обеих страниц и защиту API.

На VPS до добавления агента проверено: `/api/health` отвечает `live`, `/` отдаёт web, `POST /api/pages` создаёт страницу; cron `@reboot` настроен.

## Безопасность

Секреты и ключи не хранятся в репозитории. В `.env.example` только имена переменных. Ключ AI, hash пароля и `APP_SESSION_SECRET` находятся только в `/var/www/ai/data/ai-inbox/.env` на VPS (режим 600). Пароль хранится как PBKDF2-SHA256 hash. Формы регистрации нет; API страниц и AI-чата требуют авторизацию. UI, статусы и логи не выводят пароли, логины, токены и персональные данные.

## Статус мониторинга (урок 33)

**Статус:** урок окончен (2026-12-16).

- Live VPS: workflow деплоя успешен; Prometheus Ready, target `personal-notion` — `up`;
  `/metrics` отдаёт `personal_notion_up 1`; панель «Мониторинг» доступна в вебе и
  `/mobile.html`; watcher активен и сформировал стартовую сводку.
- Живой агент по вопросу «Что с сервисом?» вызвал `monitoring_summary`,
  `monitoring_requests`, `monitoring_errors`, `monitoring_alerts` и ответил цифрами из API.
- Намеренная проверка: 4 тестовые ошибки `InjectedFault` → тревога `error_spike`
  («4 из 9 запросов, 44% за 15 мин») → агент нашёл ошибки и тревогу по метрикам;
  тестовые события и тревога удалены.
- Ограничения: `WATCHER_WEBHOOK_URL` не задан (доставка во встроенную панель);
  реальный ребут VPS и шестичасовой плановый отчёт вживую не проверялись; бюджетная
  тревога проверена тестами; стоимость — расчётная по настроенному тарифу.
