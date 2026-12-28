#!/bin/bash
# ESP Air Scanner: install, update, roll back or remove it with one command, on Raspberry Pi OS or another Debian-based system.
#
#   curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash
#
# The same command updates an existing scanner to the latest release. Settings, history and recordings stay. If the new
# version doesn't start, the old one is put back. Options go after "bash -s --", or after ~/air-scanner/install.sh:
#   curl -fsSL .../install.sh | bash -s -- --tft
set -euo pipefail

REPO="karlg100/air-scanner"
DEST="$HOME/air-scanner"
KEEP="$HOME/air-scanner-backups"        # the program files of earlier versions, for --rollback
UNITS="airscan-web airscan-rx airscan-tft airscan-ble airscan-radio-guard"
TMP=""; ASKED=""

usage() {
  cat <<'HELP'
usage: install.sh [action] [options]

Actions (default: install, or update to the latest release)
  --rollback         put back the version from before the last update
  --uninstall        remove the scanner; recordings, history and settings stay in ~/air-scanner/data
  --status           show the installed version, the latest one, and what is running

Options
  --tft              this Pi has the Adafruit PiTFT 3.5" touchscreen: set it up (turns the desktop off)
  --no-tft           no touchscreen (the default for a new install); remembered
  --hd-radio         also build nrsc5, which decodes HD Radio (a few minutes)
  --version vX.Y.Z   install this release instead of the latest
  --branch NAME      install a development branch, such as dev
  --source DIR       install from a checkout on this machine
  --force            go on when that version is already installed, or while someone is listening or recording
  --purge            with --uninstall: delete recordings, history, settings and backups too
HELP
}

say() { printf '\n== %s\n' "$*"; }
die() { printf '\ninstall.sh: %s\n' "$*" >&2; exit 1; }

cleanup() {
  [ -z "$ASKED" ] || kill "$ASKED" 2>/dev/null || true
  [ -z "$TMP" ] || rm -rf "$TMP"
}

installed() { [ -f "$DEST/web.py" ]; }
version() { cat "$DEST/VERSION" 2>/dev/null || echo "unknown version"; }

latest() {   # the tag of the latest release; nothing when there is none. A redirect, so GitHub's API limits don't matter.
  local url; url="$(curl -fsSLI --retry 3 -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest")" || die "can't reach github.com"
  case "$url" in */releases/tag/*) echo "${url##*/}";; esac
}

port() {
  local p; p="$(systemctl show airscan-web -p Environment --value 2>/dev/null | tr ' ' '\n' | sed -n 's/^AIRSCAN_HTTP_PORT=//p')"
  echo "${p:-8080}"
}

need_sudo() {   # ask for the password once, and keep it valid while rtl_433 builds
  command -v sudo >/dev/null || die "sudo is needed"
  if ! sudo -n true 2>/dev/null; then
    echo "Setting up services needs administrator rights."
    sudo -v || die "no administrator rights"
    ( while sleep 60; do sudo -n -v 2>/dev/null || exit; done ) 9>&- & ASKED=$!
  fi
}

check_system() {
  [ "$(uname -s)" = Linux ] || die "this runs on the Raspberry Pi itself, not on $(uname -s). Connect to it with ssh first."
  command -v apt-get >/dev/null && [ -d /run/systemd/system ] || die "this needs Raspberry Pi OS or another Debian-based system with systemd"
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || die "this needs Python 3.11 or newer (Raspberry Pi OS 12 \"bookworm\" or later)"
  local free; free="$(df -Pm "$HOME" | awk 'NR == 2 {print $4}')"
  [ "$free" -ge 1000 ] || die "only $free MB free in $HOME; 1000 MB are needed"
}

in_use() {   # someone listens, follows, records or captures I/Q right now
  python3 - "http://localhost:$(port)" 2>/dev/null <<'PY'
import json, sys, time, urllib.request
def request(path):
    try: return json.load(urllib.request.urlopen(sys.argv[1] + path, timeout=5)).get("request") or {}
    except Exception: return {}      # not running, or an old version without it
audio, iq = request("/api/audio"), request("/api/iq")
busy = iq.get("state") in ("queued", "capturing", "analysing") and time.time() - (iq.get("ts") or 0) < 300
sys.exit(not ((audio.get("until") or 0) > time.time() or busy))
PY
}

