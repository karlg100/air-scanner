#!/bin/bash
# Build ESP-SDR images for the air scanner from the fork, and copy them into firmware/<chip>/.
#   scripts/build-firmware.sh [chip ...]          default: esp32c5
#
#   esp32c5                    branch air-scanner-modem  (SDR + modem layer: SNIFF, CAPSNIFF, SURVEY, ZSURVEY)
#   esp32 esp32c3 esp32c6 esp32s3  branch air-scanner-230k  (UART 230400 for CH340 boards on a Pi 3)
#
# Environment:
#   ESPSDR_DIR    checkout of github.com/karlg100/esp-sdr (cloned to ../esp-sdr if missing)
#   ESPSDR_BRANCH override the branch for every chip
#   IDF_PATH      an ESP-IDF checkout. If unset, ESP-IDF is cloned to ~/esp/esp-idf at the commit the fork pins in
#                 firmware-targets.json, and its tools are installed for the chips being built (first run takes a while).
#   JOBS          parallel compile jobs (default: number of CPUs)
# Needs: git, python3, cmake/ninja come with ESP-IDF's install.sh. Works on Linux and macOS.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHIPS=("$@"); [ ${#CHIPS[@]} -eq 0 ] && CHIPS=(esp32c5)
ESPSDR_DIR="${ESPSDR_DIR:-$(dirname "$ROOT")/esp-sdr}"
JOBS="${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)}"

branch_for() { [ -n "${ESPSDR_BRANCH:-}" ] && { echo "$ESPSDR_BRANCH"; return; }
               case "$1" in esp32c5) echo air-scanner-modem ;; *) echo air-scanner-230k ;; esac; }

[ -d "$ESPSDR_DIR/.git" ] || git clone https://github.com/karlg100/esp-sdr.git "$ESPSDR_DIR"
git -C "$ESPSDR_DIR" fetch -q origin

for CHIP in "${CHIPS[@]}"; do
  BR=$(branch_for "$CHIP")
  echo "=== $CHIP from $BR"
  git -C "$ESPSDR_DIR" checkout -q "$BR" && git -C "$ESPSDR_DIR" merge -q --ff-only "origin/$BR"
  REF=$(python3 -c "import json,sys; p={x['target']:x for x in json.load(open('$ESPSDR_DIR/firmware-targets.json'))['profiles']}; print(p['$CHIP']['idf_ref'])")

  if [ -z "${IDF_PATH:-}" ]; then
    IDF_PATH="$HOME/esp/esp-idf"
    if [ ! -d "$IDF_PATH/.git" ]; then
      git clone --recursive https://github.com/espressif/esp-idf.git "$IDF_PATH"
    fi
  fi
  if [ "$(git -C "$IDF_PATH" rev-parse HEAD)" != "$REF" ]; then
    echo "ESP-IDF -> $REF"
    git -C "$IDF_PATH" fetch -q origin "$REF" 2>/dev/null || git -C "$IDF_PATH" fetch -q origin
    git -C "$IDF_PATH" checkout -q "$REF" && git -C "$IDF_PATH" submodule update -q --init --recursive
  fi
  "$IDF_PATH/install.sh" "$CHIP" >/dev/null
  # shellcheck disable=SC1091
  . "$IDF_PATH/export.sh" >/dev/null

  B="$ESPSDR_DIR/build-$CHIP"
  ( cd "$ESPSDR_DIR" && idf.py -B "$B" -DIDF_TARGET="$CHIP" build -- -j"$JOBS" >/tmp/build-firmware-$CHIP.log 2>&1 ) \
    || { tail -30 "/tmp/build-firmware-$CHIP.log"; echo "build failed (full log: /tmp/build-firmware-$CHIP.log)"; exit 1; }

  OUT="$ROOT/firmware/$CHIP"; mkdir -p "$OUT/bootloader" "$OUT/partition_table"
  cp "$B/esp_sdr.bin" "$OUT/"; cp "$B/bootloader/bootloader.bin" "$OUT/bootloader/"
  cp "$B/partition_table/partition-table.bin" "$OUT/partition_table/"; cp "$B/flash_args" "$OUT/"
  printf "%s %s %s built %s\nsource: github.com/karlg100/esp-sdr branch %s, ESP-IDF %s\n" \
    "$BR" "$(git -C "$ESPSDR_DIR" rev-parse --short HEAD)" "$CHIP" "$(date +%F)" "$BR" "${REF:0:7}" > "$OUT/VERSION"
  echo "-> firmware/$CHIP ($(wc -c < "$OUT/esp_sdr.bin") bytes)"
done
echo "Deploy with scripts/deploy.sh user@host, then flash from the web page or scripts/flash.py."
