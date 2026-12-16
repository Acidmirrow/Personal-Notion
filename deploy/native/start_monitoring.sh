#!/usr/bin/env bash
# Нативный Prometheus рядом с Personal Notion. Без Docker, sudo и pip.
# Скачивает официальный бинарник в каталог приложения и слушает только localhost.
set -euo pipefail

APP_DIR="${AI_INBOX_APP_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
INBOX_PORT="${AI_INBOX_PORT:-8031}"
PROM_PORT="${PROMETHEUS_PORT:-9090}"
PROM_VERSION="${PROMETHEUS_VERSION:-2.55.1}"
PROM_DIR="$APP_DIR/monitoring"
PROM_BIN="$PROM_DIR/prometheus"
PROM_DATA="$APP_DIR/data/prometheus"
TEMPLATE="$APP_DIR/deploy/native/monitoring/prometheus.yml.tmpl"

mkdir -p "$PROM_DIR" "$PROM_DATA" "$APP_DIR/logs"
cd "$APP_DIR"

if [ ! -f "$TEMPLATE" ]; then
  echo "prometheus template is missing" >&2
  exit 1
fi

if [ ! -x "$PROM_BIN" ]; then
  if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then
    echo "prometheus install requires curl and tar" >&2
    exit 1
  fi
  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64) GOARCH="amd64" ;;
    aarch64|arm64) GOARCH="arm64" ;;
    *) echo "unsupported architecture for prometheus" >&2; exit 1 ;;
  esac
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  URL="https://github.com/prometheus/prometheus/releases/download/v${PROM_VERSION}/prometheus-${PROM_VERSION}.linux-${GOARCH}.tar.gz"
  curl -fsSL --retry 3 --retry-delay 2 "$URL" -o "$TMP_DIR/prometheus.tar.gz"
  tar -xzf "$TMP_DIR/prometheus.tar.gz" -C "$TMP_DIR"
  cp "$TMP_DIR/prometheus-${PROM_VERSION}.linux-${GOARCH}/prometheus" "$PROM_BIN"
  chmod +x "$PROM_BIN"
  rm -rf "$TMP_DIR"
  trap - EXIT
fi

sed "s/__PORT__/${INBOX_PORT}/g" "$TEMPLATE" > "$PROM_DIR/prometheus.yml"

if [ -f "$PROM_DIR/prometheus.pid" ]; then
  OLD_PID="$(cat "$PROM_DIR/prometheus.pid" || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    kill "$OLD_PID" 2>/dev/null || true
    sleep 1
  fi
fi

if command -v setsid >/dev/null 2>&1; then
  setsid "$PROM_BIN" \
    --config.file="$PROM_DIR/prometheus.yml" \
    --storage.tsdb.path="$PROM_DATA" \
    --web.listen-address="127.0.0.1:${PROM_PORT}" \
    >> "$APP_DIR/logs/prometheus.log" 2>&1 < /dev/null &
else
  nohup "$PROM_BIN" \
    --config.file="$PROM_DIR/prometheus.yml" \
    --storage.tsdb.path="$PROM_DATA" \
    --web.listen-address="127.0.0.1:${PROM_PORT}" \
    >> "$APP_DIR/logs/prometheus.log" 2>&1 < /dev/null &
fi
echo "$!" > "$PROM_DIR/prometheus.pid"

for _ in 1 2 3 4 5 6 7 8 9 10; do
  if curl -fsS --max-time 3 "http://127.0.0.1:${PROM_PORT}/-/ready" >/dev/null 2>&1; then
    echo "prometheus-ready"
    exit 0
  fi
  sleep 1
done
echo "prometheus-health-failed" >&2
exit 1