healthy() {   # the page answers, and neither main service keeps restarting
  local url i a b; url="http://localhost:$(port)/api/meta"
  for i in $(seq 60); do
    curl -fsS -m 5 -o /dev/null "$url" 2>/dev/null && break
    [ "$i" -lt 60 ] || { echo "the web page doesn't answer"; return 1; }
    sleep 2
  done
  a="$(systemctl show airscan-web airscan-rx -p NRestarts --value)"; sleep 12
  b="$(systemctl show airscan-web airscan-rx -p NRestarts --value)"
  [ "$a" = "$b" ] && systemctl is-active --quiet airscan-web && systemctl is-active --quiet airscan-rx && return 0
  echo "a service keeps stopping"; return 1
}

sweeping() {   # sweeping SINCE: the receivers that finished a sweep after that time, in focus mode too
  python3 - "http://localhost:$(port)/api/meta" "$1" 2>/dev/null <<'PY' || true
import json, sys, urllib.request
m = json.load(urllib.request.urlopen(sys.argv[1], timeout=20))
state = {"sdr24": m.get("sdr"), "sdr5": m.get("sdr5"), **(m.get("rx") or {})}
print(*sorted(r for r, s in state.items() if s and s.get("state") in ("ok", "listening") and (s.get("last_ok") or 0) > float(sys.argv[2])))
PY
}

receivers_back() {   # receivers_back "RX RX": each has swept again since the services started
  local since now r missing i
  [ -n "$1" ] || return 0
  since="$(date -d "$(systemctl show airscan-rx -p ActiveEnterTimestamp --value)" +%s)"
  since=$((since + 15))      # connecting alone counts as "ok" once; only sweeps keep it going
  for i in $(seq 36); do
    now=" $(sweeping "$since") "; missing=""
    for r in $1; do case "$now" in *" $r "*) ;; *) missing="$missing $r";; esac; done
    [ -n "$missing" ] || { echo "receivers sweeping again: $1"; return 0; }
    [ "$i" = 36 ] || sleep 5
  done
  echo "no sweeps from:$missing"; return 1
}

backup() {   # program files and service units; never data/ (it can be gigabytes, and an update leaves it alone)
  local f u; f="$KEEP/$(date -u +%Y%m%dT%H%M%SZ).tgz"
  rm -rf "$DEST/.units"; mkdir -p "$DEST/.units"
  for u in $UNITS; do [ ! -f "/etc/systemd/system/$u.service" ] || cp "/etc/systemd/system/$u.service" "$DEST/.units/"; done
  tar -C "$DEST" --exclude=./data --exclude=./logs --exclude=./plugins --exclude=./ap_names.json --exclude=./ap_radios.json \
    --exclude=__pycache__ -czf "$f.part" .
  mv "$f.part" "$f"; rm -rf "$DEST/.units"
  echo "kept $(version) in $f"
}

remove_program() {   # what the installer put there; your own files stay
  local f
  if [ -f "$DEST/.installed" ]; then
    while IFS= read -r f; do rm -f "$DEST/$f"; done < "$DEST/.installed"
  fi
  rm -f "$DEST/.installed" "$DEST/VERSION"
}

