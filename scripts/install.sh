#!/bin/bash
# Install or update ESP Air Scanner on a Raspberry Pi from this checkout. Idempotent; safe to re-run.
#   scripts/install.sh [--no-enable] [--no-tft | --tft]
#     --no-tft  no touchscreen on this Pi (the default for a new install): leaves out the PiTFT overlay, the touch driver and
#               the touchscreen app, and keeps the desktop if there is one. Remembered for later updates; run once with --tft
#               after fitting one.
# The one-command installer (../install.sh) downloads a release and runs this. Copies the app to ~/air-scanner (data/ and
# logs/ untouched), installs the packages it needs, systemd units (paths rewritten for this user's home) and system config
# (persistent journal, hardware watchdog, udev rules, and with a touchscreen its driver, overlay and boot target).
# See docs/install.md.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/air-scanner"; USER="$(id -un)"
ENABLE=1; NOTFT="$DEST/data/no-tft"; WANT=""; CFG=/boot/firmware/config.txt
for a in "$@"; do
  case "$a" in
    --no-enable) ENABLE=0;;
    --no-tft|--tft) WANT="$a";;
    *) echo "unknown option: $a"; exit 2;;
  esac
done
mkdir -p "$DEST/data" "$DEST/logs" "$DEST/tools" "$DEST/plugins"
# A new install gets no touchscreen unless asked: setting one up turns the desktop off.
if [ -z "$WANT" ] && [ ! -f /etc/systemd/system/airscan-tft.service ] && ! grep -qs "^dtoverlay=pitft35-resistive" "$CFG"; then WANT=--no-tft; fi
case "$WANT" in --no-tft) touch "$NOTFT";; --tft) rm -f "$NOTFT";; esac
TFT=1; [ -f "$NOTFT" ] && TFT=0

