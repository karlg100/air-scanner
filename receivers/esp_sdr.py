"""ESP-SDR receivers: ESP32 boards running ESP-SDR (github.com/karlg100/esp-sdr), on a USB-serial bridge (CH340, CP210x,
FTDI) or Espressif native USB.

The driver finds boards, identifies the chip with esptool, flashes the prebuilt image from firmware/<chip>/ (espflash.py),
and resets them. An opened board sweeps with ESP-SDR's on-chip FFT (SPEC) and takes raw I/Q captures (CAP16). Boards
whose firmware has the modem layer (the ESP32-C5 build: SURVEY, ZSURVEY, CAPSNIFF) also run the chip's own Wi-Fi and
802.15.4 receivers between sweeps; those results confirm the classifier's detections ("radio ✓").

The first classic ESP32 keeps the receiver id `sdr24` and the first ESP32-C5 keeps `sdr5`, so history and settings from
before plugins carry on.
"""
import os, sys, time, json, sqlite3, logging, subprocess, threading
import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path: sys.path.insert(0, HERE)

from receivers.base import Driver, Receiver, Caps, Candidate, DeviceGone, NotAnswering, generic_plan
from receivers import hostdsp, usbutil

log = logging.getLogger("airscan.esp_sdr")

USB_KIND = {"303a": "Espressif native USB", "1a86": "CH340 / CH9102 USB-serial", "10c4": "CP210x USB-serial",
            "0403": "FTDI USB-serial"}

# Chip profiles. ranges = where reception was measured to work (ESP-SDR docs/rx-controls.md, Oct 2026).
PROFILES = {
    "esp32":   dict(name="ESP32 SDR", chip="ESP32", ranges=[(1850, 2850)], rates={0: 80e6, 1: 40e6, 6: 16e6},
                    bw_max=67, bw_min=12, xtal=40.0, gain=(0, 127, 60), iq_seconds=1.5, dwell_ms=400, baud=230400,
                    legacy="sdr24", receives="1850–2850 MHz: 2.4 GHz, DECT, n41"),
    "esp32c5": dict(name="ESP32-C5 SDR", chip="ESP32-C5", ranges=[(2200, 2650), (5150, 5900)],
                    rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6},
                    bw_max=48, bw_min=11, xtal=48.0, gain=(0, 80, 65), iq_seconds=0.07, dwell_ms=250, baud=2000000,
                    legacy="sdr5", receives="2200–2650 and 5150–5900 MHz: 2.4 GHz, 5 GHz, n41 up to 2650"),
}
# Other chips run the same 230400-baud build; their reception range hasn't been measured, so stay near 2.4 GHz.
for _c in ("esp32c3", "esp32c6", "esp32s3"):
    PROFILES[_c] = dict(PROFILES["esp32"], name=f"{_c.upper().replace('ESP32', 'ESP32-')} SDR", chip=_c.upper().replace("ESP32", "ESP32-"),
                        ranges=[(2300, 2600)], legacy=None, receives="about 2300–2600 MHz (not measured)")
INFO_PROFILE = {"C5SDR": "esp32c5", "ESP32SDR": "esp32"}     # ESP-SDR's INFO reply names the chip

# Serial ports probed without being asked (sending a SYNC line). Espressif native-USB ports are always probed; a
# USB-serial bridge could be anything (a 3D printer, an Arduino), so only these or boards seen running ESP-SDR before.
AUTO_PROBE = [p for p in os.environ.get("AIRSCAN_ESP_PORTS", "/dev/ttyUSB0").split(",") if p]
REC_RATES = (2, 3, 4, 5)                        # rate codes the C5's REC takes: 20 to 4 MS/s
REC_SLOW = {6: 2e6, 7: 1e6}                     # and with REC1M in its CAPS; for captures these codes mean something else
SPI_FROM_MHZ = 3000             # recordings below this go over USB, even where SPI is wired, unless the setting spi_24 is on
FLASH_LOCK = "/tmp/airscan-flash.lock"          # tools/chunk_flash.sh and manual flashing: leave native-USB boards alone


