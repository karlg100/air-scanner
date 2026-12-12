#!/usr/bin/env python3
"""air-scanner capture service: one process per receiver (AIRSCAN_DEVICE=sdr24 for the CH340 ESP32, sdr5 for the
ESP32-C5 on native USB).

Each cycle it sweeps the bands assigned to its receiver (meta["band_assign"], see bands.py) with ESP-SDR's on-chip FFT,
or only the focus range when focus mode is on, and stores mean + peak-hold spectra and per-channel metrics in SQLite.
Between sweeps it takes raw I/Q captures for the packet decoders (analysed in a low-priority worker process). On the
C5 it also runs the modem layer: Wi-Fi SURVEY, 802.15.4 ZSURVEY and labelled CAPSNIFF captures, and any
"Capture I/Q" dwell requested from the web page. It also tracks the Pi's own Wi-Fi link and recovers a receiver
that drops off USB.

Levels are relative dB at a fixed manual gain, so they are comparable over time. web.py converts C5-swept bands to
approximate dBm. See docs/architecture.md.
"""
import os, sys, time, json, sqlite3, signal, logging, subprocess
import numpy as np
from espsdr import ESPSDR, spec_run, is_native_usb
import rawiq
import bands as BD

# One scanner process per receiver: AIRSCAN_DEVICE=sdr24 (the CH340 ESP32, default) or sdr5 (the ESP32-C5 on native USB).
DEVICE   = os.environ.get("AIRSCAN_DEVICE", "sdr24")
RX       = BD.RECEIVERS[DEVICE]
PORT     = os.environ.get("AIRSCAN_PORT", "/dev/ttyUSB0" if DEVICE == "sdr24" else "")
BAUD     = int(os.environ.get("AIRSCAN_BAUD", "230400"))
GAIN     = int(os.environ.get("AIRSCAN_GAIN", "60" if DEVICE == "sdr24" else "65"))
DWELL_MS = int(os.environ.get("AIRSCAN_DWELL_MS", "400" if DEVICE == "sdr24" else "250"))
MK = lambda k: k if DEVICE == "sdr24" else f"{DEVICE}_{k}"         # meta key for this receiver's settings
FLASH_LOCK = "/tmp/airscan-flash.lock"                              # espflash.py holds this while flashing a board

def find_port():
    """sdr24: the fixed CH340 port. Others: the first Espressif native-USB port (ttyACM*) not being flashed."""
    if DEVICE == "sdr24" or os.environ.get("AIRSCAN_PORT"): return PORT
    try:
        if time.time() - os.path.getmtime(FLASH_LOCK) < 600: return ""
    except OSError:
        pass
    for t in sorted(os.listdir("/sys/class/tty")):
        if t.startswith("ttyACM") and is_native_usb("/dev/" + t): return "/dev/" + t
    return ""
DB_PATH  = os.environ.get("AIRSCAN_DB", os.path.expanduser("~/air-scanner/data/airscan.db"))
KEEP_DAYS = float(os.environ.get("AIRSCAN_KEEP_DAYS", "14"))

BINS, RATE = 256, 80e6
STEP = RATE / 1e6 / BINS                 # 0.3125 MHz per bin
# LOs sit in the gaps between channels 1/6/11 so the DC bin never lands in a channel centre.
LOS = (2425, 2450)
SPLIT = 2437.5                           # below: use LO 2425; at/above: LO 2450
F_LO, F_HI = 2398.0, 2486.0
FREQ = np.arange(F_LO, F_HI + STEP / 2, STEP)
CHANNELS = {ch: 2407 + 5 * ch for ch in range(1, 14)}

# Extra bands, swept every EXTRA_EVERY Wi-Fi sweeps. Measured ESP32 reception: 1850-2850 MHz.
EXTRA_EVERY = int(os.environ.get("AIRSCAN_EXTRA_EVERY", "5"))
EXTRA_DWELL_MS = int(os.environ.get("AIRSCAN_EXTRA_DWELL_MS", "300"))
EXTRA_BANDS = {
    "dect": dict(label="DECT cordless phones", los=(1905,), f_lo=1876.0, f_hi=1934.0, bw=60,
                 regions={101: ("EU DECT", 1881, 1899), 102: ("US DECT 6.0", 1921, 1929)}),
    "n41":  dict(label="Cellular band 41 (2.5 GHz LTE/5G)", los=(2521, 2571, 2621, 2671), f_lo=2496.0, f_hi=2696.0, bw=50,
                 regions={141: ("Cell n41", 2500, 2690)}),
}
for _b in EXTRA_BANDS.values():
    _b["freq"] = np.arange(_b["f_lo"], _b["f_hi"] + STEP / 2, STEP)
XTAL_MHZ = 40.0
REPORT_CH = tuple(range(1, 14))   # 12-13: EU / rest of world

log = logging.getLogger("airscan")

_BW = {"v": None}
def set_bw(d, v):
    """Set the analog filter width only when it changes (each change triggers an ESP32 recalibration)."""
    if _BW["v"] != v:
        d.cmd(f"BANDWIDTH {v}"); _BW["v"] = v

# ---- the Pi's own Wi-Fi link (it is a transmitter right next to the receiver) ----
LINK_POLL_S = 10
_AP_NAMES = {}
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ap_names.json")) as f:
        _AP_NAMES = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
except Exception:
    pass

def ap_name(bssid):
    if not bssid:
        return None
    o = bssid.lower().split(":")
    return _AP_NAMES.get(":".join(o[1:5])) if len(o) == 6 else None

def read_link(iface="wlan0"):
    """State of the Pi's Wi-Fi: dict(state='connected'|'disconnected'|'off', freq, channel, bssid, ap, signal)."""
    try:
        rf = subprocess.run(["/usr/sbin/rfkill", "list", "wifi"], capture_output=True, text=True, timeout=5).stdout
        if "Soft blocked: yes" in rf or "Hard blocked: yes" in rf:
            return dict(state="off", freq=None, channel=None, bssid=None, ap=None, signal=None)
        out = subprocess.run(["/usr/sbin/iw", "dev", iface, "link"], capture_output=True, text=True, timeout=5).stdout
    except Exception as e:
        return dict(state="unknown", freq=None, channel=None, bssid=None, ap=None, signal=None, error=str(e))
    if not out.startswith("Connected to"):
        return dict(state="disconnected", freq=None, channel=None, bssid=None, ap=None, signal=None)
    bssid = out.split()[2]
    freq = sig = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("freq:"):
            freq = float(line.split()[1])
        elif line.startswith("signal:"):
            sig = float(line.split()[1])
    ch = None
    if freq:
        ch = 14 if abs(freq - 2484) < 1 else int(round((freq - 2407) / 5)) if freq < 3000 else int(round((freq - 5000) / 5))
    return dict(state="connected", freq=freq, channel=ch, bssid=bssid, ap=ap_name(bssid), signal=sig)

_last_link = {"key": None, "t": 0}
def poll_link(db, force=False):
    now = time.time()
    if not force and now - _last_link["t"] < LINK_POLL_S:
        return
    _last_link["t"] = now
    L = read_link(); L["ts"] = now
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("pi_link_now", json.dumps(L)))
    key = (L["state"], L["bssid"], L["freq"])
    if key != _last_link["key"]:
        prev = db.execute("SELECT state, bssid, freq FROM pi_link ORDER BY ts DESC LIMIT 1").fetchone()
        if prev is None or tuple(prev) != key:
            db.execute("INSERT OR REPLACE INTO pi_link VALUES (?,?,?,?,?,?,?)",
                       (now, L["state"], L["freq"], L["channel"], L["bssid"], L["ap"], L["signal"]))
            log.info("pi link: %s ch %s %s %s dBm", L["state"], L["channel"], L["ap"] or L["bssid"], L["signal"])
        _last_link["key"] = key
    db.commit()

