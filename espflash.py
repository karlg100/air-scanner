#!/usr/bin/env python3
"""ESP Air Scanner: find newly plugged-in ESP32 boards, identify them, and flash ESP-SDR onto them.

Used by web.py (web page + touchscreen go through its API). Nothing is ever flashed without an explicit request,
and the port the scanner is using is never touched.

  discover()            serial ports that look like an ESP32 (Espressif native USB, CH340/CH9102, CP210x, FTDI)
  start_identify(key)   esptool flash-id -> chip, MAC, flash size; then a gentle probe for ESP-SDR (SYNC/INFO)
  start_flash(key)      esptool write-flash of firmware/<chip>/ (from the ESP-IDF build's flash_args), then verify
  JOB                   progress of the identify/flash job (one at a time)
"""
import os, re, sys, time, glob, threading, subprocess, secrets

HERE = os.path.dirname(os.path.abspath(__file__))
FW_DIR = os.environ.get("AIRSCAN_FW_DIR", os.path.join(HERE, "firmware"))
PY = sys.executable
USB_KIND = {"303a": "Espressif native USB", "1a86": "CH340 / CH9102 USB-serial", "10c4": "CP210x USB-serial", "0403": "FTDI USB-serial"}
CHIP_IDS = {"ESP32": "esp32", "ESP32-S2": "esp32s2", "ESP32-S3": "esp32s3", "ESP32-C2": "esp32c2", "ESP32-C3": "esp32c3",
            "ESP32-C5": "esp32c5", "ESP32-C6": "esp32c6", "ESP32-C61": "esp32c61", "ESP32-H2": "esp32h2"}
CHIP_ROLE = {"esp32c5": "5 GHz + 2.4 GHz receiver", "esp32": "2.4 GHz receiver", "esp32s3": "2.4 GHz receiver",
             "esp32c3": "2.4 GHz receiver", "esp32c6": "2.4 GHz receiver"}

DEVICES = {}        # key -> identify results / state, kept while the process runs
JOB = {"state": "idle"}
_LOCK = threading.Lock()

def _read(p, default=None):
    try:
        with open(p) as f: return f.read().strip()
    except Exception: return default

def _usb_dir(tty):
    d = os.path.realpath(os.environ.get("AIRSCAN_SYSFS", "/sys") + f"/class/tty/{tty}/device")
    for _ in range(6):
        if os.path.exists(os.path.join(d, "idVendor")): return d
        d = os.path.dirname(d)
    return None

def _ours():
    """This process and its children (esptool, probes): their open ports don't count as 'in use by another program'."""
    me, kids = os.getpid(), set()
    for st in glob.glob("/proc/[0-9]*/stat"):
        try:
            f = open(st).read().rsplit(")", 1)[1].split()
            if int(f[1]) == me: kids.add(int(st.split("/")[2]))
        except Exception:
            pass
    return {me} | kids

def _busy(dev):
    """Is the port open in some other process (e.g. the scanner, a serial monitor)?"""
    ours = _ours()
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if int(fd.split("/")[2]) in ours: continue
            if os.readlink(fd) == dev: return True
        except (OSError, ValueError):
            pass
    return False

def chip_id(name):
    """'ESP32-C5HR8' (esptool 5 prints the package variant) -> 'esp32c5'; longest known family prefix wins."""
    n = (name or "").upper()
    for k in sorted(CHIP_IDS, key=len, reverse=True):
        if n == k or (n.startswith(k) and k != "ESP32") or (k == "ESP32" and re.fullmatch(r"ESP32(-D0WD.*|-PICO.*|-U4WDH|-S0WD)?", n.split()[0] if n else "")):
            return k, CHIP_IDS[k]
    return name, (name or "").lower().replace("-", "")

def firmware_for(chip):
    d = os.path.join(FW_DIR, chip)
    return d if os.path.exists(os.path.join(d, "flash_args")) else None

def available_firmware():
    return sorted(c for c in os.listdir(FW_DIR) if firmware_for(c)) if os.path.isdir(FW_DIR) else []

def discover(exclude=()):
    out = []
    for tty in sorted(os.listdir(os.environ.get("AIRSCAN_SYSFS", "/sys") + "/class/tty")):
        if not re.match(r"tty(USB|ACM)\d+$", tty): continue
        u = _usb_dir(tty)
        if not u: continue
        vid, pid = _read(os.path.join(u, "idVendor"), ""), _read(os.path.join(u, "idProduct"), "")
        if vid not in USB_KIND: continue
        dev = os.path.join(os.environ.get("AIRSCAN_DEVDIR", "/dev"), tty)
        serial_no = _read(os.path.join(u, "serial"))
        key = (serial_no or f"{vid}{pid}-{os.path.basename(u)}").replace(":", "").replace("/", "")[:40]
        d = dict(key=key, port=dev, vid=vid, pid=pid, usb=f"{vid}:{pid}", kind=USB_KIND[vid],
                 product=_read(os.path.join(u, "product")), maker=_read(os.path.join(u, "manufacturer")), serial=serial_no,
                 in_use=dev in exclude or _busy(dev), scanner_port=dev in exclude)
        d.update(DEVICES.get(key, {}))
        d["port"] = dev                                   # the port can change between plug-ins
        out.append(d)
    return out