restore() {   # restore FILE
  local u
  tar -tzf "$1" >/dev/null || die "$1 is damaged"
  remove_program
  tar -C "$DEST" -xzmf "$1"
  for u in "$DEST"/.units/*.service; do [ ! -f "$u" ] || sudo install -m 644 "$u" /etc/systemd/system/; done
  rm -rf "$DEST/.units"
  [ ! -f /usr/local/lib/air-scanner/radio.sh ] || sudo install -m 755 "$DEST/radio.sh" /usr/local/lib/air-scanner/radio.sh
  sudo systemctl daemon-reload
  for u in $UNITS; do
    [ "$u" = airscan-radio-guard ] || ! systemctl is-enabled --quiet "$u" 2>/dev/null || sudo systemctl restart "$u" || true
  done
}

last_backup() { find "$KEEP" -maxdepth 1 -name '*.tgz' 2>/dev/null | sort | tail -1; }

rollback() {
  local f from rx; f="$(last_backup)"; from="$(version)"; rx="$(sweeping "$(($(date +%s) - 600))")"
  [ -n "$f" ] || die "there is no earlier version in $KEEP"
  need_sudo
  say "Putting back the version from $(basename "$f" .tgz)"
  restore "$f"
  healthy || die "the earlier version doesn't start either; see: journalctl -u airscan-web -u airscan-rx -n 50"
  rm -f "$f"          # the next --rollback goes one further back
  receivers_back "$rx" || echo "Check the Hardware panel on the page."
  say "Back from $from to $(version)"
}

uninstall() {   # uninstall PURGE
  local u ans=""
  if [ "$1" = 1 ]; then
    { exec 3</dev/tty; } 2>/dev/null || die "--purge asks before it deletes anything, so run it in a terminal"
    printf 'Delete every recording, the history, all settings and the backups in %s and %s? Type yes: ' "$DEST" "$KEEP"
    read -r ans <&3 || true
    [ "$ans" = yes ] || die "nothing removed"
  fi
  need_sudo
  say "Removing ESP Air Scanner"
  for u in $UNITS; do
    [ -f "/etc/systemd/system/$u.service" ] || continue
    sudo systemctl disable --now "$u" 2>/dev/null || true
    sudo rm -f "/etc/systemd/system/$u.service"
  done
  sudo rm -f /etc/modules-load.d/airscan-touch.conf /etc/systemd/journald.conf.d/airscan-persistent.conf \
    /etc/systemd/system.conf.d/airscan-watchdog.conf /etc/udev/rules.d/90-airpcap.rules /etc/udev/rules.d/90-airscan-sdr.rules \
    /etc/modprobe.d/airscan-rtlsdr.conf /etc/sudoers.d/airscan
  sudo rm -rf /usr/local/lib/air-scanner
  sudo systemctl daemon-reload; sudo systemctl daemon-reexec; sudo udevadm control --reload-rules 2>/dev/null || true
  if [ "$1" = 1 ]; then rm -rf "$DEST" "$KEEP"; echo "Everything is deleted."
  else
    remove_program; rm -f "$DEST/tools/rtl_433"
    find "$DEST" -path "$DEST/data" -prune -o -name __pycache__ -type d -prune -exec rm -rf {} +
    find "$DEST" -depth -mindepth 1 -type d -empty ! -path "$DEST/data*" -delete
    echo "Your recordings, history and settings are still in $DEST/data; a new install uses them again."
  fi
  echo "Left in place: the packages, ~/venv, and any touchscreen line in /boot/firmware/config.txt."
}

status() {
  local u new
  installed || { echo "not installed"; return; }
  new="$(latest)"
  echo "installed: $(version)"; echo "latest release: ${new:-none yet}"
  for u in $UNITS; do [ ! -f "/etc/systemd/system/$u.service" ] || printf '%-20s %s\n' "$u" "$(systemctl is-active "$u" 2>/dev/null || true)"; done
  echo "earlier versions kept: $(find "$KEEP" -maxdepth 1 -name '*.tgz' 2>/dev/null | wc -l)"
}

fetch() {   # fetch PATH NAME -> $TMP/src and $NEW
  say "Downloading $2"
  curl -fsSL --retry 3 -o "$TMP/src.tgz" "https://github.com/$REPO/archive/refs/$1.tar.gz" || die "can't download $2; does it exist?"
  mkdir "$TMP/src"; tar -C "$TMP/src" --strip-components=1 -xzf "$TMP/src.tgz"
  NEW="$2"
  case "$1" in heads/*)    # GitHub puts the commit in the archive's comment
    NEW="$2 $(python3 -c 'import sys, tarfile; print(tarfile.open(sys.argv[1]).pax_headers.get("comment", "")[:7])' "$TMP/src.tgz")";;
  esac
  [ -f "$TMP/src/scripts/install.sh" ] || die "$2 has no installer"
}

undo_update() {   # undo_update WHY
  say "The update failed: $1"
  journalctl -u airscan-web -u airscan-rx -n 20 --no-pager 2>/dev/null || true
  local f; f="$(last_backup)"
  echo "putting $OLD back"
  restore "$f"
  healthy || die "$OLD doesn't start either; see: journalctl -u airscan-web -u airscan-rx -n 50"
  rm -f "$f"
  receivers_back "$RX" || echo "Check the Hardware panel on the page."
  die "the update to $NEW failed, so $OLD is back and running"
}

install_or_update() {
  local src="$1" tag="$2" branch="$3" force="$4" hd="$5" opts=("${@:6}") ip
  check_system
  if [ -n "$src" ]; then
    src="$(cd "$src" && pwd)"; [ -f "$src/scripts/install.sh" ] || die "$src is not a checkout of the scanner"
    NEW="$(git -C "$src" describe --tags --always --dirty 2>/dev/null || echo checkout) (local)"
  elif [ -z "$branch" ]; then
    [ -n "$tag" ] || tag="$(latest)"
    [ -n "$tag" ] || die "there is no release yet; add: --branch dev"
    if installed && [ "$(version)" = "$tag" ] && [ "$force" = 0 ] && [ "${#opts[@]}" = 0 ] && [ "$hd" = 0 ]; then
      echo "$tag is already installed. To install it again, add --force."; return
    fi
  fi
  if installed && [ "$force" = 0 ] && in_use; then
    die "someone is listening or recording with the scanner, and an update would cut that off. Try again later, or add --force."
  fi
  need_sudo
  if [ -z "$src" ]; then
    if [ -n "$branch" ]; then fetch "heads/$branch" "$branch"; else fetch "tags/$tag" "$tag"; fi
    src="$TMP/src"
  fi

  if installed; then
    OLD="$(version)"; RX="$(sweeping "$(($(date +%s) - 600))")"
    say "Updating from $OLD to $NEW"
    backup
    AIRSCAN_VERSION="$NEW" bash "$src/scripts/install.sh" "${opts[@]}" || undo_update "installing $NEW stopped with an error"
    say "Checking that it runs"
    healthy || undo_update "$NEW doesn't run properly"
    receivers_back "$RX" || undo_update "not every receiver that worked before is sweeping again"
    find "$KEEP" -maxdepth 1 -name '*.tgz' | sort | head -n -3 | while IFS= read -r f; do rm -f "$f"; done
  else
    say "Installing $NEW (a few minutes)"
    AIRSCAN_VERSION="$NEW" bash "$src/scripts/install.sh" "${opts[@]}" || die "the install stopped with an error. It is safe to run it again."
    say "Checking that it runs"
    healthy || die "it is installed, but not running properly; see: journalctl -u airscan-web -u airscan-rx -n 50"
  fi
  if [ "$hd" = 1 ]; then
    say "Building nrsc5 for HD Radio"
    if bash "$src/scripts/install-nrsc5.sh"; then sudo systemctl restart airscan-rx; else echo "HD Radio couldn't be added; everything else works."; fi
  fi
  ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  say "ESP Air Scanner $NEW is running"
  echo "Open http://$(hostname).local:$(port) or http://${ip:-localhost}:$(port)"
  echo "Update: run the same command again. Undo: ~/air-scanner/install.sh --rollback"
  [ ! -f /run/airscan-reboot ] || echo "Restart the Pi once to turn the touchscreen on: sudo reboot"
}

main() {
  local action=install src="" tag="" branch="" force=0 hd=0 purge=0 opts=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --rollback|--uninstall|--status) action="${1#--}";;
      --tft|--no-tft) opts+=("$1");;
      --hd-radio) hd=1;;
      --force) force=1;;
      --purge) purge=1;;
      --version|--branch|--source)
        [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"
        case "$1" in --version) tag="$2";; --branch) branch="$2";; --source) src="$2";; esac; shift;;
      -h|--help) usage; return;;
      *) usage >&2; die "unknown option: $1";;
    esac
    shift
  done
  [ "$purge" = 0 ] || [ "$action" = uninstall ] || die "--purge goes with --uninstall"
  [ "$(id -u)" != 0 ] || die "run this as your normal user, without sudo; it asks for the password when it needs to"
  if [ "$action" = status ]; then status; return; fi
  installed || [ "$action" = install ] || die "there is no scanner in $DEST"
  mkdir -p "$KEEP"; exec 9>"$KEEP/.lock"
  flock -n 9 || die "another install or update is running"
  TMP="$(mktemp -d)"; trap cleanup EXIT
  case "$action" in
    rollback) rollback;;
    uninstall) uninstall "$purge";;
    install) install_or_update "$src" "$tag" "$branch" "$force" "$hd" "${opts[@]}";;
  esac
}

# On one line and last, so a download that breaks off runs nothing, and replacing this file during an update is safe.
main "$@"; exit
