#!/bin/bash
# Flash ESP-SDR onto an ESP32-C5 in 64 KB pieces, retrying each, for when the board browns out mid-write.
P=${AIRSCAN_PY:-$HOME/venv/bin/python}; FW=$(cd "$(dirname "$0")/.." && pwd)/firmware/esp32c5; APP=${1:-$FW/esp_sdr.bin}; W=/tmp/c5chunks; rm -rf $W; mkdir -p $W
split -b 65536 -d -a 2 $APP $W/app.
port() { ls /dev/ttyACM* 2>/dev/null | tail -1; }
wr() {  # offset file
  for try in 1 2 3 4 5; do
    D=$(port); [ -z "$D" ] && { sleep 2; continue; }
    if timeout 60 $P -m esptool --no-stub --chip esp32c5 --port $D --before default-reset --after no-reset write-flash \
         --flash-mode dio --flash-freq 80m --flash-size 2MB $1 $2 > $W/last.log 2>&1 && grep -q "Hash of data verified" $W/last.log; then
      echo "ok $1 $(basename $2) (try $try)"; return 0; fi
    echo "retry $1 (try $try): $(grep -E "ERROR|Lost" $W/last.log | tail -1)"; sleep 3
  done; return 1
}
wr 0x2000 $FW/bootloader/bootloader.bin || exit 1
wr 0x8000 $FW/partition_table/partition-table.bin || exit 1
i=0; for f in $W/app.*; do off=$(printf "0x%x" $((0x10000 + i * 65536))); wr $off $f || exit 1; i=$((i+1)); done
echo ALL WRITTEN