def _find(key):
    for d in discover():
        if d["key"] == key: return d
    raise ValueError("device not found (unplugged?)")

def _run(args, on_line=None, timeout=240):
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines, late = [], threading.Event()
    timer = threading.Timer(timeout, lambda: (late.set(), p.kill())); timer.daemon = True; timer.start()      # also when the tool says nothing at all
    buf = ""
    while True:
        ch = p.stdout.read(1)
        if not ch:
            if p.poll() is not None: break
            continue
        if ch in "\r\n":
            if buf.strip():
                lines.append(buf.strip())
                if on_line: on_line(buf.strip())
            buf = ""
        else:
            buf += ch
    timer.cancel()
    if buf.strip(): lines.append(buf.strip())
    if late.is_set(): lines.append("timed out")
    return p.wait(), lines

def native_usb(port):
    tty = os.path.basename(port); u = _usb_dir(tty)
    return bool(u) and _read(os.path.join(u, "idVendor"), "") == "303a"

def probe_sdr(port, bauds=(2000000, 230400, 115200), wait=0.0):
    """Gentle ESP-SDR check, SYNC then INFO. On Espressif native USB (USB-Serial/JTAG) DTR/RTS are left asserted, as the
    kernel sets them on open: driving them low resets the chip, and with DTR low at the wrong moment into download mode."""
    nat = native_usb(port)
    if nat: bauds = bauds[:1]                                    # baud is meaningless on USB-Serial/JTAG
    import serial
    time.sleep(wait)
    for baud in bauds:
        try:
            s = serial.Serial(); s.port = port; s.baudrate = baud; s.timeout = 0.4; s.write_timeout = 1
            s.dtr = nat; s.rts = nat; s.open()
        except Exception:
            time.sleep(0.5); continue
        try:
            nonce = str(secrets.randbelow(10 ** 9))
            if nat: time.sleep(1.5)                               # give a freshly started app time to bring up its console
            s.write(b"\n"); time.sleep(0.15); s.reset_input_buffer()
            s.write(f"SYNC {nonce}\n".encode())
            end, buf = time.time() + (3.0 if nat else 1.5), b""
            while time.time() < end:
                buf += s.read(s.in_waiting or 1)
                if f"SYNC {nonce}".encode() in buf: break
            else:
                continue
            s.readline(); s.write(b"INFO\n")
            info = s.readline().decode(errors="replace").strip()
            if not info and nat:                               # USB-Serial/JTAG replies can lag; give it a moment
                time.sleep(0.8); info = s.readline().decode(errors="replace").strip()
            if re.match(r"(ESP32|C\d+|S\d+|H\d+)?SDR \d", info): return dict(running=True, info=info, baud=baud)   # ESP32SDR / C5SDR / ...
        except Exception:
            pass
        finally:
            try: s.close()
            except Exception: pass
    return dict(running=False)

def _identify(d):
    JOB.update(state="identify", key=d["key"], port=d["port"], pct=None, msg="Asking the chip who it is…", log=[], started=time.time())
    after = "watchdog-reset" if d.get("vid") == "303a" else "hard-reset"
    nostub = ["--no-stub"] if d.get("vid") == "303a" else []      # a failed stub start leaves a C5 wedged until power-cycled
    rc, lines = _run([PY, "-m", "esptool", *nostub, "--port", d["port"], "--baud", "115200", "--before", "default-reset",
                      "--after", after, "flash-id"], timeout=60)
    _save_log(d, "identify", lines)
    JOB["log"] = lines[-12:]
    txt = "\n".join(lines)
    m = (re.search(r"Detecting chip type\.*\s*(ESP32(?:-[A-Z0-9]+)?)", txt) or re.search(r"Connected to (ESP32(?:-[A-Z0-9]+)?)", txt)
         or re.search(r"(?:Chip is|Chip type:)\s*(ESP32(?:-[A-Z0-9]+)?)", txt))
    if rc != 0 or not m:
        raise RuntimeError("esptool couldn't talk to it" + (f": {lines[-1]}" if lines else "") +
                           ". If it's an ESP32, hold BOOT while plugging it in and try again.")
    family, chip = chip_id(m.group(1))
    variant = (re.search(r"(?:Chip is|Chip type:)\s*(ESP32[-A-Z0-9]*)", txt) or [None, None])[1]
    mac = ((re.search(r"BASE MAC:\s*([0-9a-f:]{17})", txt, re.I) or re.search(r"MAC:\s*([0-9a-f:]{17})", txt, re.I)) or [None, None])[1]
    size = (re.search(r"Detected flash size:\s*(\S+)", txt) or [None, None])[1]
    JOB.update(msg="Checking whether ESP-SDR is already on it…")
    sdr = probe_sdr(d["port"], wait=2.0)
    res = dict(chip=chip, chip_name=family + (f" ({variant[6:]})" if variant and variant != family else ""), mac=mac, flash_size=size, identified=time.time(),
               sdr=sdr.get("running", False), sdr_info=sdr.get("info"), firmware=bool(firmware_for(chip)),
               role=CHIP_ROLE.get(chip))
    DEVICES.setdefault(d["key"], {}).update(res)
    return res

