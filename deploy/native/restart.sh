#!/usr/bin/env bash
# Нативный запуск AI Inbox на VPS без Docker.
# Один процесс FastAPI отдаёт /api/* и собранный web на порту 8031.
set -euo pipefail

APP_DIR="${AI_INBOX_APP_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
PORT="${AI_INBOX_PORT:-8031}"
cd "$APP_DIR"

if [ ! -f ai-inbox-server ]; then
  echo "ai-inbox-server binary is missing" >&2
  exit 1
fi
chmod +x ai-inbox-server
mkdir -p data logs web

if [ -f run.pid ]; then
  OLD_PID="$(cat run.pid || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    kill "$OLD_PID" 2>/dev/null || true
    sleep 1
  fi
fi

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
export AI_INBOX_PORT="$PORT"
export INBOX_DB_PATH="${INBOX_DB_PATH:-$APP_DIR/data/inbox.db}"
export WEB_DIST_DIR="${WEB_DIST_DIR:-$APP_DIR/web}"

if command -v setsid >/dev/null 2>&1; then
  setsid "$APP_DIR/ai-inbox-server" >> "$APP_DIR/logs/uvicorn.log" 2>&1 < /dev/null &
else
  nohup "$APP_DIR/ai-inbox-server" >> "$APP_DIR/logs/uvicorn.log" 2>&1 < /dev/null &
fi
echo "$!" > "$APP_DIR/run.pid"

# После перезагрузки VPS поднимаем сервис автоматически (cron пользователя).
if [ "${AI_INBOX_SKIP_CRON:-0}" != "1" ] && command -v crontab >/dev/null 2>&1; then
  CRON_LINE="@reboot cd \"$APP_DIR\" && AI_INBOX_APP_DIR=\"$APP_DIR\" bash deploy/native/restart.sh >> logs/restart.log 2>&1"
  if ! crontab -l 2>/dev/null | grep -F "cd \"$APP_DIR\"" >/dev/null; then
    { crontab -l 2>/dev/null || true; echo "$CRON_LINE"; } | crontab -
  fi
fi

for _ in 1 2 3 4 5 6 7 8 9 10; do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    echo "native-deploy-ok"
    exit 0
  fi
  sleep 1
done
echo "health-check-failed" >&2
exit 1