def _settings_schema(profile, gain_max=None):
    P = PROFILES.get(profile, PROFILES["esp32"]); c5 = profile == "esp32c5"
    s = [dict(key="gain", label="Receiver gain", type="number", default=P["gain"][2], min=0, max=gain_max or P["gain"][1],
              help=("Manual RF gain code (0–80). At 5 GHz the floor only lifts off the C5's quantisation floor above ~50; 65 keeps strong APs below overload."
                    if c5 else "Manual RF gain code. Higher shows weaker signals but strong ones clip. Changing it shifts every level, so a tag is added at the change.")),
         dict(key="dwell_ms", label="Dwell per tuning (ms)", type="number", default=P["dwell_ms"], min=100, max=2000,
              help="5 GHz needs 19 tunings, so a 5 GHz sweep takes about 19 × 2 × dwell." if c5 else
                   "How long each spectrum is averaged. Longer catches more bursts; sweeps get slower."),
         dict(key="extra_every", label="n41 every N sweeps" if c5 else "DECT + n41 every N sweeps", type="number", default=5, min=0, max=50,
              help="Only used if n41 is assigned here." if c5 else "0 turns the extra bands off.")]
    if c5:
        s += [dict(key="survey_every_s", label="Radio survey every (s)", type="number", default=120, min=0, max=3600,
                   help="The C5's own Wi-Fi receiver listens on every channel in turn and decodes beacons and frames: networks, names, real channel widths, clients, signal in dBm. 0 turns it off."),
              dict(key="survey_ms", label="Survey time per channel (ms)", type="number", default=250, min=50, max=2000,
                   help="APs beacon about every 100 ms, so 250 ms hears each one twice. 36 channels x this = one survey."),
              dict(key="label_caps", label="Labelled captures per run", type="number", default=8, min=0, max=30,
                   help="Raw I/Q captured while the modem decodes, on a busy channel: bursts get matched to the frames (and senders) the modem decoded; the rest are left over. 0 turns it off."),
              dict(key="label_every", label="Labelled run every N sweeps", type="number", default=2, min=1, max=50, help="Between surveys."),
              dict(key="zsurvey_every_s", label="Zigbee / Thread survey every (s)", type="number", default=300, min=0, max=3600,
                   help="The C5's own 802.15.4 receiver listens on channels 11-26 in turn, receive-only (no ACKs, no beacon requests): Zigbee and Thread networks, PAN IDs, device addresses, signal. 0 turns it off."),
              dict(key="zsurvey_ms", label="Zigbee survey time per channel (ms)", type="number", default=400, min=20, max=3000, help="16 channels x this = one pass."),
              dict(key="zsurvey_focus_ms", label="Extra listen on active Zigbee channels (ms)", type="number", default=2000, min=0, max=5000,
                   help="802.15.4 traffic is sparse: after each pass, listen this long on up to 3 channels where frames were heard in the last 6 h."),
              dict(key="near_every_s", label="Bluetooth and Zigbee listen every (s)", type="number", default=60, min=0, max=3600,
                   help="A short recording of 8 MHz of the 2.4 GHz band without gaps, read for what the Pi's Bluetooth chip can't tell: connections, classic Bluetooth, who asks whom, exact timing, Zigbee and Thread frames. Its sweeps wait meanwhile. 0 turns it off."),
              dict(key="near_s", label="Length of each such listen (s)", type="number", default=2, min=1, max=5, help="Longer catches more, and gives the Pi more to work through."),
              dict(key="spi_24", label="SPI for 2.4 GHz recordings too", type="toggle", default=False,
                   help="Only matters where the board is wired to the Pi's SPI bus. Sending over unshielded wires adds noise at 2.4 GHz, so recordings there normally use USB. Turn it on if a ground wire is wrapped around the four signal wires: they then come over SPI in half the time, but fewer weak packets are read."),
              dict(key="raw_every", label="Raw I/Q captures per sweep", type="number", default=3, min=0, max=10,
                   help="Packet-decoder captures (~70 ms each over native USB). 5 GHz busy channels first, plus 2.4 GHz BLE / Wi-Fi / 802.15.4 when 2.4 GHz is here. Skipped while the Pi's decoder is still busy. 0 turns them off.")]
    else:
        s.append(dict(key="raw_every", label="Raw I/Q capture every N sweeps", type="number", default=3, min=0, max=50,
                      help="Raw captures confirm Wi-Fi OFDM and decode BLE. 0 turns them off."))
    return s


def esp_plan(profile, band_key, band, caps):
    """The hand-tuned sweeps, and whole-MHz LOs for everything else (FREQ takes whole MHz)."""
    p = profile
    if p == "esp32" and band_key == "wifi":   # LOs in the gaps between channels 1/6/11: no DC bin on a channel centre
        return dict(los=[2425, 2450], bw=67, join="split", split=2437.5, spurs=False)
    if p == "esp32" and band_key == "dect":
        return dict(los=[1905], bw=60, join="nearest", spurs=True)
    if p == "esp32" and band_key == "n41":
        return dict(los=[2521, 2571, 2621, 2671], bw=50, join="nearest", spurs=True)
    if p == "esp32c5" and band_key == "wifi5":                 # LOs on 20 MHz channel edges, 40 MHz apart
        return dict(los=list(range(5170, 5891, 40)), bw=48, join="nearest", spurs=True)
    if p == "esp32c5" and band_key == "wifi":
        return dict(los=[2415, 2445, 2475], bw=48, join="nearest", spurs=False)
    P = generic_plan(caps, band)
    P["los"] = [int(round(x)) for x in P["los"]]; P["spurs"] = band_key != "wifi"
    return P


def profile_caps(profile):
    """Capabilities of a chip profile before the board is opened (for planning and the band table)."""
    P = PROFILES[profile]
    return Caps(ranges=P["ranges"], rates=P["rates"], bw_max=P["bw_max"], bw_min=P["bw_min"], gain=P["gain"],
                spectrum="onboard", iq_seconds=P["iq_seconds"], xtal=P["xtal"], chip=P["chip"])


class _JobDict(dict):
    """espflash reports progress into a module-level dict; this one forwards it to a Job."""
    def __init__(self, job):
        super().__init__(state="running"); self._job = job

    def _push(self):
        j = self._job
        if "pct" in self: j.pct = self["pct"]
        if "msg" in self: j.msg = self["msg"]
        if "log" in self: j.lines = list(self["log"] or [])[-12:]
        j.update()

    def __setitem__(self, k, v):
        super().__setitem__(k, v); self._push()

    def update(self, *a, **kw):
        super().update(*a, **kw); self._push()