PKGS="python3-venv python3-serial uhubctl iw rfkill bluez librtlsdr0 rtl-433"
[ "$TFT" = 0 ] || PKGS="$PKGS python3-numpy python3-pygame python3-evdev"
if command -v apt-get >/dev/null; then
  missing=()
  for p in $PKGS; do [ "$(dpkg-query -W -f '${db:Status-Status}' "$p" 2>/dev/null)" = installed ] || missing+=("$p"); done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "packages: ${missing[*]}"
    sudo apt-get update -q </dev/null >/dev/null || echo "  (couldn't refresh the package list)"
    for p in "${missing[@]}"; do      # one by one: a package this system doesn't have must not keep the others away
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$p" </dev/null >/dev/null || echo "  (couldn't install $p; what needs it stays off)"
    done
  fi
fi
"$HOME/venv/bin/python" -m pip --version >/dev/null 2>&1 || { echo "creating ~/venv"; python3 -m venv "$HOME/venv"; }
"$HOME/venv/bin/python" -m pip install -q --disable-pip-version-check -r "$SRC/requirements.txt"
echo "current rtl_433 (built here once; the packaged one knows fewer devices)"
bash "$SRC/scripts/build-rtl433.sh" "$DEST/tools/rtl_433" </dev/null || echo "  (couldn't build it; using the packaged one)"

echo "app -> $DEST"
# ap_names.json / ap_radios.json are optional (your APs are found automatically and named on the web page); an existing
# one is kept, and never overwritten. .installed lists what came from here, so files a new version no longer has go away
# and your own (plugins, for example) stay.
LIST="$(mktemp)"; SUDOERS="$(mktemp)"; trap 'rm -f "$LIST" "$SUDOERS"' EXIT
(
  cd "$SRC"
  ls -- *.py index.html install.sh radio.sh ap_*.example.json
  dirs=(ui receivers classifiers datamodes digital tools firmware); [ ! -d plugins ] || dirs+=(plugins)
  find "${dirs[@]}" -type f ! -path '*/__pycache__/*' ! -path tools/rtl_433
) | LC_ALL=C sort > "$LIST"
if [ -f "$DEST/.installed" ]; then
  LC_ALL=C comm -23 "$DEST/.installed" "$LIST" | while IFS= read -r f; do rm -f "$DEST/$f"; done
fi
tar -C "$SRC" -cf - -T "$LIST" | tar -C "$DEST" --no-same-owner -xmf -
cp "$LIST" "$DEST/.installed"
echo "${AIRSCAN_VERSION:-$(git -C "$SRC" describe --tags --always --dirty 2>/dev/null || echo "unknown version")}" > "$DEST/VERSION"
chmod +x "$DEST/radio.sh" "$DEST/install.sh"

echo "systemd units"
# Before plugins there was one capture service per receiver; the supervisor (airscan-rx) replaces both.
for old in airscan-capture airscan-capture5; do
  if [ -f "/etc/systemd/system/$old.service" ]; then
    echo "replacing $old with airscan-rx"
    sudo systemctl disable --now "$old" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$old.service"
  fi
done
new=" "      # only new ones are enabled below: one you turned off on the web page (the Bluetooth scan) stays off
for u in "$SRC"/systemd/*.service; do
  n="$(basename "$u")"
  [ -f "/etc/systemd/system/$n" ] || new="$new${n%.service} "
  sed -e "s#/home/pi#$HOME#g" -e "s#^User=pi#User=$USER#" "$u" | sudo tee "/etc/systemd/system/$n" >/dev/null
done

echo "system config"
[ "$TFT" = 0 ] || sudo install -D -m 644 "$SRC/system/modules-load.d/airscan-touch.conf" /etc/modules-load.d/airscan-touch.conf
sudo install -D -m 644 "$SRC/system/journald.conf.d/airscan-persistent.conf" /etc/systemd/journald.conf.d/airscan-persistent.conf
if grep -qs "Raspberry Pi" /proc/device-tree/model; then
  sudo install -D -m 644 "$SRC/system/system.conf.d/airscan-watchdog.conf" /etc/systemd/system.conf.d/airscan-watchdog.conf
fi
sudo install -D -m 644 "$SRC/system/udev/90-airpcap.rules" /etc/udev/rules.d/90-airpcap.rules
sudo install -D -m 644 "$SRC/system/udev/90-airscan-sdr.rules" /etc/udev/rules.d/90-airscan-sdr.rules
sudo install -D -m 644 "$SRC/system/modprobe.d/airscan-rtlsdr.conf" /etc/modprobe.d/airscan-rtlsdr.conf
sudo udevadm control --reload-rules 2>/dev/null || true
sudo udevadm trigger --subsystem-match=usb 2>/dev/null || true      # receivers that are plugged in already
sudo modprobe -r dvb_usb_rtl28xxu 2>/dev/null || true              # the TV driver may hold a dongle since boot
sudo usermod -aG dialout,plugdev "$USER"
# Raspberry Pi OS asks for a password for sudo since April 2026. The web page can't type one, so allow just what it runs.
# radio.sh gets a copy that only root can change: a rule for a file you can edit would make sudo's password pointless.
sudo install -D -o root -g root -m 755 "$SRC/radio.sh" /usr/local/lib/air-scanner/radio.sh
{
  echo "# ESP Air Scanner: what the web page and the receivers run as root (scripts/install.sh)"
  for c in "/usr/bin/systemctl enable --now airscan-ble" "/usr/bin/systemctl disable --now airscan-ble" \
           "/usr/bin/systemctl restart airscan-ble" "/usr/bin/systemctl restart airscan-tft" /usr/sbin/uhubctl /usr/local/lib/air-scanner/radio.sh; do
    echo "$USER ALL=(root) NOPASSWD: $c"
  done
} > "$SUDOERS"
if sudo visudo -cqf "$SUDOERS"; then sudo install -m 440 "$SUDOERS" /etc/sudoers.d/airscan
else echo "  (couldn't add the sudo rule; some buttons on the page may not work)"; fi
sudo mkdir -p /var/log/journal
if [ "$TFT" = 1 ] && [ -f "$CFG" ] && ! grep -q "pitft35-resistive" "$CFG"; then
  echo "adding the PiTFT overlay to $CFG (reboot needed)"
  sudo cp "$CFG" "$CFG.bak-airscan"
  grep -v '^#' "$SRC/system/boot/config.txt.snippet" | sudo tee -a "$CFG" >/dev/null
  sudo touch /run/airscan-reboot
fi
[ "$TFT" = 0 ] || sudo systemctl set-default multi-user.target >/dev/null
sudo systemctl daemon-reload
sudo systemctl daemon-reexec
sudo systemctl restart systemd-journald

if [ "$ENABLE" = 1 ]; then
  for s in airscan-web airscan-rx airscan-radio-guard airscan-ble; do
    case "$new" in *" $s "*) sudo systemctl enable "$s" >/dev/null 2>&1;; esac
  done
  if [ "$TFT" = 0 ]; then sudo systemctl disable --now airscan-tft >/dev/null 2>&1 || true
  elif [ "$WANT" = --tft ] || [[ "$new" == *" airscan-tft "* ]]; then sudo systemctl enable airscan-tft >/dev/null 2>&1; fi
  sudo systemctl restart airscan-web
  for s in airscan-rx airscan-tft airscan-ble; do
    systemctl is-enabled --quiet "$s" 2>/dev/null && sudo systemctl restart "$s" || true
  done
fi
echo "done. Web UI: http://$(hostname).local:8080"
