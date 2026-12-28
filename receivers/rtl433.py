"""Sensor, remote and meter decoding with rtl_433 (github.com/merbanan/rtl_433), for the ISM bands.

rtl_433 knows 250+ device protocols (weather stations, tyre-pressure sensors, doorbells, remotes, utility meters, ...).
The scanner worker pauses sweeping for a few seconds now and then (listen_s every listen_every_s), streams the
receiver's raw I/Q into `rtl_433 -r cu8:- -F json` and stores every decode in the `decodes` table. web.py then
marks the matching detections "decoded ✓" and lists the devices.

rtl_433 runs as a separate program (GPL-2.0), so nothing of it is linked in. The one scripts/build-rtl433.sh built is used
first: the packaged one (sudo apt install rtl-433) is older and knows fewer devices. AIRSCAN_RTL433 points at
another binary. Any receiver that covers the band works, not only an RTL-SDR: the I/Q is converted to 8-bit unsigned (cu8)
on the way in.
"""
import os, json, time, shutil, threading, subprocess, logging
from collections import Counter
import numpy as np
import decoded
from datamodes import tpms
from receivers import usbutil

log = logging.getLogger("airscan.rtl433")

# band -> [(centre MHz, sample rate Hz)], taken in turn. rtl_433's defaults: 433.92 at 250 kHz; 868/915 want 1 MHz for
# FSK sensors. Itron ERT meters (SCM, SCM+, IDM) hop across 910-920 MHz, so 915 rotates over four 1 MHz windows there.
LISTEN = {"ism433": [(433.92, 250e3)], "ism868": [(868.3, 1.024e6)],
          "ism915": [(915.0, 1.024e6), (912.6, 1.024e6), (917.4, 1.024e6), (910.6, 1.024e6)],
          "ism315": [(315.0, 1.024e6)], "sec345": [(345.0, 1.024e6)]}
# With a computer that keeps up with it (a Pi 5; a Pi 3 doesn't), the meter band is taken 2.4 MHz at a time instead:
# the meters hop, so a window twice as wide catches twice as many of their messages.
# Every other turn goes to the rest of 902-928, where Landis+Gyr power meters and Badger water meters hop. The windows meet, so nothing is left out.
METERS, REST = (912.4, 914.8, 917.2), (903.2, 919.6, 905.5, 922.0, 907.8, 924.4, 910.1, 926.8)
LISTEN_FAST = {"ism915": [(f, 2.4e6) for k in range(24) for f in (METERS[k % 3], REST[k % 8])]}
NOISE_RMS = 12.0        # what the background is scaled up to, in 8-bit steps
LIVE = ("ism433", "ism315", "sec345", "ism868")      # bands one window covers, so a receiver can stay there and miss nothing
_turn = {}
LEARNED = {"flex": [], "windows": []}      # decoder specs from learned classifiers (unknowns.py), and where they need listening
# Fixed-code remotes (PT2262, EV1527 and their many clones: buttons, doorbells, door and motion sensors) send 24 bits and a sync
# pulse, short = T, long = 3 T, then 31 T of silence, repeated while pressed. T depends on a resistor. rtl_433's own decoders know
# T = 400 us and up; these flex decoders cover 135-400. There's no checksum, so a message has to come FIXED_REPEATS times.
FIXED_T, FIXED_BANDS, FIXED_REPEATS = (160, 208, 270, 350), ("ism433", "ism315"), 3
FIXED_NAMES = {f"airscan-fixed-{t}" for t in FIXED_T}      # exact names: a learned classifier may be called "fixed" something
FIXED = [f"n=airscan-fixed-{t},m=OOK_PWM,s={t},l={3 * t},t={round(0.45 * t)},g={6 * t},r={40 * t},bits=25" for t in FIXED_T]
STD = {"time", "model", "id", "channel", "mod", "freq", "freq1", "freq2", "rssi", "snr", "noise", "protocol"}


OWN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "rtl_433")      # scripts/build-rtl433.sh


def binary():
    return os.environ.get("AIRSCAN_RTL433") or (OWN if os.access(OWN, os.X_OK) else None) or shutil.which("rtl_433")


def available():
    b = binary()
    return bool(b and os.access(b, os.X_OK))