class EspSdrDriver(Driver):
    name = "esp_sdr"
    title = "ESP-SDR board"
    id_prefix = "esp"

    def __init__(self):
        self._probed = {}            # key -> probe result, until the board is unplugged
        self._busy = set()           # keys with an identify / flash / reset running
        self.known = set()           # keys seen running ESP-SDR before (the supervisor fills this in)
        self._woken = {}             # key -> when a silent known board was last reset
        self._lock = threading.Lock()

    # ---- discovery ----
    def discover(self, owned=()):
        import espflash
        out, seen = [], set()
        for tty in usbutil.ttys():
            u = usbutil.usb_dir_of_tty(tty)
            if not u: continue
            I = usbutil.usb_info(u)
            if I["vid"] not in USB_KIND: continue
            dev = usbutil.dev_path(tty)
            key = (I["serial"] or f"{I['vid']}{I['pid']}-{I['path']}").replace(":", "").replace("/", "")[:40]
            seen.add(key)
            native = I["vid"] == "303a"
            c = Candidate(driver=self.name, key=key, address=dev, label="ESP32 board", usb=f"{I['vid']}:{I['pid']}",
                          info=dict(native=native, kind=USB_KIND[I["vid"]], product=I["product"], maker=I["maker"], serial=I["serial"]))
            c.info.update({k: v for k, v in espflash.DEVICES.get(key, {}).items() if k not in ("port",)})
            pr = self._probed.get(key)
            if dev in owned or key in owned:
                c.state = "ready"; pr = pr or {}
            elif key in self._busy:
                c.state = "busy"
            elif native and self._flash_locked():
                c.state = "busy"; c.summary = "being flashed by hand (flash lock)"
            elif pr is None and (native or dev in AUTO_PROBE or key in self.known or espflash.DEVICES.get(key, {}).get("chip")):
                if usbutil.open_elsewhere(dev):
                    c.state = "busy"; c.summary = "open in another program"
                else:
                    pr = self._probe(key, dev, native)
            if pr is not None and c.state != "busy":
                c.state = "ready" if pr.get("running") else ("needs_firmware" if c.info.get("chip") else "unidentified")
                if pr.get("info"): c.info["sdr_info"] = pr["info"]
            prof = self._profile_of(c)
            if prof:
                c.profile = prof; P = PROFILES[prof]; c.label = P["chip"]
            self._describe(c)
            out.append(c)
        for k in list(self._probed):                   # unplugged: probe again when it comes back; failed: again in a minute
            pr = self._probed[k]
            if k not in seen or (not pr.get("running") and time.time() - pr.get("ts", 0) > 60): self._probed.pop(k, None)
        return out

    def _flash_locked(self):
        try: return time.time() - os.path.getmtime(FLASH_LOCK) < 600
        except OSError: return False

    def _probe(self, key, dev, native=False):
        """Gentle SYNC/INFO first. A USB-serial port we've been told is ESP-SDR (AIRSCAN_ESP_PORTS) or have seen running it
        gets a second try the way the scanner connects: pulse EN to reset the board, then SYNC (a CH340 ESP32 can sit
        silent until it's reset). A failed probe is retried after a minute."""
        import espflash
        try: pr = espflash.probe_sdr(dev)
        except Exception as e: pr = dict(running=False, error=str(e))
        if not pr.get("running") and not native and (dev in AUTO_PROBE or key in self.known):
            try:
                from espsdr import ESPSDR
                d = ESPSDR(dev, baud=230400, run_baud=None)
                try: info = d.cmd("INFO")
                finally: d.close()
                if info: pr = dict(running=True, info=info, reset=True)
            except Exception as e:
                pr = dict(running=False, error=str(e))
        pr["ts"] = time.time()
        if not pr.get("running") and native and key in self.known and time.time() - self._woken.get(key, 0) > 300:
            # A C5 can sit silent after the Pi reboots (USB power stays on, so it never restarts). It's a board we know runs
            # ESP-SDR, so reset it instead of asking someone to press Identify. It re-enumerates: look again in 5 s.
            self._woken[key] = time.time(); log.warning("%s is a known receiver but doesn't answer: resetting it", dev)
            ok = self._watchdog_reset(dev)[0]
            if ok: pr["ts"] -= 55
        self._probed[key] = pr
        return pr

    def _profile_of(self, c):
        info = (c.info.get("sdr_info") or "").split()
        if info and info[0] in INFO_PROFILE: return INFO_PROFILE[info[0]]
        chip = c.info.get("chip")
        if chip in PROFILES: return chip
        if c.info.get("native") is False and c.state == "ready": return "esp32"
        return ""

    def _describe(self, c):
        I = c.info; chip = I.get("chip_name") or (PROFILES[c.profile]["chip"] if c.profile else None)
        c.summary = c.summary or {"ready": f"{chip or 'ESP32'} · ESP-SDR running",
                                  "needs_firmware": f"{chip} · " + ("ready to flash ESP-SDR" if I.get("firmware") else "no ESP-SDR build for this chip"),
                                  "unidentified": "new device · tap to identify", "busy": "busy…"}.get(c.state, c.state)
        lf = I.get("last_flash")
        if c.state != "ready" and lf and not lf.get("ok"): c.state, c.summary = "error", f"{chip} · flash incomplete, won't boot · flash again"
        c.details = [["Port", c.address], ["USB", f"{c.usb} · {I.get('kind')}"],
                     ["Product", " · ".join(x for x in (I.get("maker"), I.get("product")) if x) or "–"]]
        if I.get("chip"):
            c.details += [["Chip", (I.get("chip_name") or I["chip"]) + (f" · {I['role']}" if I.get("role") else "")],
                          ["MAC", I.get("mac") or "–"], ["Flash", I.get("flash_size") or "–"]]
        c.details.append(["ESP-SDR", I.get("sdr_info") or ("installed but not answering" if (lf or {}).get("ok") else
                                                           "incomplete (last flash stopped part-way)" if lf else "not checked" if c.state == "unidentified" else "not installed")])
        if lf: c.details.append(["Last flash", time.strftime("%H:%M", time.localtime(lf["at"])) + (" · OK" if lf["ok"] else " · FAILED: " + lf["msg"][:120])])

    def legacy_id(self, cand):
        return PROFILES.get(cand.profile, {}).get("legacy")

    def caps_hint(self, cand):
        return profile_caps(cand.profile) if cand.profile in PROFILES else None

    def find(self, key):
        """Look for one board by key without probing any other port."""
        for tty in usbutil.ttys():
            u = usbutil.usb_dir_of_tty(tty)
            if not u: continue
            I = usbutil.usb_info(u)
            if I["vid"] not in USB_KIND: continue
            k = (I["serial"] or f"{I['vid']}{I['pid']}-{I['path']}").replace(":", "").replace("/", "")[:40]
            if k == key:
                return Candidate(driver=self.name, key=k, address=usbutil.dev_path(tty), label="ESP32 board", state="ready",
                                 usb=f"{I['vid']}:{I['pid']}", info=dict(native=I["vid"] == "303a", kind=USB_KIND[I["vid"]],
                                                                          product=I["product"], serial=I["serial"]))
        return None

    # ---- identify / firmware ----
    def _espflash_dev(self, cand):
        vid, pid = (cand.usb.split(":") + [""])[:2]
        return dict(key=cand.key, port=cand.address, vid=vid, pid=pid, usb=cand.usb, in_use=False, scanner_port=False)

    def _run_espflash(self, fn, cand, job):
        import espflash
        with self._lock:
            self._busy.add(cand.key)
            old, espflash.JOB = espflash.JOB, _JobDict(job)
            try:
                with open(FLASH_LOCK, "w") as f: f.write(cand.key)
            except OSError:
                pass
            try:
                return fn(self._espflash_dev(cand))
            finally:
                espflash.JOB = old; self._busy.discard(cand.key); self._probed.pop(cand.key, None)
                try: os.remove(FLASH_LOCK)
                except OSError: pass

    def identify(self, cand, job):
        import espflash
        res = self._run_espflash(espflash._identify, cand, job)
        cand.info.update(res)
        if res.get("sdr"): self._probed[cand.key] = dict(running=True, info=res.get("sdr_info"))
        cand.profile = self._profile_of(cand)
        job.update(msg=f"{res['chip_name']}" + (" · ESP-SDR already on it" if res.get("sdr") else " · ready to flash" if res.get("firmware") else " · no ESP-SDR build for this chip"))
        return cand

    def firmware(self, cand):
        import espflash
        chip = cand.info.get("chip") or cand.profile
        fw = espflash.firmware_for(chip) if chip else None
        avail = None
        if fw:
            try: avail = open(os.path.join(fw, "VERSION")).readline().strip()
            except OSError: avail = chip
        return dict(managed=True, installed=cand.info.get("sdr_info"), available=avail, update=False,
                    chips=espflash.available_firmware())

    def flash(self, cand, job):
        import espflash
        if not cand.info.get("chip"): self.identify(cand, job)
        def go(d):
            espflash.DEVICES.setdefault(d["key"], {}).update({k: cand.info[k] for k in ("chip", "chip_name") if k in cand.info})
            return espflash._flash(d)
        res = self._run_espflash(go, cand, job)
        self._probed[cand.key] = dict(running=True, info=res.get("info"))
        job.update(pct=100, msg="ESP-SDR is running: " + (res.get("info") or ""))
        return res

    @staticmethod
    def _watchdog_reset(dev):
        """(ok, message). The safe reset for native USB: an RTS reset can leave a C5 in download mode."""
        try:
            r = subprocess.run([sys.executable, "-m", "esptool", "--no-stub", "--port", dev, "--before", "default-reset",
                                "--after", "watchdog-reset", "chip-id"], capture_output=True, text=True, timeout=40)
        except (OSError, subprocess.TimeoutExpired) as e: return False, f"reset failed: {e}"
        return r.returncode == 0, "watchdog reset" if r.returncode == 0 else "reset failed: " + ((r.stdout + r.stderr).strip().splitlines() or ["?"])[-1]

    def reset(self, cand, job, hard=False):
        """Native USB: esptool watchdog reset (an RTS reset can leave a C5 in download mode). Bridges: pulse EN through RTS.
        hard: re-enumerate the USB device."""
        if hard:
            d = usbutil.usb_dir_of_tty(cand.address)
            if not d: raise DeviceGone("not on USB")
            I = usbutil.usb_info(d); return usbutil.usb_reset(I["busnum"], I["devnum"])
        self._busy.add(cand.key)
        try:
            if cand.info.get("native"):
                msg = self._watchdog_reset(cand.address)[1]
            else:
                import serial
                s = serial.Serial(cand.address, 115200); s.dtr = False; s.rts = True; time.sleep(0.2); s.rts = False; s.close()
                msg = "EN pulsed"
            job.update(msg=msg)
            return msg
        finally:
            self._busy.discard(cand.key); self._probed.pop(cand.key, None)

    def actions(self, cand, running):
        a = []
        if cand.state in ("unidentified", "needs_firmware", "error", "ready") and not running:
            a.append(dict(id="identify", label="Identify" if not cand.info.get("chip") else "Check again"))
        if cand.info.get("chip") and cand.info.get("firmware") is not False and self.firmware(cand)["available"]:
            a.append(dict(id="flash", label="Re-flash ESP-SDR" if cand.state == "ready" else "Flash ESP-SDR",
                          confirm="Re-install ESP-SDR on this board?" if cand.state == "ready" else "Erase this board and install ESP-SDR?"))
        if cand.state == "ready":
            a.append(dict(id="reset", label="Reset board"))
        return a

    def settings(self, cand):
        return _settings_schema(cand.profile)

    # ---- open ----
    def open(self, cand, settings):
        return EspSdrReceiver(cand, settings)