def lo_axis(lo):
    return lo + (np.arange(BINS) - BINS // 2) * STEP

def patch_dc(p):
    """ESP-SDR's DC tracker notches the LO bin; interpolate across it."""
    c = BINS // 2
    p = p.copy()
    p[c - 1:c + 2] = np.linspace(p[c - 2], p[c + 2], 5)[1:4]
    return p

def db_mean(frames_db):
    lin = 10 ** (np.asarray(frames_db) / 10)
    return 10 * np.log10(lin.mean(0))

def stitch(per_lo):
    out = np.empty_like(FREQ)
    for lo, spec in per_lo.items():
        ax = lo_axis(lo)
        sel = (FREQ < SPLIT) if lo == LOS[0] else (FREQ >= SPLIT)
        out[sel] = np.interp(FREQ[sel], ax, spec)
    return out

def patch_spurs(p, lo, ax=None, width=0.35):
    """Interpolate over ESP32 self-generated spurs: the LO itself and crystal harmonics (n x 40 MHz)."""
    ax = lo_axis(lo) if ax is None else ax; p = p.copy()
    bad = np.abs(ax - lo) <= width
    h = np.round(ax / RX["xtal"]) * RX["xtal"]
    bad |= np.abs(ax - h) <= width
    good = ~bad
    p[bad] = np.interp(ax[bad], ax[good], p[good])
    return p

def stitch_nearest(freq, los, per_lo):
    """Each output bin comes from the closest LO (so seams sit midway between LOs)."""
    los = np.array(los); pick = np.abs(freq[:, None] - los[None, :]).argmin(1)
    out = np.empty_like(freq)
    for k, lo in enumerate(los):
        sel = pick == k
        out[sel] = np.interp(freq[sel], lo_axis(lo), per_lo[lo])
    return out

def sweep_band(d, band):
    """Sweep one band with this receiver's plan (bands.plan). Returns (mean_dB, max_dB, ffts) on the band's grid."""
    P = BD.plan(DEVICE, band); freq = BD.BANDS[band]["freq"]
    set_bw(d, P["bw"])
    means, maxes, nffts = {}, {}, 0
    dwell = DWELL_MS if band in ("wifi", "wifi5") else EXTRA_DWELL_MS
    for lo in P["los"]:
        d.cmd(f"FREQ {lo}")
        for det, store in ((0, means), (1, maxes)):
            _, _, fr, end = spec_run(d, dwell, 0, BINS, det)
            if not fr: raise RuntimeError(f"{band}: no frames at {lo} MHz: {end}")
            nffts += sum(f[0] for f in fr)
            v = db_mean([f[3] for f in fr]) if det == 0 else np.max([f[3] for f in fr], axis=0)
            v = patch_dc(v)
            store[lo] = patch_spurs(v, lo) if P["spurs"] else v
    if P["join"] == "split":
        out = []
        for per in (means, maxes):
            o = np.empty_like(freq)
            for k, lo in enumerate(P["los"]):
                sel = (freq < P["split"]) if k == 0 else (freq >= P["split"])
                o[sel] = np.interp(freq[sel], lo_axis(lo), per[lo])
            out.append(o)
        m, x = out
    else:
        m, x = stitch_nearest(freq, P["los"], means), stitch_nearest(freq, P["los"], maxes)
    cov = P.get("cover")
    if cov:                                   # parts of the band this receiver can't hear: flat at its floor
        out_of = (freq < cov[0]) | (freq > cov[1])
        if out_of.any():
            fl = float(np.percentile(m[~out_of], 5)); m[out_of] = fl; x[out_of] = fl
    return m, x, nffts

def store_band(db, band, ts, m, x, nffts=0):
    if band == "wifi":
        db.execute("INSERT OR REPLACE INTO sweeps VALUES (?,?,?,?)",
                   (ts, m.astype(np.float16).tobytes(), x.astype(np.float16).tobytes(), nffts))
        db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)", [(ts, *r) for r in channel_metrics(m, x)])
    else:
        B = BD.BANDS[band]
        db.execute("INSERT OR REPLACE INTO band_sweeps VALUES (?,?,?,?)",
                   (band, ts, m.astype(np.float16).tobytes(), x.astype(np.float16).tobytes()))
        db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)",
                       [(ts, *r) for r in region_metrics(B["freq"], B["regions"], m, x)])
    db.commit()

def sweep_extra(d, band):
    b = EXTRA_BANDS[band]
    set_bw(d, b['bw'])
    means, maxes = {}, {}
    try:
        for lo in b["los"]:
            d.cmd(f"FREQ {lo}")
            fr = spec_run(d, EXTRA_DWELL_MS, 0, BINS, 0)[2]
            means[lo] = patch_spurs(db_mean([f[3] for f in fr]), lo)
            fr = spec_run(d, EXTRA_DWELL_MS, 0, BINS, 1)[2]
            maxes[lo] = patch_spurs(np.max([f[3] for f in fr], axis=0), lo)
    finally:
        set_bw(d, RX["bw_max"])
    return stitch_nearest(b["freq"], b["los"], means), stitch_nearest(b["freq"], b["los"], maxes)

# ---- focus mode: scan only a user-chosen range, at the finest resolution that fits ----
RATE_HZ = {0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6, 6: 16e6}
FOCUS_MIN_MHZ, FOCUS_MAX_MHZ = 1850.0, 2850.0   # measured ESP32 reception range
FOCUS_CODE = 900                                   # metrics code for the focus range

def focus_owner(lo, hi):
    """Which receiver handles a focus range: the ESP32 below 3 GHz when it can, otherwise whichever hears it."""
    order = ["sdr24", "sdr5"] if hi < 3000 else ["sdr5", "sdr24"]
    for dv in order:
        if any(a <= lo and hi <= b for a, b in BD.RECEIVERS[dv]["rx"]): return dv
    return None

def focus_plan(lo, hi):
    span = hi - lo; bwmax = RX["bw_max"]
    if DEVICE == "sdr24":
        if span <= 10:   rate, bins, bw, step_lo = 6, 1024, 12, None          # 15.6 kHz bins
        elif span <= 30: rate, bins, bw, step_lo = 1, 1024, min(67, int(span + 6)), None   # 39 kHz bins
        else:            rate, bins, bw, step_lo = 0, 512, 60, 50.0           # 156 kHz bins, several LOs
    else:                                                                    # C5: 4/8/10/20/40/80 MS/s, 11-48 MHz filter
        if span <= 8:    rate, bins, bw, step_lo = 3, 1024, 11, None          # 9.8 kHz bins
        elif span <= 30: rate, bins, bw, step_lo = 1, 1024, min(bwmax, max(11, int(span + 6))), None   # 39 kHz bins
        else:            rate, bins, bw, step_lo = 0, 512, bwmax, 40.0        # 156 kHz bins, several LOs
    if step_lo:
        n_lo = int(np.ceil(span / step_lo))
        los = [lo + step_lo * (k + 0.5) for k in range(n_lo)]
    else:
        los = [(lo + hi) / 2]
    los = [int(round(x)) for x in los]               # FREQ takes whole MHz
    df = RATE_HZ[rate] / 1e6 / bins
    freq = np.arange(lo, hi + df / 2, df)
    return dict(lo=lo, hi=hi, rate=rate, bins=bins, bw=bw, los=los, step=df, freq=freq)

