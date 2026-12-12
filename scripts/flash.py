#!/usr/bin/env python3
"""Flash ESP-SDR onto an ESP32 board from the command line (Linux; the Raspberry Pi).

Uses the same code as the web page's flasher (espflash.py): it finds boards on USB, identifies the chip with esptool,
picks firmware/<chip>/, and on native-USB boards (ESP32-C5/C3/C6/S3) writes 64 KB verified pieces without esptool's stub,
finishing with a watchdog reset. Then it checks that ESP-SDR answers.

  scripts/flash.py list                      boards that look like an ESP32
  scripts/flash.py identify [--port P]       chip, MAC, flash size, and whether ESP-SDR is already running
  scripts/flash.py flash [--port P] [--yes] [--stop-services] [--fw-dir DIR]

--stop-services  if the receiver supervisor (airscan-rx) has the board open, stop it for the duration and start it again
                 afterwards (needs sudo; every receiver pauses meanwhile). The web page's Flash button doesn't pause the
                 others: the supervisor stops just that board's scanner.
--fw-dir DIR     use another firmware folder (default: firmware/ next to espflash.py)

On macOS or Windows, use scripts/flash-esptool.sh instead (plain esptool, no chunking).
"""
import argparse, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
APP = ROOT if os.path.exists(os.path.join(ROOT, "espflash.py")) else os.path.expanduser("~/air-scanner")


def pick(boards, port):
    if port:
        b = [d for d in boards if d["port"] == port]
        if not b: sys.exit(f"{port}: not an ESP32-looking USB serial port (see 'list')")
        return b[0]
    free = [d for d in boards if not d["in_use"]] or boards
    if len(free) != 1:
        sys.exit("several boards found; pick one with --port:\n" + "\n".join(f"  {d['port']}  {d['kind']}" for d in boards)
                 if free else "no ESP32 board found on USB")
    return free[0]


def run(espflash, kind, d):
    espflash.start(kind, d["key"])
    seen, last = 0, None
    while True:
        J = dict(espflash.JOB)
        log = J.get("log") or []
        for line in log[seen if seen <= len(log) else 0:]:
            print("   ", line)
        seen = len(log)
        status = (J.get("msg"), J.get("pct"))
        if status != last:
            print(f"[{J.get('pct') if J.get('pct') is not None else '..'}%] {J.get('msg')}"); last = status
        if J.get("state") in ("done", "error"):
            return J
        time.sleep(0.5)


def service_for(port):
    """The service whose processes have this port open: the supervisor (airscan-rx, whose scanner workers are its
    children), or the capture services from before plugins."""
    held = set()
    for fd in __import__("glob").glob("/proc/[0-9]*/fd/*"):
        try:
            if os.path.realpath(fd) == os.path.realpath(port): held.add(fd.split("/")[2])
        except OSError:
            pass
    for svc in ("airscan-rx", "airscan-capture5", "airscan-capture"):
        if subprocess.run(["systemctl", "is-active", "--quiet", svc]).returncode != 0: continue
        cg = f"/sys/fs/cgroup/system.slice/{svc}.service/cgroup.procs"
        try: pids = set(open(cg).read().split())
        except OSError:
            pids = {subprocess.run(["systemctl", "show", "-p", "MainPID", "--value", svc], capture_output=True, text=True).stdout.strip()}
        if held & pids: return svc
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["list", "identify", "flash"])
    ap.add_argument("--port")
    ap.add_argument("--yes", action="store_true", help="don't ask before flashing")
    ap.add_argument("--stop-services", action="store_true")
    ap.add_argument("--fw-dir")
    a = ap.parse_args()
    if a.fw_dir: os.environ["AIRSCAN_FW_DIR"] = os.path.abspath(a.fw_dir)
    sys.path.insert(0, APP)
    import espflash

    boards = espflash.discover()
    if a.cmd == "list":
        if not boards: print("no ESP32-looking USB serial ports")
        for d in boards:
            print(f"{d['port']:14} {d['usb']}  {d['kind']:28} {d.get('product') or ''}  {'(in use)' if d['in_use'] else ''}")
        print("firmware available for:", ", ".join(espflash.available_firmware()) or "none")
        return
    d = pick(boards, a.port)
    stopped = None
    if d["in_use"]:
        svc = service_for(d["port"])
        if not (a.stop_services and svc):
            sys.exit(f"{d['port']} is in use" + (f" by {svc}; add --stop-services" if svc else " by another program"))
        print(f"stopping {svc}"); subprocess.run(["sudo", "systemctl", "stop", svc], check=True); stopped = svc
        time.sleep(1); d = pick(espflash.discover(), d["port"])
    try:
        J = run(espflash, "identify", d)
        if J["state"] == "error": sys.exit("identify failed: " + J.get("msg", ""))
        r = J["result"]
        print(f"\n{r['chip_name']}  MAC {r.get('mac')}  flash {r.get('flash_size')}  "
              f"ESP-SDR {'running: ' + (r.get('sdr_info') or '') if r.get('sdr') else 'not running'}")
        if a.cmd == "identify": return
        fw = espflash.firmware_for(r["chip"])
        if not fw: sys.exit(f"no firmware for {r['chip']} in {espflash.FW_DIR}")
        ver = open(os.path.join(fw, "VERSION")).read().strip() if os.path.exists(os.path.join(fw, "VERSION")) else "?"
        print(f"firmware: {fw}\n  {ver}")
        if not a.yes and input(f"Flash ESP-SDR onto {d['port']}? [y/N] ").strip().lower() != "y":
            sys.exit("not flashed")
        J = run(espflash, "flash", d)
        if J["state"] == "error": sys.exit("flash failed: " + J.get("msg", ""))
        print("\nOK:", J.get("msg"))
    finally:
        if stopped:
            print(f"starting {stopped}"); subprocess.run(["sudo", "systemctl", "start", stopped])


if __name__ == "__main__":
    main()
