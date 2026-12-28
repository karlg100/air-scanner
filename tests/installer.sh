#!/bin/bash
# The one-command installer from start to end, on this machine: it installs services and packages for real, so run it on a
# throwaway one (CI does). $SOURCE says what the first install takes, for example "--branch dev".
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; APP="$HOME/air-scanner"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
step() { printf '\n######## %s\n' "$*"; }
fail() { echo "FAILED: $*"; journalctl -u airscan-web -u airscan-rx -n 60 --no-pager || true; exit 1; }
page() { curl -fsS -m 10 http://localhost:8080/api/meta >/dev/null; }
[ ! -e "$APP" ] || { echo "$APP exists; not running here"; exit 1; }

step "a download that breaks off does nothing"
head -c "$(($(stat -c %s "$ROOT/install.sh") - 20))" "$ROOT/install.sh" | bash || true
[ ! -e "$APP" ] || fail "half a script ran"

step "install, piped into bash"
# shellcheck disable=SC2086
bash -s -- ${SOURCE:---source "$ROOT"} < "$ROOT/install.sh"
page || fail "no page"
for s in airscan-web airscan-rx airscan-radio-guard airscan-ble; do systemctl is-enabled --quiet "$s" || fail "$s isn't enabled"; done
! systemctl is-enabled --quiet airscan-tft || fail "the touchscreen is on without --tft"
sudo test -f /etc/sudoers.d/airscan || fail "no sudo rule"
[ -x "$APP/tools/rtl_433" ] || fail "rtl_433 wasn't built"
[ "$(stat -c %U "$APP/web.py")" = "$(id -un)" ] || fail "wrong owner"
[ "$(stat -c '%U %a' /usr/local/lib/air-scanner/radio.sh)" = "root 755" ] || fail "radio.sh for root can be changed by others"
"$APP/install.sh" --status

step "with a simulated receiver"
for s in airscan-web airscan-rx; do
  printf '[Service]\nEnvironment=AIRSCAN_SIM=1 AIRSCAN_DRIVERS=sim\n' | sudo install -D -m 644 /dev/stdin "/etc/systemd/system/$s.service.d/sim.conf"
done
sudo systemctl daemon-reload; sudo systemctl restart airscan-web airscan-rx
swept() { curl -fsS -m 10 http://localhost:8080/api/bands | python3 -c 'import json, sys; sys.exit(not any(b.get("last_sweep") and b.get("assigned") == "sim0" for b in json.load(sys.stdin)["bands"]))'; }
for i in $(seq 30); do swept 2>/dev/null && break; [ "$i" -lt 30 ] || fail "the simulated receiver doesn't sweep"; sleep 2; done

step "update: your files, settings and choices stay, old program files go"
echo keep > "$APP/data/mine"; echo '# mine' > "$APP/plugins/mine.py"; echo '{}' > "$APP/ap_names.json"
echo old > "$APP/ui/gone.js"; { cat "$APP/.installed"; echo ui/gone.js; } | LC_ALL=C sort > "$W/l"; cp "$W/l" "$APP/.installed"
echo first > "$APP/VERSION"
sudo systemctl disable --now airscan-ble
"$APP/install.sh" --source "$ROOT" | tee "$W/log"
grep -q "sweeping again: sim0" "$W/log" || fail "the receivers weren't checked"
page || fail "no page after the update"
[ "$(cat "$APP/data/mine")" = keep ] && [ -f "$APP/plugins/mine.py" ] && [ -f "$APP/ap_names.json" ] || fail "a user's file is gone"
[ ! -e "$APP/ui/gone.js" ] || fail "an old program file stayed"
! systemctl is-enabled --quiet airscan-ble || fail "the update turned the Bluetooth scan on again"

step "a version that doesn't start is undone"
cp -R "$ROOT" "$W/broken"; echo 'raise SystemExit("broken on purpose")' > "$W/broken/web.py"; echo '#' > "$W/broken/extra.py"
before="$(cat "$APP/VERSION")"
if "$APP/install.sh" --source "$W/broken"; then fail "a broken version was accepted"; fi
page || fail "no page after the undo"
[ "$(cat "$APP/VERSION")" = "$before" ] && [ ! -e "$APP/extra.py" ] || fail "the old version isn't back"

step "a version whose receivers don't work is undone"
cp -R "$ROOT" "$W/deaf"; echo 'raise SystemExit("broken on purpose")' > "$W/deaf/scanner.py.new"; mv "$W/deaf/scanner.py.new" "$W/deaf/scanner.py"
if "$APP/install.sh" --source "$W/deaf"; then fail "a version without working receivers was accepted"; fi
[ "$(cat "$APP/VERSION")" = "$before" ] && swept || fail "the old version isn't back"

step "roll back"
bash "$ROOT/install.sh" --rollback
page || fail "no page after the rollback"
[ "$(cat "$APP/VERSION")" = first ] && [ -f "$APP/data/mine" ] || fail "not the first version"

step "uninstall keeps the data"
"$APP/install.sh" --uninstall
! page 2>/dev/null || fail "still running"
[ -f "$APP/data/mine" ] && [ -f "$APP/plugins/mine.py" ] && [ ! -e "$APP/web.py" ] && [ ! -e "$APP/ui" ] || { ls -A "$APP"; fail "uninstall"; }
[ ! -e /etc/systemd/system/airscan-web.service ] && ! sudo test -e /etc/sudoers.d/airscan || fail "system files left"

sudo rm -rf /etc/systemd/system/airscan-web.service.d /etc/systemd/system/airscan-rx.service.d
printf '\nall good\n'