def focus_axis(lo_mhz, rate, bins):
    return lo_mhz + (np.arange(bins) - bins // 2) * (RATE_HZ[rate] / 1e6 / bins)

def patch_dc_n(p, k=1):
    c = len(p) // 2; p = p.copy()
    p[c - k:c + k + 1] = np.linspace(p[c - k - 1], p[c + k + 1], 2 * k + 3)[1:-1]
    return p

def sweep_focus(d, plan, dwell_ms):
    set_bw(d, plan['bw'])
    means, maxes = {}, {}
    for lo in plan["los"]:
        d.cmd(f"FREQ {lo}")
        ax = focus_axis(lo, plan["rate"], plan["bins"])
        dc = max(1, int(0.02 / plan["step"]))          # notch ~±20 kHz around the LO
        fr = spec_run(d, dwell_ms, plan["rate"], plan["bins"], 0)[2]
        if not fr: raise RuntimeError(f"focus: no mean frames at {lo}")
        m = patch_dc_n(db_mean([f[3] for f in fr]), dc)
        fr = spec_run(d, dwell_ms, plan["rate"], plan["bins"], 1)[2]
        if not fr: raise RuntimeError(f"focus: no max frames at {lo}")
        x = patch_dc_n(np.max([f[3] for f in fr], axis=0), dc)
        w = 0.3                                          # ESP32 spurs are ~0.5 MHz wide at any resolution
        means[lo] = (ax, patch_spurs(m, lo, ax, w)); maxes[lo] = (ax, patch_spurs(x, lo, ax, w))
    los = np.array(plan["los"]); pick = np.abs(plan["freq"][:, None] - los[None, :]).argmin(1)
    out_m = np.empty_like(plan["freq"]); out_x = np.empty_like(plan["freq"])
    for k, lo in enumerate(plan["los"]):
        sel = pick == k
        out_m[sel] = np.interp(plan["freq"][sel], *means[lo]); out_x[sel] = np.interp(plan["freq"][sel], *maxes[lo])
    return out_m, out_x

def read_scan_cfg(db):
    r = db.execute("SELECT value FROM meta WHERE key = 'scan_cfg'").fetchone()
    try:
        cfg = json.loads(r[0]) if r else {"mode": "full"}
    except Exception:
        cfg = {"mode": "full"}
    if cfg.get("mode") == "focus":
        lo, hi = float(cfg.get("lo", 0)), float(cfg.get("hi", 0))
        if not (lo < hi and 0.5 <= hi - lo <= 300) or focus_owner(lo, hi) != DEVICE:
            return {"mode": "full"}
        cfg["lo"], cfg["hi"] = lo, hi
    return cfg

# ---- raw I/Q confirmation jobs (rotate through BLE advertising channels and Wi-Fi channels) ----
RAW_EVERY = int(os.environ.get("AIRSCAN_RAW_EVERY", "3"))     # one raw capture every N Wi-Fi sweeps (0 = off)
# Raw-capture rotation. Each job grabs one 16380-sample I/Q burst (~1.5 s over the 230 kbaud link) and decodes it:
#   wifi  : channel centre at 16 MS/s -> 802.11 OFDM headers (L-SIG/HT-SIG/HE-SIG-A, MAC), 802.11b, 802.15.4, burst inventory
#   ble   : advertising channel -> BLE packets (CRC-checked)
#   iot   : 802.15.4 channel groups (Zigbee / Thread / Matter) + inventory
#   extra : DECT EU / DECT US (40 MS/s, whole grid) and n41 slices (LTE/NR cyclic-prefix test)
RAW_JOBS = [("ble", 37), ("wifi", 1), ("ble", 38), ("wifi", 6), ("ble", 39), ("wifi", 11), ("wifi", None), ("iot", None), ("extra", None)]
_EXTRA_OFDM = [2, 3, 4, 5, 7, 8, 9, 10, 12, 13]
IOT_LOS = [2410, 2425, 2440, 2455, 2470, 2480]
EXTRA_RAW = [("dect", 1890), ("cell", 2506), ("dect", 1925), ("cell", 2530), ("cell", 2554), ("dect", 1890), ("cell", 2578),
             ("dect", 1925), ("cell", 2602), ("cell", 2626), ("cell", 2650), ("cell", 2674)]
_raw_state = {"i": 0, "x": 0, "iot": 0, "extra": 0, "g": 0}
RAW_GAIN_DROP = int(os.environ.get("AIRSCAN_RAW_GAIN_DROP", "18"))   # every other capture this much lower, so very strong packets decode too
# Narrowband raw-capture rate: the ESP32 uses 16 MS/s (code 6); the C5 has no 16 MS/s, and 20 MS/s (code 2) is 802.11's own rate.
RAW_NB = (6, 16e6, 16) if DEVICE == "sdr24" else (2, 20e6, 20)          # (rate code, Hz, analog bandwidth MHz)
# On the C5 (fast native USB: ~70 ms per capture) raw_every means captures per sweep cycle, not one every N cycles.
RAW5_STATE = {"busy": [], "quiet_i": 0, "busy_i": 0, "mix": 0}

def update_busy5(x):
    """Remember which 5 GHz channels look busy in the latest sweep (peak-hold vs the quietest channels)."""
    f = BD.BANDS["wifi5"]["freq"]
    lv = {c: float(np.median(x[np.abs(f - BD.CH5_FC[c]) <= 8])) for c in BD.CH5}
    ref = float(np.percentile(list(lv.values()), 15))
    RAW5_STATE["busy"] = sorted((c for c, v in lv.items() if v - ref >= 6), key=lambda c: -lv[c])

def next_wifi5_channel():
    """Mostly the busy channels, round-robin; every 4th capture a different quiet channel, so all get checked."""
    RAW5_STATE["mix"] += 1
    busy = RAW5_STATE["busy"]
    if busy and RAW5_STATE["mix"] % 4:
        c = busy[RAW5_STATE["busy_i"] % len(busy)]; RAW5_STATE["busy_i"] += 1; return c
    quiet = [c for c in BD.CH5 if c not in busy] or BD.CH5
    c = quiet[RAW5_STATE["quiet_i"] % len(quiet)]; RAW5_STATE["quiet_i"] += 1; return c

def _jsonable(o):
    if isinstance(o, np.integer): return int(o)
    if isinstance(o, np.floating): return float(o)
    if isinstance(o, np.bool_): return bool(o)
    if isinstance(o, (bytes, bytearray)): return o.hex()
    return str(o)

def cap_raw(d, n, rate):
    """One capture: complex samples plus the int8 wire values (for clipping checks)."""
    for _ in range(3):
        try:
            x = d.cap16(n, rate)[0]
            return x, np.stack([np.round(x.real), np.round(-x.imag)], 1).astype(np.int16)
        except Exception:
            time.sleep(0.2)
    return None

def analyse_capture(x, fs, lo, raw8, what):
    import phy80211, phy154, burstclass
    res = {}
    try:
        inv = burstclass.burst_inventory(x, fs, lo, raw8)
        lab = {}
        for b in inv["bursts"]: lab[b["label"]] = lab.get(b["label"], 0) + 1
        res["inventory"] = dict(by_label=lab, busy_pct=inv["busy_pct"], overload_pct=inv["overload_pct"],
                                continuous=inv["continuous"][:6], bursts=inv["bursts"][:40])
    except Exception as e:
        res["inventory_error"] = str(e)
    if what == "wifi5":
        try:
            res["wifi_packets"] = phy80211.decode_ofdm_capture(x, fs, (0.0,))[:40]
        except Exception as e:
            res["wifi_error"] = str(e)
    if what == "wifi":
        try:
            pk = phy80211.decode_ofdm_capture(x, fs, (0.0,)) + phy80211.decode_dsss_capture(x, fs)
            res["wifi_packets"] = pk[:40]
        except Exception as e:
            res["wifi_error"] = str(e)
    if what in ("wifi", "iot"):
        try:
            res["ieee154"] = phy154.decode(x, fs, lo)[:20]
        except Exception as e:
            res["ieee154_error"] = str(e)
    return res

# ---- modem layer (C5 firmware SURVEY / CAPSNIFF): the chip's own Wi-Fi receiver, time-shared with the sweeps ----
MODEM = dict(survey_every_s=120, survey_ms=250, label_caps=8, label_every=2,      # defaults; hardware panel can change them
             zsurvey_every_s=300, zsurvey_ms=400, zsurvey_focus_ms=2000)
MODEM_LIMITS = dict(survey_every_s=(0, 3600), survey_ms=(50, 2000), label_caps=(0, 30), label_every=(1, 50),
                    zsurvey_every_s=(0, 3600), zsurvey_ms=(20, 3000), zsurvey_focus_ms=(0, 5000))
_MODEM_STATE = dict(last_survey=0.0, last_zsurvey=0.0, busy=[], label_i=0, n=0)

def modem_cfg(db):
    r = db.execute("SELECT value FROM meta WHERE key = ?", (RX["cfg"],)).fetchone()
    try: cfg = json.loads(r[0]) if r else {}
    except Exception: cfg = {}
    for k, (lo, hi) in MODEM_LIMITS.items():
        if k in cfg:
            try: MODEM[k] = min(max(int(cfg[k]), lo), hi)
            except (TypeError, ValueError): pass

def after_modem(d):
    """The firmware redid its own receive calibration; make the scanner re-send its settings too."""
    _BW["v"] = None
    d.cmd(f"GAIN MANUAL {GAIN}")

def run_survey(d, db):
    import modem
    t0 = time.time()
    try:
        res = modem.survey(d, MODEM["survey_ms"])
    finally:
        after_modem(d)
    ts = time.time()
    db.executemany("INSERT OR REPLACE INTO modem_survey VALUES (?,?,?,?,?)",
                   [(c.get("ts", ts), c["channel"], c.get("dwell_ms", 0), json.dumps(c), DEVICE) for c in res])
    db.commit()
    busy = sorted((c for c in res if c.get("totals")), key=lambda c: -c["totals"]["frames"])
    _MODEM_STATE["busy"] = [c["channel"] for c in busy if c["totals"]["frames"] >= 20][:8]
    _MODEM_STATE["last_survey"] = ts
    nb = sum(len(c.get("bss", [])) for c in res)
    log.info("survey: %d channels, %d networks heard, %.1f s; busiest %s", len(res), nb, ts - t0, _MODEM_STATE["busy"][:5])

def run_zsurvey(d, db):
    """802.15.4 (Zigbee / Thread) survey with the C5's own 802.15.4 receiver; receive-only."""
    import modem
    t0 = time.time()
    try:
        res = modem.zsurvey(d, MODEM["zsurvey_ms"])
        # Zigbee / Thread traffic is sparse: linger on the channels where 802.15.4 frames were heard in the last 6 h.
        heard = {c["channel"]: c.get("n", 0) for c in res}
        for ch, n in db.execute("SELECT channel, sum(json_extract(result, '$.n')) FROM modem_zsurvey WHERE ts > ? GROUP BY channel", (t0 - 6 * 3600,)):
            heard[ch] = heard.get(ch, 0) + n
        focus = [ch for ch, n in sorted(heard.items(), key=lambda kv: -kv[1]) if n][:3]
        rot = 11 + _MODEM_STATE.setdefault("zrot", 0) % 16; _MODEM_STATE["zrot"] += 1    # plus one rotating channel, to find quiet PANs
        if rot not in focus: focus.append(rot)
        if focus and MODEM["zsurvey_focus_ms"]:
            res += modem.zsurvey(d, MODEM["zsurvey_focus_ms"], focus)
    finally:
        after_modem(d)
    ts = time.time()
    db.executemany("INSERT OR REPLACE INTO modem_zsurvey VALUES (?,?,?,?)", [(c.get("ts", ts), c["channel"], json.dumps(c), DEVICE) for c in res])
    db.commit()
    _MODEM_STATE["last_zsurvey"] = ts
    nf = sum(c.get("n", 0) for c in res)
    log.info("802.15.4 survey: %d channels, %d frames, %.1f s; busiest %s", len(res), nf, ts - t0,
             sorted(((c.get("n", 0), c["channel"]) for c in res), reverse=True)[:3])

def _label_store(run):
    """Runs in the decoder process: match bursts to decoded frames and store the result."""
    import modem
    t0 = time.time()
    try: res = modem.label_bursts(run)
    except Exception as e: res = {"error": f"labelling failed: {e}"}
    res.update(decode_s=round(time.time() - t0, 2), device=DEVICE)
    res.pop("bursts_detail", None)
    c = sqlite3.connect(DB_PATH, timeout=30)
    try:
        c.execute("INSERT OR REPLACE INTO modem_label VALUES (?,?,?,?)", (run["ts"], run["channel"], json.dumps(res, default=_jsonable), DEVICE)); c.commit()
    finally:
        c.close()

def run_label(d, db, mine):
    """One CAPSNIFF run on a busy channel: raw I/Q while the modem decodes, labelled in the background."""
    import modem
    busy = [c for c in _MODEM_STATE["busy"] if ("wifi5" in mine and c > 14) or ("wifi" in mine and c <= 14)] or _MODEM_STATE["busy"]
    if not busy: return False
    _pool()
    if len(_POOL["pending"]) >= 3: return False                         # the decoder is still busy
    ch = busy[_MODEM_STATE["label_i"] % len(busy)]; _MODEM_STATE["label_i"] += 1
    try:
        run = modem.capsniff(d, ch, MODEM["label_caps"], 2)
    finally:
        after_modem(d)
    _POOL["pending"].append(_POOL["ex"].submit(_label_store, run))
    return True

def modem_jobs(d, db, mine):
    if not {"SURVEY", "CAPSNIFF"} <= _INFO.get("caps", set()): return       # older firmware
    modem_cfg(db)
    _MODEM_STATE["n"] += 1
    if MODEM["survey_every_s"] and time.time() - _MODEM_STATE["last_survey"] >= MODEM["survey_every_s"]:
        run_survey(d, db); return "survey"
    if ("ZSURVEY" in _INFO.get("caps", set()) and "wifi" in mine and MODEM["zsurvey_every_s"]
            and time.time() - _MODEM_STATE["last_zsurvey"] >= MODEM["zsurvey_every_s"]):
        run_zsurvey(d, db); return "zsurvey"
    if MODEM["label_caps"] and _MODEM_STATE["n"] % MODEM["label_every"] == 0:
        return "label" if run_label(d, db, mine) else None
    return None

# ---- "Capture I/Q" from the page: dwell on a chosen range, keep the captures with activity, analyse + save as SigMF ----
IQ_DIR = os.path.join(os.path.dirname(DB_PATH), "iqdwell")     # data/iq holds older bench captures
IQ_KEEP = 40

def iq_request(db):
    r = db.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone()
    try: q = json.loads(r[0]) if r else None
    except Exception: q = None
    return q if q and q.get("device") == DEVICE and q.get("state") == "queued" else None

def _iq_set(db, q, **kw):
    q.update(kw); db.execute("INSERT OR REPLACE INTO meta VALUES ('iq_req', ?)", (json.dumps(q),)); db.commit()

def _iq_plan(lo, hi):
    """LO (whole MHz), sample rate and analog filter for a selection. Narrow selections sit beside the LO, so its DC spur
    stays out of them."""
    rates = sorted(RX["rates"].items(), key=lambda kv: kv[1])
    span = hi - lo; c = (lo + hi) / 2
    fc = round(c - span / 2 - 1) if span <= 6 else round(c)
    need = 2 * max(abs(hi - fc), abs(lo - fc)) * 1e6 * 1.15
    need = max(need, 16e6)          # the analog filter can't go below ~12 MHz: slower rates would alias neighbours in
    code, fs = next(((k, v) for k, v in rates if v >= need), rates[-1])
    bw = int(min(RX["bw_max"], max(12, np.ceil(fs / 1e6 * 0.9))))      # open the filter to the whole capture: wider signals show whole
    return fc, code, fs, bw

def _iq_store(q, caps, fs, fc, meta):
    """Decoder process: analyse, write the result next to the SigMF files, mark the request done."""
    import iqanalyse
    base = os.path.join(IQ_DIR, q["id"])
    try:
        res = iqanalyse.analyse(caps, fs, fc, q["lo"], q["hi"], meta)
    except Exception as e:
        res = {"error": f"analysis failed: {e}", "lo": q["lo"], "hi": q["hi"], "fc": fc, "fs": fs, "captures": len(caps)}
    res.update(id=q["id"], ts=q["ts"], device=DEVICE, files=[q["id"] + ".sigmf-meta", q["id"] + ".sigmf-data"])
    with open(base + ".json", "w") as f: json.dump(res, f, default=_jsonable)
    # SigMF annotations for the bursts the analysis found
    try:
        m = json.load(open(base + ".sigmf-meta")); starts = [c["core:sample_start"] for c in m["captures"]]
        ann = []
        for g in res.get("groups", []):
            for ex in g.get("examples", []):
                ann.append({"core:sample_start": starts[ex["cap"]] + ex["start"], "core:sample_count": ex["n"], "core:label": g["label"],
                            "core:freq_lower_edge": (g["center_mhz"] - g["bw_khz"] / 2e3) * 1e6, "core:freq_upper_edge": (g["center_mhz"] + g["bw_khz"] / 2e3) * 1e6})
        m["annotations"] = sorted(ann, key=lambda a: a["core:sample_start"])
        json.dump(m, open(base + ".sigmf-meta", "w"), indent=1)
    except Exception:
        pass
    c = sqlite3.connect(DB_PATH, timeout=30)
    try:
        r = c.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone(); cur = json.loads(r[0]) if r else {}
        if cur.get("id") == q["id"]:
            cur.update(state="done", done_ts=time.time()); c.execute("INSERT OR REPLACE INTO meta VALUES ('iq_req', ?)", (json.dumps(cur),)); c.commit()
    finally:
        c.close()
    # keep the newest IQ_KEEP sessions
    import re
    ids = sorted({f.split(".")[0] for f in os.listdir(IQ_DIR) if re.match(r"^\d{8}-\d{6}\.", f)})
    for old in ids[:-IQ_KEEP]:
        for ext in (".json", ".sigmf-meta", ".sigmf-data"):
            try: os.remove(os.path.join(IQ_DIR, old + ext))
            except OSError: pass

def run_iq(d, db, q):
    import iqanalyse
    os.makedirs(IQ_DIR, exist_ok=True)
    lo, hi = float(q["lo"]), float(q["hi"])
    fc, code, fs, bw = _iq_plan(lo, hi)
    want, max_s = int(q.get("n", 24)), float(q.get("seconds", 20))
    _iq_set(db, q, state="capturing", fc=fc, fs=fs, bw=bw, got=0, tried=0, started=time.time())
    log.info("I/Q dwell %.3f-%.3f MHz: LO %d MHz, %.0f MS/s, filter %d MHz, up to %d active captures in %.0f s", lo, hi, fc, fs / 1e6, bw, want, max_s)
    caps, idle, tried = [], [], 0
    off = ((lo + hi) / 2 - fc) * 1e6; span = max((hi - lo) * 1e6, 50e3)
    t_end = time.time() + max_s
    try:
        set_bw(d, bw); d.cmd(f"FREQ {fc}")
        while time.time() < t_end and len(caps) < want and tried < want * 8:
            raw = cap_raw(d, 16380, code); tried += 1
            if raw is None: continue
            x = raw[0].astype(np.complex64); ts = time.time()
            y = x * np.exp(-2j * np.pi * off * np.arange(len(x)) / fs).astype(np.complex64)
            if span < fs * 0.9: y = iqanalyse._lowpass(y, fs, span)
            ps = iqanalyse._movavg(np.abs(y) ** 2, max(4, int(fs * 2e-6)))
            if ps.max() > 6 * np.median(ps): caps.append(dict(x=x, ts=ts))
            elif len(idle) < 2: idle.append(dict(x=x, ts=ts))      # a couple of quiet ones as a noise reference
            if tried % 5 == 0: _iq_set(db, q, got=len(caps), tried=tried)
    finally:
        set_bw(d, RX["bw_max"])
    caps = caps + idle
    meta = dict(hw=f"{RX['chip']} (ESP-SDR)", lo=lo, hi=hi, gain=GAIN, bw=bw, tried=tried, active=len(caps) - len(idle))
    iqanalyse.write_sigmf(os.path.join(IQ_DIR, q["id"]), caps, fs, fc, meta)
    _iq_set(db, q, state="analysing", got=len(caps) - len(idle), tried=tried)
    log.info("I/Q dwell: %d of %d captures had activity; analysing", len(caps) - len(idle), tried)
    ex = _pool()
    _POOL["pending"].append(ex.submit(_iq_store, dict(q), caps, fs, fc, meta))

def raw_jobs_c5(d, db, mine):
    """C5: several quick captures per cycle while the decoder keeps up. 5 GHz busy channels first; 2.4 GHz jobs
    (BLE / Wi-Fi / 802.15.4) when 2.4 GHz is assigned here; n41 slices it can reach when n41 is assigned here."""
    jobs = []
    for k in range(RAW_EVERY):
        opts = []
        if "wifi5" in mine: opts.append("wifi5")
        if "wifi" in mine: opts.append("2.4")
        if "n41" in mine and EXTRA_EVERY and k == 0 and _raw_state["i"] % 6 == 0: opts.append("cell")
        if not opts: break
        jobs.append("cell" if "cell" in opts else opts[(_raw_state.get("c5", 0) + k) % len(opts)])
    _raw_state["c5"] = _raw_state.get("c5", 0) + 1
    for j in jobs:
        _pool()
        if len(_POOL["pending"]) >= 2: break                # the Pi 3's decoder is the bottleneck now, not the capture
        if j == "wifi5": raw_job_run(d, db, "wifi5", next_wifi5_channel())
        elif j == "cell":
            P = BD.plan(DEVICE, "n41"); lo = P["los"][_raw_state["extra"] % len(P["los"])]; _raw_state["extra"] += 1
            raw_job_run(d, db, "cell", lo)
        else:
            kind, tgt = RAW_JOBS[_raw_state["i"] % len(RAW_JOBS)]; _raw_state["i"] += 1
            if kind == "extra": kind, tgt = "wifi", None
            if kind == "wifi" and tgt is None: tgt = _EXTRA_OFDM[_raw_state["x"] % len(_EXTRA_OFDM)]; _raw_state["x"] += 1
            if kind == "iot": tgt = IOT_LOS[_raw_state["iot"] % len(IOT_LOS)]; _raw_state["iot"] += 1
            raw_job_run(d, db, kind, tgt)

def raw_job(d, db):
    kind, tgt = RAW_JOBS[_raw_state["i"] % len(RAW_JOBS)]; _raw_state["i"] += 1
    if kind == "wifi" and tgt is None:
        tgt = _EXTRA_OFDM[_raw_state["x"] % len(_EXTRA_OFDM)]; _raw_state["x"] += 1
    if kind == "extra":
        if not EXTRA_EVERY: return
        kind, tgt = EXTRA_RAW[_raw_state["extra"] % len(EXTRA_RAW)]; _raw_state["extra"] += 1
    if kind == "iot":
        tgt = IOT_LOS[_raw_state["iot"] % len(IOT_LOS)]; _raw_state["iot"] += 1
    raw_job_run(d, db, kind, tgt)

_POOL = {"ex": None, "pending": []}
def _worker_init():
    """Decoder worker start-up: low priority, and let go of the receiver's serial port inherited through fork(). Otherwise
    the tty is never fully closed when the scanner reconnects (see the reconnect-limit note in main)."""
    os.nice(10)
    for fd in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{fd}").startswith("/dev/tty"): os.close(int(fd))
        except OSError:
            pass

def _pool():
    if _POOL["ex"] is None:
        import concurrent.futures, multiprocessing
        _POOL["ex"] = concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("fork"),
                                                             initializer=_worker_init)
    _POOL["pending"] = [f for f in _POOL["pending"] if not f.done()]
    return _POOL["ex"]