def to_cu8(x, raw=None):
    """8-bit unsigned interleaved I/Q, as rtl_433 reads it."""
    if raw is not None and raw.dtype == np.uint8:     # already the dongle's own cu8 bytes
        return raw.tobytes()
    if raw is not None and raw.dtype != np.uint8 and np.abs(raw).max() <= 128:
        return np.clip(raw.astype(np.int16) + 128, 0, 255).astype(np.uint8).tobytes()
    a = np.empty(2 * len(x), np.float32); a[0::2] = x.real; a[1::2] = x.imag
    return np.clip(np.round(a + 127.5), 0, 255).astype(np.uint8).tobytes()


def fast():
    m = usbutil.pi_model()
    return bool(m) and not any(k in m for k in ("Pi Zero", "Pi 2", "Pi 3", "Pi 4"))


def scale_for(x):
    """How much to amplify this stream for rtl_433. A 900 MHz meter 30 dB over the noise can still be only a few steps of
    an 8-bit dongle's scale (background 1-2 steps rms), and rtl_433's pulse detector drops anything that small: the same
    recording decodes nothing at x1 and x4, and its meters at x8. Never below 1; a loud stream is passed as it is."""
    rms = float(np.sqrt(np.mean(np.abs(x - x.mean()) ** 2) / 2)) if len(x) else 0.0
    return 1.0 if rms <= 0 or rms >= NOISE_RMS / 1.5 else min(32.0, NOISE_RMS / max(rms, 0.4))


def _pick(rates, want):
    r = sorted(rates.items(), key=lambda kv: kv[1])
    return next(((k, v) for k, v in r if v >= want * 0.98), r[-1])


def flex_for(band): return FIXED if band in FIXED_BANDS else ()


def fixed_codes(d):
    """The 24-bit messages a FIXED decoder read, as numbers."""
    out = []
    for r in d.get("rows") or []:
        if r.get("len") != 25: continue
        v = int(r["data"], 16)                         # 25 bits, left-aligned in 28; rtl_433 has short = 1, these chips long = 1
        c = ~(v >> 4) & 0xFFFFFF
        if v >> 3 & 1 and c >> 8 and c & 0xFF and c != 0xFFFFFF: out.append(c)      # a short sync pulse; not a plain pulse train
    return out


def plain(decodes):
    """rtl_433's output with what the FIXED decoders read put like its own Generic-Remote: each code once, if it came often enough.
    Long silences split a press into several lines of output, so they're counted together."""
    out = [d for d in decodes if d.get("model") not in FIXED_NAMES]
    known = {(d.get("id"), d.get("cmd")) for d in out if d.get("model") == "Generic-Remote"}; n, first = Counter(), {}
    for d in decodes:
        if d.get("model") not in FIXED_NAMES: continue
        for c in fixed_codes(d): n[d["model"], c] += 1; first.setdefault(c, d)
    for c, d in first.items():
        if max(n[m, c] for m in FIXED_NAMES) < FIXED_REPEATS or (c >> 8, c & 0xFF) in known: continue
        out.append(dict({k: x for k, x in d.items() if k in STD or k == "ts"}, model="Generic-Remote", id=c >> 8, cmd=c & 0xFF,
                        tristate="".join("0ZX1"[c >> i & 3] for i in range(22, -1, -2))))
    return out


def weak(chunks, fs, fc, known):
    """Sensors rtl_433 missed because they're too weak for it (datamodes/tpms.py), as dicts like its own."""
    n = sum(len(x) for x, _ in chunks); t0 = time.time() - n / fs; out = []; had = {(d.get("model"), str(d.get("id"))) for d in known}
    try: found = tpms.decode(np.concatenate([np.asarray(x, np.complex64) for x, _ in chunks]), fs, fc) if n else []
    except Exception: log.exception("weak sensors at %g MHz", fc); return []
    for d in found:
        if (d["model"], d["id"]) not in had:
            d.pop("summary"); f = d.pop("freq"); out.append(dict(d, ts=t0 + d.pop("t"), freq_mhz=f, source="weak signals"))
    return out


