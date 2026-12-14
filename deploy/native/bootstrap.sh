#!/usr/bin/env bash
# One-command bootstrap Personal Notion на чистом Linux VPS без Docker.
# Скачивает latest release (бинарник, web, deploy/native) и запускает сервис.
# Секреты берутся из server-side env-файла или переменных окружения.
set -euo pipefail

APP_DIR="${AI_INBOX_APP_DIR:-$HOME/ai-inbox}"
PORT="${AI_INBOX_PORT:-8031}"
REPO="${PERSONAL_NOTION_REPO:-Acidmirrow/Personal-Notion}"
BASE_URL="${BOOTSTRAP_BASE_URL:-https://github.com/${REPO}/releases/latest/download}"
ENV_SOURCE="${1:-${AI_INBOX_ENV_FILE:-}}"

mkdir -p "$APP_DIR"
APP_DIR="$(cd "$APP_DIR" && pwd)"
mkdir -p "$APP_DIR/web" "$APP_DIR/data" "$APP_DIR/logs" "$APP_DIR/deploy/native"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

for cmd in curl tar; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "bootstrap: требуется команда $cmd" >&2
    exit 1
  fi
done

echo "bootstrap: downloading release..."
curl -fsSL "$BASE_URL/ai-inbox-server" -o "$APP_DIR/ai-inbox-server"
curl -fsSL "$BASE_URL/web.tar.gz" -o "$TMP_DIR/web.tar.gz"
curl -fsSL "$BASE_URL/native.tar.gz" -o "$TMP_DIR/native.tar.gz"
chmod +x "$APP_DIR/ai-inbox-server"
tar -xzf "$TMP_DIR/web.tar.gz" -C "$APP_DIR/web"
tar -xzf "$TMP_DIR/native.tar.gz" -C "$APP_DIR/deploy/native"
chmod +x "$APP_DIR/deploy/native/restart.sh"

ENV_DEST="$APP_DIR/.env"
if [ ! -f "$ENV_DEST" ]; then
  if [ -n "$ENV_SOURCE" ] && [ -f "$ENV_SOURCE" ]; then
    umask 077
    grep -v -E '^(INBOX_DB_PATH|WEB_DIST_DIR)=' "$ENV_SOURCE" > "$ENV_DEST" || true
  elif [ -n "${AI_API_KEY:-}" ] && [ -n "${APP_USERNAME:-}" ] && [ -n "${APP_PASSWORD_HASH:-}" ]; then
    umask 077
    cat > "$ENV_DEST" <<EOF
AI_BASE_URL=${AI_BASE_URL:-https://opencode.ai/zen/go/v1}
AI_MODEL=deepseek-v4.1-flash
AI_API_KEY=${AI_API_KEY}
APP_USERNAME=${APP_USERNAME}
APP_PASSWORD_HASH=${APP_PASSWORD_HASH}
APP_SESSION_SECRET=${APP_SESSION_SECRET:-$(head -c 48 /dev/urandom | base64 | tr -d '\n')}
COOKIE_SECURE=${COOKIE_SECURE:-0}
EOF
  else
    echo "bootstrap: нужен server-side .env: передайте путь аргументом или задайте AI_API_KEY, APP_USERNAME, APP_PASSWORD_HASH." >&2
    exit 1
  fi
fi

# Всегда привязываем пути к выбранному APP_DIR, не меняя секреты.
TMP_ENV="$TMP_DIR/runtime.env"
grep -v -E '^(INBOX_DB_PATH|WEB_DIST_DIR|AI_MODEL|AI_BASE_URL)=' "$ENV_DEST" > "$TMP_ENV" || true
cat >> "$TMP_ENV" <<EOF
AI_BASE_URL=${AI_BASE_URL:-https://opencode.ai/zen/go/v1}
AI_MODEL=deepseek-v4.1-flash
INBOX_DB_PATH=$APP_DIR/data/inbox.db
WEB_DIST_DIR=$APP_DIR/web
EOF
if ! grep -q '^AI_API_KEY=.' "$TMP_ENV"; then
  echo "bootstrap: в env нет AI_API_KEY" >&2
  exit 1
fi
if ! grep -q '^APP_PASSWORD_HASH=.' "$TMP_ENV"; then
  echo "bootstrap: в env нет APP_PASSWORD_HASH" >&2
  exit 1
fi
chmod 600 "$TMP_ENV"
mv "$TMP_ENV" "$ENV_DEST"

echo "bootstrap: starting service on port $PORT..."
AI_INBOX_APP_DIR="$APP_DIR" AI_INBOX_PORT="$PORT" bash "$APP_DIR/deploy/native/restart.sh"
echo "bootstrap: Personal Notion ready in $APP_DIR"