def _analyse_job(kind, fc, x, raw8, fs):
    if kind == "wifi":
        res = rawiq.ofdm_check(x, fs)
        offs = res.get("offsets_mhz") or []
        res["seen_channels"] = sorted({int(round((fc + o - 2407) / 5)) for o in offs if 1 <= round((fc + o - 2407) / 5) <= 13})
        res.update(analyse_capture(x, fs, fc, raw8, "wifi"))
    elif kind == "wifi5":
        res = rawiq.ofdm_check(x, fs)
        res.update(analyse_capture(x, fs, fc, raw8, "wifi5"))
    elif kind == "iot":
        res = analyse_capture(x, fs, fc, raw8, "iot")
    elif kind == "dect":
        import phydect
        res = dict(dect=phydect.decode(x, fs, fc)); res.update(analyse_capture(x, fs, fc, raw8, "dect"))
    else:
        import burstclass
        res = dict(cell=burstclass.cell_check(x, fs)); res.update(analyse_capture(x, fs, fc, raw8, "cell"))
    return res

def _worker_store(kind, tgt, fc, ts, x, raw8, fs, gain, device="sdr24"):
    """Runs in the decoder process: analyse one capture and store it."""
    t0 = time.time()
    try:
        res = _analyse_job(kind, fc, x, raw8, fs)
    except Exception as e:
        res = {"error": f"decode failed: {e}"}
    res.update(gain=gain, fs=fs, decode_s=round(time.time() - t0, 2), device=device)
    c = sqlite3.connect(DB_PATH, timeout=30)
    try:
        c.execute("INSERT OR REPLACE INTO rawcap VALUES (?,?,?,?,?)", (ts, kind, tgt, fc, json.dumps(res, default=_jsonable))); c.commit()
    finally:
        c.close()