def decode_stream(chunks, fs, fc, timeout=15, flex=()):
    """Feed I/Q chunks [(x, raw)] to rtl_433; returns its decodes (dicts, with ts and absolute freq in MHz). Where the scanner has a
    decoder of its own for weak sensors, that gets the same samples, on a computer that keeps up with it."""
    also = fast() and tpms.covers(fs, fc); kept = []
    p = subprocess.Popen([binary(), "-r", "cu8:-", "-s", str(int(fs)), "-f", str(int(round(fc * 1e6))), "-F", "json",
                          "-M", "level", "-M", "protocol", *(a for s in [*flex, *LEARNED["flex"]] for a in ("-X", s))], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = []

    def reader():
        for line in p.stdout:
            try: d = json.loads(line)
            except ValueError: continue
            d["ts"] = time.time(); out.append(d)
    t = threading.Thread(target=reader, daemon=True); t.start()
    g = None
    try:
        for x, raw in chunks:
            if also: kept.append((x, raw))
            if g is None: g = scale_for(x)            # one factor for the whole stream: a changing one would look like keying
            p.stdin.write(to_cu8(x, raw) if g == 1.0 else to_cu8(x * g))
    except BrokenPipeError:
        pass
    finally:
        try: p.stdin.close()
        except Exception: pass
        try: p.wait(timeout)
        except subprocess.TimeoutExpired: p.kill(); p.wait()
        t.join(5)
    out = plain(out)
    for d in out:
        f = d.get("freq") or d.get("freq1")
        d["freq_mhz"] = float(f) if f else float(fc)
    return out + (weak(kept, fs, fc, out) if also else [])


def learn(rules):
    """Use the decoders of learned classifiers (unknowns.rules()) from now on."""
    import unknowns
    R = [r["rule"] for r in rules if r["rule"].get("flex")]
    LEARNED.update(flex=[unknowns.flex_spec(r) for r in R], windows=[f for r in rules if r["rule"].get("flex") for f in r["confirmed"]])


def extra_windows(band, opts):
    """Listening windows for learned decoders whose signal is in this band but outside the usual windows."""
    import bands
    B = bands.BANDS[band]; out = []
    for f in LEARNED["windows"]:
        if B["f_lo"] <= f <= B["f_hi"] and not any(abs(f - fc) <= 0.4 * fs / 1e6 for fc, fs in opts + out): out.append((round(f + 0.03, 4), 250e3))
    return out


def listen(rx, band, seconds):
    """Tune `rx` to the band's rtl_433 frequency and decode for `seconds`."""
    opts = (LISTEN_FAST if fast() else {}).get(band) or LISTEN[band]; opts = opts + extra_windows(band, opts); i = _turn.get(band, 0); _turn[band] = i + 1
    fc_want, fs_want = opts[i % len(opts)]
    code, fs = _pick(rx.caps.rates, fs_want)
    fc = rx.tune(fc_want)
    return decode_stream(rx.stream(None, code, seconds), fs, fc, flex=flex_for(band))


def live_window(rx, band):
    """(centre MHz, rate code, rate Hz) for staying on a band."""
    fc, fs = LISTEN[band][0]; code, fs = _pick(rx.caps.rates, fs)
    return fc, code, fs


def powers(x, fs):
    """Power in each millisecond."""
    n = int(fs / 1000); k = len(x) // n
    return np.mean(np.abs(x[:k * n].reshape(k, n)) ** 2, axis=1)


def quiet_end(p, ms=100):
    """Whether nothing is being sent at the end of a stream with these powers(): a good place to cut it."""
    return len(p) > ms and float(np.max(p[-ms:])) < 4 * float(np.percentile(p, 20)) + 1e-9


def store(db, device, band, decodes, source="rtl_433"):
    """What a listener returned -> rows. Dicts with a `kind` (aircraft, station...) are decoded.py items; one may name its own `source`."""
    decoded.table(db)
    db.executemany("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)",
                   [decoded.row(device, band, d["kind"], d, source) if d.get("kind") in decoded.KINDS and d["kind"] != "sensor" else
                    (d["ts"], device, band, d.get("source") or source, d["freq_mhz"], d.get("model"), str(d.get("id", d.get("channel", ""))),
                     d.get("rssi"), d.get("snr"), json.dumps({k: v for k, v in d.items() if k not in STD and k not in ("ts", "freq_mhz", "source")}))
                    for d in decodes])
    db.commit()


listen.available = available
listen.titles = {"ism433": ("433 MHz sensors", "Weather stations, doorbells, remotes, some tires"), "ism868": ("868 MHz sensors", "European sensors and alarms"),
                 "ism915": ("915 MHz sensors and meters", "Power and water meters, sensors"), "ism315": ("315 MHz tires and remotes", "Tire pressure sensors of cars, garage remotes"),
                 "sec345": ("345 MHz security sensors", "Door, window and motion sensors")}


def register(api):
    for band in LISTEN:
        api.add_listener(band, "rtl_433", listen)