def _flash(d):
    chip = DEVICES.get(d["key"], {}).get("chip")
    fw = firmware_for(chip) if chip else None
    if not fw: raise RuntimeError(f"no ESP-SDR firmware built for {chip or 'this chip'}")
    lines = [l.strip() for l in open(os.path.join(fw, "flash_args")) if l.strip()]
    opts, parts = [], []
    for l in lines:
        if l.startswith("--"):
            for tok in l.split():
                opts.append(tok.replace("_", "-") if tok.startswith("--") else tok)
        else:
            off, f = l.split(None, 1); parts += [off, os.path.join(fw, f)]
    files = len(parts) // 2; done = {"n": 0, "last": 0.0}
    def prog(line):
        m = re.search(r"(\d+(?:\.\d+)?)\s?%", line)
        if "Writing at" in line and m:
            p = float(m.group(1))
            if p < done["last"] - 50: done["n"] += 1          # next file started
            done["last"] = p
            JOB["pct"] = round(100 * min(1, (done["n"] + p / 100) / files))
        if line.startswith("Wrote ") or "Hash of data verified" in line:
            done["n"] = min(files, done["n"] + (1 if line.startswith("Wrote ") else 0)); done["last"] = 0
        JOB["log"] = (JOB.get("log") or [])[-11:] + [line]
    JOB.update(state="flash", key=d["key"], port=d["port"], pct=0, msg=f"Writing ESP-SDR to the {DEVICES[d['key']]['chip_name']}…",
               log=[], started=time.time())
    after = "watchdog-reset" if d.get("vid") == "303a" else "hard-reset"
    if d.get("vid") == "303a":
        rc, out, verified, files = _flash_pieces(d, chip, opts, parts)
    else:
        rc, out = _run([PY, "-m", "esptool", "--chip", chip, "--port", d["port"], "--baud", "460800", "--before", "default-reset",
                        "--after", after, "write-flash", *opts, *parts], on_line=prog, timeout=300)
        verified = sum("Hash of data verified" in l for l in out)
    log = _save_log(d, "flash", out)
    if rc != 0 or verified < files:
        err = next((l for l in reversed(out) if re.search(r"error|fatal|failed|timed out", l, re.I)), out[-1] if out else f"esptool exit {rc}")
        DEVICES[d["key"]].update(last_flash=dict(ok=False, at=time.time(), msg=err, log=log))
        raise RuntimeError(f"flashing stopped part-way ({verified} of {files} parts written and verified): {err}. "
                           "The board won't boot until it's flashed completely; press Flash ESP-SDR to try again.")
    DEVICES[d["key"]].update(last_flash=dict(ok=True, at=time.time(), msg="all parts written and verified", log=log))
    JOB.update(pct=100, msg="Flashed. Checking that ESP-SDR answers…")
    time.sleep(1.0)
    port = d["port"]
    for _ in range(20):                                         # native USB re-enumerates after the reset (maybe on a new ttyACM)
        try: port = _find(d["key"])["port"]; break
        except ValueError: time.sleep(0.5)
    sdr = probe_sdr(port, wait=2.5)
    if not sdr.get("running") and d.get("vid") == "303a":
        # the first boot after a piece-by-piece flash sometimes doesn't answer; a second watchdog reset fixes it
        JOB.update(msg="Flashed. Restarting it once more…")
        _run([PY, "-m", "esptool", "--no-stub", "--chip", chip, "--port", port, "--before", "default-reset", "--after", "watchdog-reset", "chip-id"], timeout=30)
        time.sleep(3)
        try: port = _find(d["key"])["port"]
        except ValueError: pass
        sdr = probe_sdr(port, wait=3)
    DEVICES[d["key"]].update(sdr=sdr.get("running", False), sdr_info=sdr.get("info"), flashed=time.time())
    if not sdr.get("running"):
        raise RuntimeError("flashed OK, but ESP-SDR didn't answer yet; unplug and replug it, then press Check again")
    return sdr