def raw_job_run(d, db, kind, tgt):
    code, fs_nb, bw_nb = RAW_NB
    ts = time.time(); gain_used = GAIN; fs = fs_nb; raw = None; res = None
    try:
        if kind == "ble":
            fc = {37: 2402, 38: 2426, 39: 2480}[tgt]
            set_bw(d, 12); d.cmd(f"FREQ {fc + 3}")
            x = cap_retry(d, 16380, code)
            res = rawiq.ble_decode(x, fs_nb, -3e6, tgt) if x is not None else {"error": "capture failed"}
        else:
            if kind in ("wifi", "iot", "wifi5"):
                fc = 2407 + 5 * tgt if kind == "wifi" else 5000 + 5 * tgt if kind == "wifi5" else tgt
                _raw_state["g"] += 1
                if _raw_state["g"] % 2 == 0 and RAW_GAIN_DROP:
                    gain_used = max(0, GAIN - RAW_GAIN_DROP); d.cmd(f"GAIN MANUAL {gain_used}")
                set_bw(d, bw_nb); d.cmd(f"FREQ {fc}"); raw = cap_raw(d, 16380, code)
            elif kind == "dect":
                fc = tgt; fs = 40e6; set_bw(d, 20); d.cmd(f"FREQ {fc}"); raw = cap_raw(d, 16380, 1)
            else:
                fc = tgt; set_bw(d, bw_nb); d.cmd(f"FREQ {fc}"); raw = cap_raw(d, 16380, code)
            if raw is None: res = {"error": "capture failed"}
    finally:
        if gain_used != GAIN: d.cmd(f"GAIN MANUAL {GAIN}")
        set_bw(d, RX["bw_max"])
    if res is None:
        ex = _pool()
        if len(_POOL["pending"]) >= 3:
            return False                                   # decoder still busy: skip quietly, try again next time
        else:
            _POOL["pending"].append(ex.submit(_worker_store, kind, tgt, fc, ts, raw[0], raw[1], fs, gain_used, DEVICE))
            return True
    res["gain"] = gain_used; res["fs"] = fs
    db.execute("INSERT OR REPLACE INTO rawcap VALUES (?,?,?,?,?)", (ts, kind, tgt, fc, json.dumps(res, default=_jsonable)))
    db.commit()

