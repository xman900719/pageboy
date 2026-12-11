#!/usr/bin/env bash






set -uo pipefail

INFRA="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="${ENV_FILE:-.env}"
compose() { ( cd "$INFRA" && docker compose --env-file "$ENV_FILE" -f compose.yaml -f compose.local.yaml "$@" ); }
LOG_DIR="$INFRA/.local/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/shutong-tunnel-watchdog.log"
STATE="$LOG_DIR/shutong-tunnel-watchdog.state"

stamp() { date -u +%FT%TZ; }


if [[ -f "$STATE" ]]; then
  last=$(stat -c %Y "$STATE" 2>/dev/null || echo 0)
  now=$(date +%s)
  (( now - last < 900 )) && exit 0
fi

cid=$(compose ps -q cloudflared 2>/dev/null)
window=$([[ -n "$cid" ]] && docker logs --since 15m "$cid" 2>&1 | tail -200)
if grep -q "Registered tunnel connection" <<<"$window"; then
  exit 0
fi
if ! grep -qE "Unable to establish connection with Cloudflare edge|Serve tunnel error|no free edge addresses left" <<<"$window"; then
  exit 0
fi

echo "$(stamp) tunnel unhealthy (edge errors, no registration in 15m) -> recreate" >> "$LOG"
compose up -d --no-deps --force-recreate cloudflared >> "$LOG" 2>&1
touch "$STATE"
echo "$(stamp) recreated cloudflared" >> "$LOG"