PIECE = 0x10000
def _flash_pieces(d, chip, opts, parts):
    """Native-USB boards (C5 etc.): write in 64 KB pieces, each its own esptool run without the stub flasher, retried up to
    5 times. A board that browns out or drops off USB mid-write (seen on the Pi 3's weak USB power) then only loses one
    piece, and a failed stub start can't wedge it. Each piece is hash-verified by esptool."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="espflash-")
    pieces = []
    for off, f in zip(parts[0::2], parts[1::2]):
        data = open(f, "rb").read(); base = int(off, 16)
        for i in range(0, len(data), PIECE):
            pf = os.path.join(tmp, f"{base + i:08x}.bin")
            with open(pf, "wb") as g: g.write(data[i:i + PIECE])
            pieces.append((f"0x{base + i:x}", pf, os.path.basename(f)))
    out, ok = [], 0
    for n, (off, pf, name) in enumerate(pieces):
        JOB["pct"] = round(100 * n / len(pieces))
        for attempt in range(1, 6):
            port = next((x["port"] for x in discover() if x["key"] == d["key"]), None)
            if not port: time.sleep(2); continue
            rc, lines = _run([PY, "-m", "esptool", "--no-stub", "--chip", chip, "--port", port, "--before", "default-reset",
                              "--after", "no-reset", "write-flash", *opts, off, pf], timeout=90)
            good = rc == 0 and any("Hash of data verified" in l for l in lines)
            line = f"{name} @ {off}: " + ("ok" if good else "retry, " + next((l for l in reversed(lines) if "ERROR" in l or "Lost" in l), f"exit {rc}"))
            out.append(line); JOB["log"] = (JOB.get("log") or [])[-11:] + [line]
            if good: ok += 1; break
            time.sleep(3)
        else:
            break
    if ok == len(pieces):
        port = next((x["port"] for x in discover() if x["key"] == d["key"]), d["port"])
        _run([PY, "-m", "esptool", "--no-stub", "--chip", chip, "--port", port, "--before", "default-reset", "--after", "watchdog-reset", "chip-id"], timeout=30)
    for f in glob.glob(os.path.join(tmp, "*")): os.remove(f)
    os.rmdir(tmp)
    return (0 if ok == len(pieces) else 1), out, ok, len(pieces)

def _save_log(d, kind, lines):
    """Full esptool output, kept for diagnosis: logs/esp-<key>-<kind>.log (latest run of each kind)."""
    try:
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        p = os.path.join(HERE, "logs", f"esp-{d['key']}-{kind}.log")
        with open(p, "w") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + "\n".join(lines) + "\n")
        return p
    except Exception:
        return None

FLASH_LOCK = "/tmp/airscan-flash.lock"      # scanner.py leaves Espressif native-USB boards alone while this exists

def _worker(kind, key):
    try:
        with open(FLASH_LOCK, "w") as f: f.write(key)
    except OSError:
        pass
    try:
        d = _find(key)
        if d["scanner_port"] or (d["in_use"] and kind == "flash"):
            raise RuntimeError(f"{d['port']} is in use (the scanner or another program has it open)")
        if kind == "identify": res = _identify(d)
        else:
            if not DEVICES.get(key, {}).get("chip"): _identify(d)
            res = _flash(d)
        JOB.update(state="done", result=res, msg=("ESP-SDR is running: " + res["info"]) if kind == "flash" else
                   f"{res['chip_name']}" + (" · ESP-SDR already on it" if res.get("sdr") else " · ready to flash" if res.get("firmware") else " · no ESP-SDR build for this chip"),
                   finished=time.time())
    except Exception as e:
        JOB.update(state="error", msg=str(e), finished=time.time())
    finally:
        try: os.remove(FLASH_LOCK)
        except OSError: pass

def start(kind, key):
    with _LOCK:
        if JOB.get("state") in ("identify", "flash"):
            if JOB.get("key") == key and (JOB["state"] == kind or kind == "identify"):
                return dict(started=True, already=True)      # double tap, or the web page and touchscreen both asked
            raise ValueError("busy " + ("flashing" if JOB["state"] == "flash" else "identifying") + " another board; try again in a moment")
        JOB.clear(); JOB.update(state="identify" if kind == "identify" else "flash", key=key, msg="Starting…", pct=None, log=[])
        threading.Thread(target=_worker, args=(kind, key), daemon=True).start()
    return dict(started=True)
