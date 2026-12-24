#!/bin/bash
# Install or update ESP Air Scanner on a Raspberry Pi from this checkout. Idempotent; safe to re-run.
#   scripts/install.sh [--no-enable] [--no-tft | --tft]
#     --no-tft  no touchscreen on this Pi: leaves out the PiTFT overlay, the touch driver and the touchscreen app, and
#               keeps the desktop if there is one. Remembered for later updates; run once with --tft after fitting one.
# Copies the app to ~/air-scanner (data/ and logs/ untouched), installs systemd units (paths rewritten for this
# user's home), system config (touch driver, persistent journal, hardware watchdog, AirPcap udev rule), the PiTFT
# overlay, and sets the boot target to multi-user. See docs/install.md.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/air-scanner"
ENABLE=1; NOTFT="$DEST/data/no-tft"
mkdir -p "$DEST/data"
for a in "$@"; do
  case "$a" in
    --no-enable) ENABLE=0;;
    --no-tft) touch "$NOTFT";;
    --tft) rm -f "$NOTFT";;
    *) echo "unknown option: $a"; exit 2;;
  esac
done
TFT=1; [ -f "$NOTFT" ] && TFT=0

echo "app -> $DEST"
mkdir -p "$DEST/data" "$DEST/logs" "$DEST/tools"
cp "$SRC"/*.py "$SRC"/index.html "$SRC"/radio.sh "$SRC"/ap_*.example.json "$DEST/"
# ap_names.json / ap_radios.json are optional (your APs are found automatically and named on the web page); an existing
# one is kept, and never overwritten
mkdir -p "$DEST/receivers" "$DEST/plugins" "$DEST/ui" "$DEST/classifiers" "$DEST/datamodes" "$DEST/digital"
cp "$SRC"/ui/*.css "$SRC"/ui/*.js "$SRC"/ui/*.json "$DEST/ui/"
cp "$SRC"/classifiers/*.py "$DEST/classifiers/"
cp "$SRC"/datamodes/*.py "$DEST/datamodes/"
cp "$SRC"/digital/*.py "$DEST/digital/"
cp "$SRC"/receivers/*.py "$DEST/receivers/"
[ -d "$SRC/plugins" ] && cp "$SRC"/plugins/*.py "$DEST/plugins/" 2>/dev/null || true
chmod +x "$DEST/radio.sh"
cp -r "$SRC/tools/." "$DEST/tools/"
cp -r "$SRC/firmware" "$DEST/"

if command -v apt-get >/dev/null && ! { dpkg -s librtlsdr0 && dpkg -s rtl-433; } >/dev/null 2>&1; then
  echo "packages for RTL-SDR dongles: librtlsdr0, rtl-433"
  sudo apt-get install -y -q librtlsdr0 rtl-433 >/dev/null || echo "  (couldn't install them; RTL-SDR support stays off until they're there)"
fi
echo "current rtl_433 (built here once; the packaged one knows fewer devices)"
"$SRC/scripts/build-rtl433.sh" "$DEST/tools/rtl_433" || echo "  (couldn't build it; using the packaged one)"
[ -x "$HOME/venv/bin/python" ] || { echo "creating ~/venv"; python3 -m venv "$HOME/venv"; }
"$HOME/venv/bin/pip" install -q -r "$SRC/requirements.txt"

echo "systemd units"
# Before plugins there was one capture service per receiver; the supervisor (airscan-rx) replaces both.
for old in airscan-capture airscan-capture5; do
  if [ -f "/etc/systemd/system/$old.service" ]; then
    echo "replacing $old with airscan-rx"
    sudo systemctl disable --now "$old" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$old.service"
  fi
done
for u in "$SRC"/systemd/*.service; do
  sed -e "s#/home/pi#$HOME#g" -e "s#^User=pi#User=$USER#" "$u" | sudo tee "/etc/systemd/system/$(basename "$u")" >/dev/null
done
sudo sed -i "s#/home/pi#$HOME#g" "$DEST/radio.sh"

echo "system config"
[ "$TFT" = 0 ] || sudo install -D -m 644 "$SRC/system/modules-load.d/airscan-touch.conf" /etc/modules-load.d/airscan-touch.conf
sudo install -D -m 644 "$SRC/system/journald.conf.d/airscan-persistent.conf" /etc/systemd/journald.conf.d/airscan-persistent.conf
sudo install -D -m 644 "$SRC/system/system.conf.d/airscan-watchdog.conf" /etc/systemd/system.conf.d/airscan-watchdog.conf
sudo install -D -m 644 "$SRC/system/udev/90-airpcap.rules" /etc/udev/rules.d/90-airpcap.rules
sudo install -D -m 644 "$SRC/system/udev/90-airscan-sdr.rules" /etc/udev/rules.d/90-airscan-sdr.rules
sudo install -D -m 644 "$SRC/system/modprobe.d/airscan-rtlsdr.conf" /etc/modprobe.d/airscan-rtlsdr.conf
sudo udevadm control --reload-rules 2>/dev/null || true
sudo usermod -aG dialout,plugdev "$USER"
sudo mkdir -p /var/log/journal
CFG=/boot/firmware/config.txt
if [ "$TFT" = 1 ] && [ -f "$CFG" ] && ! grep -q "pitft35-resistive" "$CFG"; then
  echo "adding the PiTFT overlay to $CFG (reboot needed)"
  sudo cp "$CFG" "$CFG.bak-airscan"
  grep -v '^#' "$SRC/system/boot/config.txt.snippet" | sudo tee -a "$CFG" >/dev/null
fi
[ "$TFT" = 0 ] || sudo systemctl set-default multi-user.target >/dev/null
sudo systemctl daemon-reload
sudo systemctl daemon-reexec
sudo systemctl restart systemd-journald

if [ "$ENABLE" = 1 ]; then
  sudo systemctl enable airscan-web airscan-rx airscan-radio-guard airscan-ble >/dev/null
  if [ "$TFT" = 1 ]; then sudo systemctl enable airscan-tft >/dev/null
  else sudo systemctl disable --now airscan-tft >/dev/null 2>&1 || true; fi
  sudo systemctl restart airscan-web
  for s in airscan-rx airscan-tft airscan-ble; do
    systemctl is-enabled --quiet "$s" 2>/dev/null && sudo systemctl restart "$s" || true
  done
fi
echo "done. Web UI: http://$(hostname).local:8080"
