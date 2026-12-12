#!/bin/sh
# airscan radio control. Run as root (via sudo from web.py).
#   radio.sh off <minutes>  - schedule radios back on after <minutes>, then block Wi-Fi + Bluetooth
#   radio.sh on             - unblock and reconnect (also run at boot by airscan-radio-guard)
set -u
case "${1:-}" in
  off)
    M="${2:-15}"
    case "$M" in ''|*[!0-9]*) echo "bad minutes"; exit 2;; esac
    [ "$M" -ge 1 ] && [ "$M" -le 240 ] || { echo "minutes out of range"; exit 2; }
    systemctl stop airscan-radio-on.timer airscan-radio-on.service 2>/dev/null
    # Independent of the web service: a transient systemd timer turns the radios back on.
    systemd-run --quiet --unit=airscan-radio-on --on-active="${M}min" --timer-property=AccuracySec=5s \
      "$(readlink -f "$0")" on || exit 1
    sleep 2                      # let the HTTP response reach the browser first
    rfkill block wifi
    rfkill block bluetooth
    ;;
  end)
    # end a quiet period early: cancel the pending turn-on timer, then turn on now
    systemctl stop airscan-radio-on.timer 2>/dev/null
    rfkill unblock wifi
    rfkill unblock bluetooth
    nmcli radio wifi on 2>/dev/null
    ;;
  on)
    rfkill unblock wifi
    rfkill unblock bluetooth
    nmcli radio wifi on 2>/dev/null
    ;;
  *) echo "usage: $0 off <minutes> | on | end"; exit 2;;
esac
