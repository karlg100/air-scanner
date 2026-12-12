#!/bin/bash
# Flash a prebuilt ESP-SDR image with plain esptool, from any machine (macOS, Linux, WSL).
#   scripts/flash-esptool.sh PORT [CHIP]
#     PORT  e.g. /dev/cu.usbmodem1101 (macOS), /dev/ttyACM0 or /dev/ttyUSB0 (Linux)
#     CHIP  esp32 | esp32c3 | esp32c5 | esp32c6 | esp32s3   (detected with esptool if left out)
# Needs esptool 5 (pip install esptool). Uses firmware/<chip>/flash_args, so offsets and flash settings always match the build.
# Native-USB boards (C3/C5/C6/S3) are written without esptool's stub, because a failed stub start can wedge a C5 until it
# is power-cycled, and finish with a watchdog reset. A board that browns out mid-write (weak USB power) is better
# flashed piece by piece: on the Pi use scripts/flash.py, elsewhere use a powered hub.
set -euo pipefail
PORT="${1:?usage: flash-esptool.sh PORT [CHIP]}"; CHIP="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ESPTOOL="${ESPTOOL:-$(command -v esptool || command -v esptool.py || echo "python3 -m esptool")}"

if [ -z "$CHIP" ]; then
  echo "detecting chip on $PORT"
  OUT=$($ESPTOOL --port "$PORT" --before default-reset --after no-reset chip-id 2>&1 || true)
  NAME=$(echo "$OUT" | grep -oE "(Chip type|Chip is|Detecting chip type\.*|Connected to) *ESP32(-[A-Z0-9]+)?" | grep -oE "ESP32(-[A-Z0-9]+)?" | head -1)
  [ -n "$NAME" ] || { echo "$OUT" | tail -5; echo "could not detect the chip (hold BOOT while plugging in, then retry)"; exit 1; }
  case "$NAME" in
    ESP32-C61*) CHIP=esp32c61 ;; ESP32-C5*) CHIP=esp32c5 ;; ESP32-C6*) CHIP=esp32c6 ;; ESP32-C3*) CHIP=esp32c3 ;;
    ESP32-S3*) CHIP=esp32s3 ;; ESP32) CHIP=esp32 ;; *) echo "no prebuilt image for $NAME"; exit 1 ;;
  esac
  echo "found $NAME -> $CHIP"
fi
FW="$ROOT/firmware/$CHIP"
[ -f "$FW/flash_args" ] || { echo "no firmware/$CHIP/flash_args"; exit 1; }
[ -f "$FW/VERSION" ] && echo "image: $(head -1 "$FW/VERSION")"

case "$CHIP" in
  esp32) EXTRA=(--baud 460800); AFTER=hard-reset ;;
  *)     EXTRA=(--no-stub);     AFTER=watchdog-reset ;;
esac
cd "$FW"
# shellcheck disable=SC2086
$ESPTOOL "${EXTRA[@]}" --chip "$CHIP" --port "$PORT" --before default-reset --after "$AFTER" write-flash @flash_args
echo "done. ESP-SDR should answer SYNC/INFO on $PORT (230400 baud on CH340 ESP32 boards, any baud on native USB)."
