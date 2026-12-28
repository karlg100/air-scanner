#!/bin/bash
# Push this checkout to a running Pi and restart only what changed. Never deletes files and never touches data/ or logs/.
#   scripts/deploy.sh user@host [--no-restart]
set -euo pipefail
HOST="${1:?usage: deploy.sh user@host [--no-restart]}"; RESTART=1; [ "${2:-}" = "--no-restart" ] && RESTART=0
SRC="$(cd "$(dirname "$0")/.." && pwd)"
CHANGED=$(rsync -ai --checksum \
  --include='/*.py' --include='/index.html' --include='/install.sh' --include='/radio.sh' --include='/ap_*.example.json' \
  --include='/tools/***' --include='/firmware/***' --include='/ui/***' --include='/receivers/***' --include='/plugins/***' --include='/classifiers/***' --include='/datamodes/***' --include='/digital/***' --exclude='*' \
  "$SRC/" "$HOST:air-scanner/" | awk '$1 ~ /^[<>]f/ {print $2}')     # a push lists sent files as <f
[ -z "$CHANGED" ] && { echo "nothing changed"; exit 0; }
echo "$CHANGED"
# what install.sh --status shows, and what its update compares with the latest release
V="$(git -C "$SRC" describe --tags --always --dirty 2>/dev/null || echo "unknown version")"
ssh "$HOST" "echo '$V (deployed)' > air-scanner/VERSION"
if grep -qx 'radio.sh' <<<"$CHANGED"; then ssh "$HOST" "sudo install -D -m 755 air-scanner/radio.sh /usr/local/lib/air-scanner/radio.sh"; fi
[ "$RESTART" = 1 ] || exit 0
svc=""
echo "$CHANGED" | grep -qE '^(web|air24|aircraft|antennas|apitokens|audio|bands|ble_scan|burstclass|cars|channels|classify|decoded|espflash|espsdr|follow|imaging|iqanalyse|iqdemod|iqrec|mcp_server|media|modem|modes|nearby|netlabels|phy[a-z0-9]*|pictures|pskdemod|rawiq|rawjobs|rds|recorder|satpass|scanner|screenctl|soundlink|spilink|timeshare|uat|unknowns|videostill|walkies)\.py$|^index\.html$|^(receivers|plugins|classifiers|datamodes|digital|ui)/' && svc="$svc airscan-web"
echo "$CHANGED" | grep -qE '^(air24|aircraft|antennas|ble_scan|nearby|scanner|screenctl|rxd|rawjobs|espsdr|bands|modem|modes|iqanalyse|rawiq|phy[a-z0-9]*|burstclass|cars|channels|decoded|espflash|classify|audio|follow|imaging|iqdemod|iqrec|pictures|pskdemod|rds|recorder|satpass|soundlink|spilink|timeshare|uat|unknowns|videostill|walkies)\.py$|^(receivers|plugins|datamodes|digital)/' && svc="$svc airscan-rx"
echo "$CHANGED" | grep -qE '^(tft|screenctl)\.py$' && svc="$svc airscan-tft"
echo "$CHANGED" | grep -qE '^ble_scan\.py$' && svc="$svc airscan-ble"
[ -n "$svc" ] && ssh "$HOST" "for s in $svc; do systemctl is-active --quiet \$s && sudo systemctl restart \$s && echo restarted \$s; done; true"