def cap_retry(d, n, rate):
    for _ in range(3):
        try:
            return d.cap16(n, rate)[0]
        except Exception:
            d.sync()
    return None

def region_metrics(freq, regions, mean_db, max_db):
    rows = []
    for code, (_, a, z) in regions.items():
        m = (freq >= a) & (freq <= z)
        rows.append((code, float(np.percentile(mean_db[m], 10)),
                     float(10 * np.log10((10 ** (mean_db[m] / 10)).mean())), float(max_db[m].max())))
    return rows

def channel_metrics(mean_db, max_db):
    rows = []
    for ch in REPORT_CH:
        c = CHANNELS[ch]
        m = (FREQ >= c - 8) & (FREQ <= c + 8)        # central 16 MHz of the 20 MHz channel
        lin = 10 ** (mean_db[m] / 10)
        rows.append((ch, float(np.percentile(mean_db[m], 10)), float(10 * np.log10(lin.mean())),
                     float(max_db[m].max())))
    return rows

def open_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, text TEXT, created REAL, source TEXT);
    CREATE TABLE IF NOT EXISTS sweeps (ts REAL PRIMARY KEY, mean BLOB, max BLOB, ffts INTEGER);
    CREATE TABLE IF NOT EXISTS metrics (ts REAL, ch INTEGER, floor REAL, level REAL, peak REAL,
                                        PRIMARY KEY (ts, ch));
    CREATE INDEX IF NOT EXISTS metrics_ch_ts ON metrics(ch, ts);
    CREATE TABLE IF NOT EXISTS band_sweeps (band TEXT, ts REAL, mean BLOB, max BLOB, PRIMARY KEY (band, ts));
    CREATE TABLE IF NOT EXISTS rawcap (ts REAL PRIMARY KEY, kind TEXT, target INTEGER, freq REAL, result TEXT);
    CREATE TABLE IF NOT EXISTS modem_survey (ts REAL, channel INTEGER, dwell_ms INTEGER, result TEXT, device TEXT, PRIMARY KEY (ts, channel));
    CREATE INDEX IF NOT EXISTS modem_survey_ts ON modem_survey(ts);
    CREATE TABLE IF NOT EXISTS modem_label (ts REAL PRIMARY KEY, channel INTEGER, result TEXT, device TEXT);
    CREATE TABLE IF NOT EXISTS modem_zsurvey (ts REAL, channel INTEGER, result TEXT, device TEXT, PRIMARY KEY (ts, channel));
    CREATE INDEX IF NOT EXISTS modem_zsurvey_ts ON modem_zsurvey(ts);
    CREATE TABLE IF NOT EXISTS pi_link (ts REAL PRIMARY KEY, state TEXT, freq REAL, channel INTEGER,
                                        bssid TEXT, ap TEXT, signal REAL);
    """)
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("bands", json.dumps(BD.bands_meta())))
    if DEVICE == "sdr24":
        for k, v in dict(f_lo=F_LO, step=STEP, n=len(FREQ), los=",".join(map(str, LOS)), units="dB (relative, fixed gain)").items():
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
    for k, v in dict(gain=GAIN, dwell_ms=DWELL_MS).items():
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (MK(k), str(v)))
    db.commit()
    return db

def prune(db):
    cut = time.time() - KEEP_DAYS * 86400
    db.execute("DELETE FROM sweeps WHERE ts < ?", (cut,))
    db.execute("DELETE FROM metrics WHERE ts < ?", (cut,))
    db.execute("DELETE FROM band_sweeps WHERE ts < ?", (cut,))
    db.execute("DELETE FROM rawcap WHERE ts < ?", (cut,))
    db.execute("DELETE FROM modem_survey WHERE ts < ?", (cut,))
    db.execute("DELETE FROM modem_label WHERE ts < ?", (cut,))
    db.execute("DELETE FROM modem_zsurvey WHERE ts < ?", (cut,))
    db.commit()

# ---- ESP32 health: recorded in meta["sdr"] so the web page and touchscreen can warn when it drops out ----
USB_HUB   = os.environ.get("AIRSCAN_USB_HUB", "1-1")      # Pi 3B: LAN9514 hub; ports 2-5 are the USB-A sockets
USB_PORTS = os.environ.get("AIRSCAN_USB_PORTS", "2-5")
AUTO_RECOVER_AFTER, AUTO_RECOVER_EVERY = 60, 600           # s missing before trying, s between tries
SDR = {"state": "starting", "since": time.time()}
ASSIGN = dict(BD.DEFAULT_ASSIGN)

def rx_enabled(db, dev=None):
    """meta["rx_enabled"]: {receiver: false} switches a receiver off (no sweeps, no warnings, no USB power-cycling)."""
    r = db.execute("SELECT value FROM meta WHERE key = 'rx_enabled'").fetchone()
    try: en = json.loads(r[0]) if r else {}
    except Exception: en = {}
    return en.get(dev or DEVICE, True) is not False

def other_receiver_working(db):
    """Is another receiver sweeping right now? Then the shared (ganged) USB power must not be cycled."""
    for dv, R in BD.RECEIVERS.items():
        if dv == DEVICE: continue
        r = db.execute("SELECT value FROM meta WHERE key = ?", (R["meta"],)).fetchone()
        try: st = json.loads(r[0]) if r else {}
        except Exception: st = {}
        if st.get("state") == "ok" and time.time() - (st.get("last_ok") or 0) < 120: return True
    return False

def read_assign(db):
    r = db.execute("SELECT value FROM meta WHERE key = 'band_assign'").fetchone()
    ASSIGN.clear(); ASSIGN.update(BD.read_assign({"band_assign": r[0]} if r else None))
    return [b for b in BD.BAND_ORDER if ASSIGN.get(b) == DEVICE]

def sdr_state(db, state, err=None, info=None):
    now = time.time()
    if SDR.get("state") != state:
        SDR.update(state=state, since=now)
        if state == "ok": SDR.pop("err", None)
    if err is not None: SDR["err"] = str(err)[:300]
    if info is not None: SDR["info"] = info
    if state == "ok": SDR["last_ok"] = now; SDR.pop("recover_tries", None); SDR.pop("recover_held", None); SDR.pop("fails", None)
    SDR.update(port=PORT, port_present=bool(PORT) and os.path.exists(PORT), updated=now, device=DEVICE,
               bands=[b for b, dv in ASSIGN.items() if dv == DEVICE])
    try:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (RX["meta"], json.dumps(SDR))); db.commit()
    except Exception as e:
        log.warning("could not record sdr state: %s", e)

def usb_power_cycle():
    """Cut and restore power to the Pi's USB sockets (uhubctl); returns (ok, message)."""
    try:
        r = subprocess.run(["sudo", "-n", "/usr/sbin/uhubctl", "-l", USB_HUB, "-p", USB_PORTS, "-a", "cycle", "-d", "3"],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0, (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
    except Exception as e:
        return False, [str(e)]

def maybe_auto_recover(db):
    if DEVICE != "sdr24": return                 # the C5 shares the (ganged) USB power; only the ESP32 recovers this way
    if not rx_enabled(db): return
    if other_receiver_working(db):               # cycling the ports would knock the working receiver off too
        if not SDR.get("recover_held"):
            log.warning("ESP32 missing, but not power-cycling USB: the other receiver is working on the same (ganged) USB power")
            SDR["recover_held"] = True
        return
    if (SDR.get("recover_tries") or 0) >= 3: return     # it isn't coming back this way; wait for it to reappear
    now = time.time()
    if SDR.get("state") != "disconnected" or now - SDR.get("since", now) < AUTO_RECOVER_AFTER: return
    if now - (SDR.get("recover") or {}).get("ts", 0) < AUTO_RECOVER_EVERY: return
    ok, msg = usb_power_cycle()
    SDR["recover_tries"] = (SDR.get("recover_tries") or 0) + 1
    SDR["recover"] = dict(ts=now, ok=ok, auto=True, msg=msg[0])
    log.warning("ESP32 missing for %ds: power-cycled USB ports %s (%s)", now - SDR["since"], USB_PORTS, "ok" if ok else msg[0])
    sdr_state(db, "disconnected")

_INFO = {}
# ---- live settings from the web page's hardware panel (meta["sdr_cfg"]) ----
CFG_LIMITS = dict(gain=(0, 127), dwell_ms=(100, 2000), extra_every=(0, 50), raw_every=(0, 50))
def apply_cfg(db, d):
    global GAIN, DWELL_MS, EXTRA_EVERY, RAW_EVERY
    r = db.execute("SELECT value FROM meta WHERE key = ?", (RX["cfg"],)).fetchone()
    if not r: return
    try: cfg = json.loads(r[0])
    except Exception: return
    cur = dict(gain=GAIN, dwell_ms=DWELL_MS, extra_every=EXTRA_EVERY, raw_every=RAW_EVERY)
    new = {k: min(max(int(cfg[k]), *CFG_LIMITS[k][:1]), CFG_LIMITS[k][1]) for k in cur if k in cfg}
    new = {k: v for k, v in new.items() if v != cur[k]}
    if not new: return
    if "gain" in new:
        gmax = SDR.get("gain_max")
        if gmax is not None and new["gain"] > gmax: new["gain"] = gmax
        if new["gain"] != GAIN and d is None:      # at start-up: just adopt the saved setting (connect() applies it)
            GAIN = new["gain"]
        elif new["gain"] != GAIN:
            d.cmd(f"GAIN MANUAL {new['gain']}")
            db.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                       (time.time(), f"{RX['chip']} gain {GAIN} → {new['gain']} (its levels shift)", time.time(), "system"))
            GAIN = new["gain"]; SDR["gain"] = GAIN
    DWELL_MS = new.get("dwell_ms", DWELL_MS); EXTRA_EVERY = new.get("extra_every", EXTRA_EVERY); RAW_EVERY = new.get("raw_every", RAW_EVERY)
    for k, v in dict(gain=GAIN, dwell_ms=DWELL_MS, extra_every=EXTRA_EVERY, raw_every=RAW_EVERY).items():
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (MK(k), str(v)))
    db.commit()
    log.info("settings now: gain %d, dwell %d ms, extra bands every %d, raw every %d", GAIN, DWELL_MS, EXTRA_EVERY, RAW_EVERY)

