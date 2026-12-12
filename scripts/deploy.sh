#!/bin/bash
# Push this checkout to a running Pi and restart only what changed. Never deletes files and never touches data/ or logs/.
#   scripts/deploy.sh user@host [--no-restart]
set -euo pipefail
HOST="${1:?usage: deploy.sh user@host [--no-restart]}"; RESTART=1; [ "${2:-}" = "--no-restart" ] && RESTART=0
SRC="$(cd "$(dirname "$0")/.." && pwd)"
CHANGED=$(rsync -ai --checksum \
  --include='/*.py' --include='/index.html' --include='/radio.sh' --include='/ap_names.json' --include='/ap_radios.json' \
  --include='/tools/***' --include='/firmware/***' --exclude='*' \
  "$SRC/" "$HOST:air-scanner/" | awk '$1 ~ /^>f/ {print $2}')
[ -z "$CHANGED" ] && { echo "nothing changed"; exit 0; }
echo "$CHANGED"
[ "$RESTART" = 1 ] || exit 0
svc=""
echo "$CHANGED" | grep -qE '^(web|classify|bands|modem|iqanalyse)\.py$|^index\.html$' && svc="$svc airscan-web"
echo "$CHANGED" | grep -qE '^(scanner|espsdr|bands|modem|iqanalyse|rawiq|phy[a-z0-9]*|burstclass|espflash)\.py$' && svc="$svc airscan-capture5 airscan-capture"
echo "$CHANGED" | grep -qE '^tft\.py$' && svc="$svc airscan-tft"
echo "$CHANGED" | grep -qE '^ble_scan\.py$' && svc="$svc airscan-ble"
[ -n "$svc" ] && ssh "$HOST" "for s in $svc; do systemctl is-active --quiet \$s && sudo systemctl restart \$s && echo restarted \$s; done; true"