class EspSdrReceiver(Receiver):
    def __init__(self, cand, settings):
        super().__init__()
        from espsdr import ESPSDR
        self.cand = cand
        if not os.path.exists(cand.address): raise DeviceGone(f"{cand.address} is gone")
        native = cand.info.get("native")
        try:
            self.d = ESPSDR(cand.address, baud=2000000 if native else PROFILES.get(cand.profile or "esp32", PROFILES["esp32"])["baud"], run_baud=None)
        except RuntimeError as e:
            raise NotAnswering(str(e))
        except OSError as e:
            raise DeviceGone(str(e)) if not os.path.exists(cand.address) else NotAnswering(str(e))
        self._bw = self._freq = self._gain = None
        self.info = self.d.cmd("INFO")
        word = (self.info.split() or [""])[0]                 # ESP-SDR names its chip: "C5SDR 1.2 ..." / "ESP32SDR ..."
        self.profile = INFO_PROFILE.get(word) or cand.profile or ("esp32c5" if native else "esp32")
        cand.profile = self.profile; P = self.P = PROFILES[self.profile]
        try: self.fw_caps = set(self.d.cmd("CAPS").split()[1:])
        except Exception: self.fw_caps = set()
        self.gain = int(settings.get("gain", P["gain"][2]))
        self.set_gain(self.gain, force=True)
        self.gain_max = None
        try: self.gain_max = int(self.d.cmd("GAIN?").split()[4])        # "GAIN MANUAL <code> 0 <max> <hw>"
        except Exception: pass
        self.set_bandwidth(P["bw_max"])
        feats = set()
        if {"SURVEY", "CAPSNIFF"} <= self.fw_caps: feats |= {"wifi_survey", "capsniff"}
        if "ZSURVEY" in self.fw_caps: feats.add("z154_survey")
        if "REC" in self.fw_caps: feats.add("gapfree")
        if "REC4" in self.fw_caps: feats.add("gapfree4")
        if "RECHOP" in self.fw_caps: feats.add("gapfree_hop")
        if "REC1M" in self.fw_caps: feats.add("gapfree_slow")
        self.caps = Caps(ranges=P["ranges"], rates=P["rates"], bw_max=P["bw_max"], bw_min=P["bw_min"],
                         gain=(P["gain"][0], self.gain_max or P["gain"][1], P["gain"][2]), spectrum="onboard",
                         max_iq=16380, iq_seconds=P["iq_seconds"], xtal=P["xtal"], features=feats, chip=P["chip"], rec_rates=REC_SLOW if "gapfree_slow" in feats else {})
        try: self.transport = self.d.cmd("TRANSPORT?")
        except Exception: self.transport = ""
        if "SPI" in self.fw_caps:                              # wired for recordings? (docs/esp32-spi.md)
            import spilink
            try: self.d.spi = spilink.find(self.d, lambda m: print(f"{cand.address}: recordings use {m}", flush=True))
            except Exception as e:
                print(f"{cand.address}: SPI not used: {e}", flush=True)
                try: self.d.sync()
                except Exception: pass
        elif "CAPSPI" in self.fw_caps:                         # an original ESP32: captures, which take 1.4 s over its serial chip
            import spilink
            try: self.d.spi = spilink.find(self.d, lambda m: print(f"{cand.address}: captures use {m}", flush=True), spilink.Snapshots, spilink.PIO, (256, 1024))
            except Exception as e:
                print(f"{cand.address}: SPI not used: {e}", flush=True)
                try: self.d.sync()
                except Exception: pass
            if self.d.spi: self.caps.iq_seconds = 0.08
        self.modem = EspModem(self) if "wifi_survey" in feats else None

    # -- control --
    def _cmd(self, line):
        try: return self.d.cmd(line)
        except Exception as e:
            if not os.path.exists(self.cand.address): raise DeviceGone(str(e))
            raise

    def set_bandwidth(self, mhz):
        """Only when it changes: each change makes ESP-SDR recalibrate."""
        v = int(round(mhz))
        if self._bw != v: self._cmd(f"BANDWIDTH {v}"); self._bw = v

    def tune(self, mhz):
        v = int(round(mhz))                       # FREQ takes whole MHz
        self._cmd(f"FREQ {v}"); self._freq = v
        return v

    def set_gain(self, g, force=False):
        g = int(g)
        if force or g != self._gain: self._cmd(f"GAIN MANUAL {g}"); self._gain = g

    def configure(self, settings):
        notes = []
        self.settings.update(settings)
        if "gain" in settings:
            g = int(settings["gain"])
            if self.gain_max is not None: g = min(g, self.gain_max)
            if g != self.gain:
                notes.append(f"{self.P['chip']} gain {self.gain} → {g} (its levels shift)")
                self.gain = g; self.set_gain(g)
        if self.modem: self.modem.configure(self.settings)
        return notes

    def after_modem(self):
        """The firmware redid its own receive calibration: re-send our settings."""
        self._bw = self._freq = None; self.set_gain(self.gain, force=True)

    # -- measurement --
    def spectrum(self, fc, ms, bw=None, rate=None, bins=None, dc_khz=None, res=None):
        from espsdr import spec_run
        rate = 0 if rate is None else rate; bins = bins or 256
        self.set_bandwidth(bw or self.P["bw_max"])
        lo = self.tune(fc)
        out = []
        nff = 0
        for det in (0, 1):
            try: _, _, fr, end = spec_run(self.d, int(ms), rate, bins, det)
            except Exception as e:
                if not os.path.exists(self.cand.address): raise DeviceGone(str(e))
                raise
            if not fr: raise RuntimeError(f"no {'mean' if det == 0 else 'max'} frames at {lo} MHz: {end}")
            nff += sum(f[0] for f in fr)
            out.append(hostdsp.db_mean([f[3] for f in fr]) if det == 0 else np.max([f[3] for f in fr], axis=0))
        fs = self.P["rates"].get(rate, 80e6)
        ax = lo + (np.arange(bins) - bins // 2) * (fs / 1e6 / bins)
        k = 1 if not dc_khz else max(1, int(dc_khz / 1e3 / (fs / 1e6 / bins)))
        return ax, hostdsp.patch_dc(out[0], k), hostdsp.patch_dc(out[1], k), nff

    def capture_iq(self, fc, rate, n=None, bw=None):
        n = n or 16380
        if bw: self.set_bandwidth(bw)
        if fc is not None and int(round(fc)) != self._freq: self.tune(fc)
        for attempt in range(3):
            try:
                x = self.d.cap16(n, rate)[0]
                raw = np.stack([np.round(x.real), np.round(-x.imag)], 1).astype(np.int16)
                return x.astype(np.complex64), self.P["rates"][rate], raw
            except Exception:
                if not os.path.exists(self.cand.address): raise DeviceGone("gone during capture")
                if not self.d.spi: self.caps.iq_seconds = self.P["iq_seconds"]      # back on the serial port, if it was SPI
                time.sleep(0.2)
                try: self.d.sync()
                except Exception: pass
        return None, self.P["rates"][rate], None

    def record(self, rate, seconds, squelch_db=6, keep_going=None, max_samples=16_000_000, bits=8, burst_us=0, on_frame=None, hop=None):
        """The board drops the silence itself (REC, ESP-SDR docs/recorder.md): whatever is left has to fit through USB, about
        1 MB/s, or through SPI where that is wired, with its 8 MB of memory taking up the peaks."""
        from espsdr import rec_run
        slow = REC_SLOW.get(rate) if "gapfree_slow" in getattr(getattr(self, "caps", None), "features", ()) else None
        if rate not in REC_RATES and not slow: raise ValueError("can't record without gaps at that rate: 20 million samples a second at most")
        if burst_us and "gapfree4" not in self.caps.features: raise ValueError("cutting bursts short needs the current ESP32-C5 firmware")
        if hop and "gapfree_hop" not in self.caps.features: raise ValueError("recording on two frequencies in turn needs the current ESP32-C5 firmware")
        if bits == 4 and ("gapfree4" not in self.caps.features or (slow or self.P["rates"][rate]) > 8e6): raise ValueError("4-bit samples need the current ESP32-C5 firmware and at most 8 million samples a second")
        frames = []; st = dict(n=0, asked=time.monotonic(), ended="", full=None)
        def take(fr):
            if not on_frame and st["full"] is None and fr[3] > max(20000, 0.01 * fr[0]): st["full"] = frames[-1][0] + len(frames[-1][1]) if frames else 0
            if on_frame: on_frame(fr[0], fr[1], fr[3], *([fr[2] >> 1 & 1] if hop else []))
            else: frames.append(fr[:2])
            st["n"] += len(fr[1]); now = time.monotonic()
            if st["n"] >= max_samples and not on_frame: st["ended"] = "size limit"
            elif keep_going and now - st["asked"] >= 0.5:
                st["asked"] = now
                if not keep_going(): st["ended"] = "stopped"
            return not st["ended"]
        # sending over SPI on unshielded wires raises the noise at 2.4 GHz by 4-6 dB: the squelch stays open, and the board's memory fills with silence
        usb = (getattr(self, "_freq", None) or 5000) < SPI_FROM_MHZ and not getattr(self, "settings", {}).get("spi_24")
        t0 = time.time(); spi = None if usb else getattr(self.d, "spi", None)
        def usb_only():
            if spi: spi.close(); self.d.spi = None
        ms = 0 if on_frame and seconds > 3600 else max(1, int(seconds * 1000))      # the board takes an hour at most; 0 goes on until it's stopped
        try: _, _, end = rec_run(self.d, ms, rate, squelch_db, on_frame=take, stall=seconds + 8, raw=True, bits=bits, burst_us=burst_us,
                                 on_quiet=keep_going, usb=usb, **(dict(hop=hop) if hop else {}))
        except Exception as e:
            usb_only()                                          # whatever went wrong: the next one takes the way that is always there
            if not os.path.exists(self.cand.address): raise DeviceGone(str(e))
            try: time.sleep(0.5); self.d.sync()
            except Exception: pass
            raise
        if spi and (end["status"] == "host" or (end["bad_blocks"] or end["bad_frames"]) and not spi.slower()): usb_only()      # "host": the board's blocks weren't fetched
        if end["status"] != "ok" and not frames and not st["n"]: raise RuntimeError(f"the board stopped recording ({end['status']} {end['detail']})")
        fs = slow or self.P["rates"][rate]
        lost = end["lost"] + max(0, end["kept"] - st["n"])          # what the board couldn't store, and what didn't arrive whole
        return frames, dict(fs=fs, ts=t0, samples=end["samples"], lost=lost, kept=st["n"], full_from=st["full"], squelch_db=squelch_db, bits=bits,
                            ended=st["ended"] or ("" if end["status"] == "ok" else f"board: {end['status']}"))

    # -- planning: the hand-tuned sweeps --
    def plan(self, band_key, band):
        return esp_plan(self.profile, band_key, band, self.caps)

    def iq_plan(self, lo, hi):
        """Narrow selections sit beside the LO, so its DC spur stays out of them. The analog filter can't go below
        ~12 MHz, so slower rates would alias neighbours in: never below 16 MS/s."""
        rates = sorted(self.caps.rates.items(), key=lambda kv: kv[1])
        span = hi - lo; c = (lo + hi) / 2
        fc = round(c - span / 2 - 1) if span <= 6 else round(c)
        need = max(2 * max(abs(hi - fc), abs(lo - fc)) * 1e6 * 1.15, 16e6)
        code, fs = next(((k, v) for k, v in rates if v >= need), rates[-1])
        bw = int(min(self.P["bw_max"], max(12, np.ceil(fs / 1e6 * 0.9))))
        return fc, code, fs, bw

    def focus_plan(self, lo, hi):
        span = hi - lo; bwmax = self.P["bw_max"]
        if self.profile == "esp32":
            if span <= 10:   rate, bins, bw, step_lo = 6, 1024, 12, None          # 15.6 kHz bins
            elif span <= 30: rate, bins, bw, step_lo = 1, 1024, min(67, int(span + 6)), None
            else:            rate, bins, bw, step_lo = 0, 512, 60, 50.0
        else:                                                                    # C5: 11-48 MHz filter
            if span <= 8:    rate, bins, bw, step_lo = 3, 1024, 11, None          # 9.8 kHz bins
            elif span <= 30: rate, bins, bw, step_lo = 1, 1024, min(bwmax, max(11, int(span + 6))), None
            else:            rate, bins, bw, step_lo = 0, 512, bwmax, 40.0
        los = [lo + step_lo * (k + 0.5) for k in range(int(np.ceil(span / step_lo)))] if step_lo else [(lo + hi) / 2]
        los = [int(round(x)) for x in los]
        df = self.P["rates"][rate] / 1e6 / bins
        return dict(lo=lo, hi=hi, rate=rate, bins=bins, bw=bw, los=los, step=df, freq=np.arange(lo, hi + df / 2, df))

    # -- extras --
    def jobs(self):
        return [self.modem.step] if self.modem else []

    def tasks(self, bands):
        return self.modem.tasks(bands) if self.modem else []

    def status(self):
        rows = [["Port", self.cand.address], ["Firmware", self.info or "–"],
                ["Gain", f"{self.gain} (manual, max {self.gain_max if self.gain_max is not None else '?'})"],
                ["Receives", self.P["receives"]]]
        if self.transport: rows.append(["Link", self.transport + (f" + {self.d.spi}" if self.d.spi else "")])
        return rows

    def close(self):
        try: self.d.close()
        except Exception: pass


# ---- the ESP32-C5 modem layer: the chip's own Wi-Fi and 802.15.4 receivers, time-shared with the sweeps ----
MODEM_DEFAULTS = dict(survey_every_s=120, survey_ms=250, label_caps=8, label_every=2, zsurvey_every_s=300, zsurvey_ms=400,
                      zsurvey_focus_ms=2000, near_every_s=60, near_s=2)
MODEM_LIMITS = dict(survey_every_s=(0, 3600), survey_ms=(50, 2000), label_caps=(0, 30), label_every=(1, 50),
                    zsurvey_every_s=(0, 3600), zsurvey_ms=(20, 3000), zsurvey_focus_ms=(0, 5000), near_every_s=(0, 3600), near_s=(1, 5))


def _jsonable(o):
    if isinstance(o, np.integer): return int(o)
    if isinstance(o, np.floating): return float(o)
    if isinstance(o, np.bool_): return bool(o)
    if isinstance(o, (bytes, bytearray)): return o.hex()
    return str(o)


def _label_store(run, device, db_path):
    """Runs in the decoder process: match bursts to decoded frames and store the result."""
    import modem
    t0 = time.time()
    try: res = modem.label_bursts(run)
    except Exception as e: res = {"error": f"labelling failed: {e}"}
    res.update(decode_s=round(time.time() - t0, 2), device=device)
    res.pop("bursts_detail", None)
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.execute("INSERT OR REPLACE INTO modem_label VALUES (?,?,?,?)", (run["ts"], run["channel"], json.dumps(res, default=_jsonable), device)); c.commit()
    finally:
        c.close()


def _near_store(stretches, ref, fs, fc, ts, seconds, lost, device, db_path):
    """Runs in the decoder process: read a 2.4 GHz recording for Bluetooth and 802.15.4 and add it to the devices nearby."""
    import air24, iqrec, nearby
    t0 = time.time(); S = iqrec.merge(stretches); r = iqrec.cplx(ref); dc = complex(r.mean()); D = iqrec.dc_of(S, dc)
    c = sqlite3.connect(db_path, timeout=30)
    try:
        nearby.table(c); chans = [f for f in range(2402, 2481) if abs(f - fc) <= fs / 2e6 - 0.6]
        F = air24.scan(((at, iqrec.cplx(iq) - D[i]) for i, (at, iq) in enumerate(S)), fs, fc, air24.noise_of(r - dc, fs, fc, chans), nearby.known_links(c, ts))
        nearby.store_recording(c, air24.summarise(F, seconds), ts, device, fc, seconds, lost, round(time.time() - t0, 2))
    finally:
        c.close()


class EspModem:
    """SURVEY (Wi-Fi), ZSURVEY (802.15.4) and labelled CAPSNIFF runs. Results go to modem_survey / modem_zsurvey /
    modem_label, which web.py uses to confirm detections ("radio ✓") and list networks."""
    def __init__(self, rx):
        self.rx = rx; self.cfg = dict(MODEM_DEFAULTS)
        self.state = dict(last_survey=float("-inf"), last_zsurvey=float("-inf"),   # monotonic clock
                           busy=[], label_i=0, n=0, zrot=0, last_near=float("-inf"), near_i=0, near_gap=0)

    def configure(self, settings):
        for k, (lo, hi) in MODEM_LIMITS.items():
            if k in settings:
                try: self.cfg[k] = min(max(int(settings[k]), lo), hi)
                except (TypeError, ValueError): pass

    def tasks(self, bands):
        """The surveys and the 2.4 GHz recordings, for time shares."""
        if not ({"wifi", "wifi5"} & set(bands)): return []
        C, F = self.cfg, self.rx.caps.features
        out = [dict(id="survey", title="Wi-Fi survey", about="Network names, clients and signal strength, channel by channel", run=self.survey, turn_s=36 * C["survey_ms"] / 1000 + 1, every_s=C["survey_every_s"])]
        if "z154_survey" in F: out.append(dict(id="zsurvey", title="Zigbee and Thread survey", about="Networks and devices on channels 11 to 26", run=self.zsurvey,
                                               turn_s=(16 * C["zsurvey_ms"] + 4 * C["zsurvey_focus_ms"]) / 1000, every_s=C["zsurvey_every_s"]))
        if "gapfree4" in F: out.append(dict(id="near", title="Bluetooth and Zigbee listening", about="Short recordings that show who talks to whom", run=self.near, turn_s=C["near_s"] + 0.5,
                                            every_s=C["near_every_s"], ready=lambda ctx: ctx.pending() < 2 and not ctx.wanted()))
        return out

    def step(self, ctx):
        """One modem job if one is due. Returns (tag, replaces_raw) or None."""
        if not ({"wifi", "wifi5"} & set(ctx.bands)): return None
        S, C = self.state, self.cfg
        S["n"] += 1
        if ctx.scheduled: return ("label", True) if C["label_caps"] and S["n"] % C["label_every"] == 0 and self.label(ctx) else None
        if C["survey_every_s"] and time.monotonic() - S["last_survey"] >= C["survey_every_s"]:
            self.survey(ctx); return ("survey", False)
        if ("z154_survey" in self.rx.caps.features and C["zsurvey_every_s"]
                and time.monotonic() - S["last_zsurvey"] >= C["zsurvey_every_s"]):
            self.zsurvey(ctx); return ("zsurvey", False)
        if ("gapfree4" in self.rx.caps.features and C["near_every_s"] and time.monotonic() - S["last_near"] >= max(C["near_every_s"], S["near_gap"])
                and ctx.pending() < 2 and not ctx.wanted()):
            self.near(ctx); return ("near", False)
        if C["label_caps"] and S["n"] % C["label_every"] == 0 and self.label(ctx):
            return ("label", True)                 # a labelled run replaces that cycle's plain raw captures
        return None

    def survey(self, ctx):
        import modem
        t0 = time.time()
        try: res = modem.survey(self.rx.d, self.cfg["survey_ms"])
        finally: self.rx.after_modem()
        ts = time.time()
        ctx.db.executemany("INSERT OR REPLACE INTO modem_survey VALUES (?,?,?,?,?)",
                           [(c.get("ts", ts), c["channel"], c.get("dwell_ms", 0), json.dumps(c), ctx.device) for c in res])
        ctx.db.commit()
        busy = sorted((c for c in res if c.get("totals")), key=lambda c: -c["totals"]["frames"])
        self.state["busy"] = [c["channel"] for c in busy if c["totals"]["frames"] >= 20][:8]
        self.state["last_survey"] = time.monotonic()
        ctx.log.info("survey: %d channels, %d networks heard, %.1f s; busiest %s", len(res),
                     sum(len(c.get("bss", [])) for c in res), ts - t0, self.state["busy"][:5])

    def zsurvey(self, ctx):
        import modem
        t0 = time.time()
        try:
            res = modem.zsurvey(self.rx.d, self.cfg["zsurvey_ms"])
            # Zigbee / Thread traffic is sparse: linger on the channels where frames were heard in the last 6 h
            heard = {c["channel"]: c.get("n", 0) for c in res}
            for ch, n in ctx.db.execute("SELECT channel, sum(json_extract(result, '$.n')) FROM modem_zsurvey WHERE ts > ? GROUP BY channel", (t0 - 6 * 3600,)):
                heard[ch] = heard.get(ch, 0) + (n or 0)
            focus = [ch for ch, n in sorted(heard.items(), key=lambda kv: -kv[1]) if n][:3]
            rot = 11 + self.state["zrot"] % 16; self.state["zrot"] += 1      # plus one rotating channel, to find quiet PANs
            if rot not in focus: focus.append(rot)
            if focus and self.cfg["zsurvey_focus_ms"]:
                res += modem.zsurvey(self.rx.d, self.cfg["zsurvey_focus_ms"], focus)
        finally:
            self.rx.after_modem()
        ts = time.time()
        ctx.db.executemany("INSERT OR REPLACE INTO modem_zsurvey VALUES (?,?,?,?)", [(c.get("ts", ts), c["channel"], json.dumps(c), ctx.device) for c in res])
        ctx.db.commit()
        import nearby
        nearby.store(ctx.db, nearby.from_zsurvey(res), ts, "radio")
        self.state["last_zsurvey"] = time.monotonic()
        ctx.log.info("802.15.4 survey: %d channels, %d frames, %.1f s; busiest %s", len(res), sum(c.get("n", 0) for c in res), ts - t0,
                     sorted(((c.get("n", 0), c["channel"]) for c in res), reverse=True)[:3])

    def near(self, ctx):
        """Two seconds of 8 MHz around the Bluetooth advertising channels, or now and then another part of the band."""
        import air24, nearby
        S, rx = self.state, self.rx; S["last_near"] = time.monotonic(); S["near_gap"] = nearby.gap(ctx.db, self.cfg["near_every_s"]); fc = air24.next_window(S["near_i"]); S["near_i"] += 1
        code = next(k for k, v in rx.P["rates"].items() if v == 8e6)
        try:
            rx.set_bandwidth(rx.P["bw_min"]); rx.tune(fc)
            ref, _ = rx.record(code, 0.02, 0, bits=4)
            if not ref: return
            fr, info = rx.record(code, self.cfg["near_s"], 6, lambda: not ctx.wanted(), bits=4)
        finally: rx.set_bandwidth(rx.P["bw_max"])
        ctx.submit(_near_store, fr, np.concatenate([x for _, x in ref]), info["fs"], fc, info["ts"], info["samples"] / info["fs"], info["lost"], ctx.device, ctx.db_path)

    def label(self, ctx):
        import modem
        mine = ctx.bands
        busy = [c for c in self.state["busy"] if ("wifi5" in mine and c > 14) or ("wifi" in mine and c <= 14)] or self.state["busy"]
        if not busy or ctx.pending() >= 3: return False
        ch = busy[self.state["label_i"] % len(busy)]; self.state["label_i"] += 1
        try: run = modem.capsniff(self.rx.d, ch, self.cfg["label_caps"], 2)
        finally: self.rx.after_modem()
        ctx.submit(_label_store, run, ctx.device, ctx.db_path)
        return True


DRIVERS = [EspSdrDriver]