def connect():
    global PORT
    PORT = find_port()
    if not PORT: raise FileNotFoundError(f"no {RX['chip']} on USB")
    d = ESPSDR(PORT, baud=BAUD, run_baud=None)
    _BW["v"] = None
    info = d.cmd("INFO")
    d.cmd(f"GAIN MANUAL {GAIN}")
    try:   # "GAIN MANUAL <code> 0 <max> <hw>"
        SDR["gain_max"] = int(d.cmd("GAIN?").split()[4]); SDR["gain"] = GAIN
    except Exception:
        pass
    set_bw(d, RX["bw_max"])
    _INFO["v"] = info
    try: _INFO["caps"] = set(d.cmd("CAPS").split()[1:])
    except Exception: _INFO["caps"] = set()
    log.info("connected: %s, gain %d, %s", info, GAIN, d.cmd("TRANSPORT?"))
    return d

def sweep(d):
    means, maxes, nffts = {}, {}, 0
    for lo in LOS:
        d.cmd(f"FREQ {lo}")
        _, _, fr, end = spec_run(d, DWELL_MS, 0, BINS, 0)
        if not fr:
            raise RuntimeError(f"no mean frames at {lo}: {end}")
        means[lo] = patch_dc(db_mean([f[3] for f in fr]))
        nffts += sum(f[0] for f in fr)
        _, _, fr, end = spec_run(d, DWELL_MS, 0, BINS, 1)
        if not fr:
            raise RuntimeError(f"no max frames at {lo}: {end}")
        maxes[lo] = patch_dc(np.max([f[3] for f in fr], axis=0))
        nffts += sum(f[0] for f in fr)
    return stitch(means), stitch(maxes), nffts

def main():
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s %(levelname)s [{DEVICE}] %(message)s")
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    db = open_db()
    d, backoff, last_prune, n = None, 2, 0, 0
    if DEVICE == "sdr24": poll_link(db, force=True)
    apply_cfg(db, None)
    focus_state = {}; idle_logged = False
    def present(): return bool(find_port()) and os.path.exists(find_port())
    while not stop["now"]:
        try:
            if DEVICE == "sdr24": poll_link(db)
            if not rx_enabled(db):
                if d: d.close(); d = None
                if SDR.get("state") != "disabled": log.info("%s disabled from the hardware panel", RX["name"])
                sdr_state(db, "disabled")
                for _ in range(5):
                    if stop["now"]: break
                    time.sleep(1)
                continue
            mine = read_assign(db)
            cfg = read_scan_cfg(db)
            focusing = cfg.get("mode") == "focus"
            if not mine and not focusing:
                # nothing to sweep: let go of the receiver (so it can be flashed or used elsewhere) and wait
                if d: d.close(); d = None
                if not idle_logged: log.info("no bands assigned to %s; idle", RX["name"]); idle_logged = True
                sdr_state(db, "idle")
                for _ in range(5):
                    if stop["now"]: break
                    time.sleep(1)
                continue
            idle_logged = False
            if d is None:
                d = connect(); backoff = 2
                sdr_state(db, "ok", info=_INFO.get("v"))
            apply_cfg(db, d)
            q = iq_request(db)
            if q:
                try: run_iq(d, db, q)
                except Exception as e:
                    log.warning("I/Q dwell failed: %s", e); _iq_set(db, q, state="failed", error=str(e)[:200])
                    raise
            if focusing:
                key = (cfg["lo"], cfg["hi"])
                if focus_state.get("key") != key:
                    plan = focus_plan(*key)
                    focus_state.update(key=key, plan=plan)
                    db.execute("DELETE FROM band_sweeps WHERE band = 'focus'")
                    db.execute("DELETE FROM metrics WHERE ch = ?", (FOCUS_CODE,))
                    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("focus_grid", json.dumps(dict(
                        f_lo=float(plan["freq"][0]), step=plan["step"], n=len(plan["freq"]), lo=plan["lo"], hi=plan["hi"],
                        rate_msps=RATE_HZ[plan["rate"]] / 1e6, bins=plan["bins"], los=plan["los"], bw=plan["bw"], device=DEVICE))))
                    db.commit()
                    log.info("focus mode: %.1f-%.1f MHz, %d LO(s), %.1f kHz bins", plan["lo"], plan["hi"], len(plan["los"]), plan["step"] * 1000)
                plan = focus_state["plan"]
                ts = time.time()
                m2, x2 = sweep_focus(d, plan, DWELL_MS)
                db.execute("INSERT OR REPLACE INTO band_sweeps VALUES (?,?,?,?)",
                           ("focus", ts, m2.astype(np.float16).tobytes(), x2.astype(np.float16).tobytes()))
                db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)",
                               [(ts, *r) for r in region_metrics(plan["freq"], {FOCUS_CODE: ("Focus", plan["lo"], plan["hi"])}, m2, x2)])
                db.commit()
                sdr_state(db, "ok")
                continue
            if focus_state.get("key") is not None:
                focus_state.clear(); set_bw(d, RX["bw_max"]); log.info("back to full scan")
            n += 1; t_cycle = time.time(); nffts = 0
            primary = [b for b in mine if b in ("wifi", "wifi5")]
            extra = [b for b in mine if b not in ("wifi", "wifi5")]
            for band in primary:
                ts = time.time()
                m, x, nf = sweep_band(d, band); nffts += nf
                store_band(db, band, ts, m, x, nf)
                if band == "wifi5": update_busy5(x)
            if extra and (not primary or (EXTRA_EVERY and n % EXTRA_EVERY == 0)):
                for band in extra:
                    ts = time.time()
                    m, x, nf = sweep_band(d, band)
                    store_band(db, band, ts, m, x)
            if DEVICE == "sdr24" and "wifi" in mine and RAW_EVERY and n % RAW_EVERY == 1:
                raw_job(d, db)
            elif DEVICE != "sdr24":
                # modem jobs first: a labelled run replaces that cycle's plain raw captures (they share the decoder)
                did = modem_jobs(d, db, mine) if ("wifi" in mine or "wifi5" in mine) else None
                if did != "label" and RAW_EVERY: raw_jobs_c5(d, db, mine)
            sdr_state(db, "ok")
            if n % 300 == 1:
                log.info("cycle %d ok (%s, %.1fs, %d FFTs)", n, "+".join(mine), time.time() - t_cycle, nffts)
            if time.time() - last_prune > 3600:
                prune(db); last_prune = time.time()
        except Exception as e:
            if not rx_enabled(db):
                d = None; continue
            here = present()
            if here or SDR.get("state") != "disconnected":
                log.warning("sweep failed: %s; reconnecting in %ds", e, backoff if here else 5)
            try:
                if d: d.s.close()
            except Exception:
                pass
            d = None
            sdr_state(db, "error" if here else "disconnected", err=e)
            if here:
                # The board is on USB but won't answer. On 22 Nov the ESP32 stayed silent through ~1,600 reconnects over
                # 20 days, and a fresh process (service restart) connected at once. So after a few failed reconnects, exit
                # and let systemd restart us with everything closed. USB power-cycling is not an option while the other
                # receiver shares the ganged USB power.
                SDR["fails"] = SDR.get("fails", 0) + 1
                if SDR["fails"] >= 6:
                    log.error("%s present but not answering after %d reconnects; restarting the service", RX["chip"], SDR["fails"])
                    if _POOL["ex"] is not None: _POOL["ex"].shutdown(wait=False, cancel_futures=True)
                    sys.exit(3)
                time.sleep(backoff); backoff = min(backoff * 2, 60)
            else:
                # unplugged / dropped off USB: watch for it to come back every few seconds
                maybe_auto_recover(db)
                for _ in range(5):
                    if stop["now"] or present(): break
                    time.sleep(1)
                if present():
                    log.info("%s is back on USB (%s)", RX["chip"], find_port()); time.sleep(2); backoff = 2
    if d: d.close()

if __name__ == "__main__":
    main()
