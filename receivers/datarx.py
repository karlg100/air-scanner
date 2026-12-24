"""Listeners for data signals the scanner decodes itself (datamodes/): ham position reports, weather balloons, pager
transmitters and ships. Each takes a turn like rtl_433 does and stores what it decoded in the same table.

Turns are shared by everything a receiver listens to, so these take fewer: every_s is the least time between two turns, and
weather balloons are only listened for in the hours after the launches. Weather radio alerts aren't here: the header lasts
six seconds and a turn would nearly always miss it. It's read whenever the station is played or recorded (same.Watch)."""
import time
import numpy as np
import datamodes
from datamodes import aprs, sonde, pager, lora, ais
from receivers.rtl433 import _pick, fast

LOOK_S = 2.5                                     # the wide windows are taken in looks this long: 2.4 MS/s adds up in memory


def collect(rx, fc, rate, seconds):
    """-> (samples, sample rate, the frequency it's really tuned to)"""
    code, fs = _pick(rx.caps.rates, rate); fc = rx.tune(fc)
    X = [np.asarray(x, np.complex64) for x, _ in rx.stream(None, code, seconds)]
    return (np.concatenate(X) if X else np.zeros(0, np.complex64)), fs, fc


def _listener(module, windows, rate, look_s=None, every_s=0, available=None):
    turn = [0]                                   # which window is next, over all turns

    def listen(rx, band, seconds):
        out = []; each = look_s or seconds; n = max(1, round(seconds / each))
        for i in range(n):
            w = windows[turn[0] % len(windows)]; turn[0] += 1
            t0 = time.time(); x, fs, fc = collect(rx, w, rate, each)
            if len(x) < 0.1 * fs: continue
            for d in module.decode(x, fs, fc):
                f = d.pop("freq"); out.append(dict(d, ts=t0 + float(d.pop("t", 0)), freq_mhz=round(float(f), 5)))
        return out
    listen.every_s = every_s
    if available: listen.available = available
    return listen


def balloons_up(now=None):
    """Weather services launch at about 23 and 11 UTC, and a flight lasts some two hours; it's heard for a while after."""
    return time.gmtime(now if now is not None else time.time()).tm_hour in (23, 0, 1, 2, 11, 12, 13, 14)


# Every other look is at Meshtastic's default channel (906.875 MHz), the others go round its other speeds and LoRaWAN's channels.
LORA = [f for other in (903.3, 913.6, 911.2, 909.0, 924.4, 919.8) for f in (906.6, other)]

LISTENERS = [
    ("ham2m", "APRS", _listener(aprs, [144.34], 250e3)),
    ("sonde", "RS41", _listener(sonde, [401.1, 403.0, 404.9], 2.4e6, LOOK_S, every_s=600, available=balloons_up)),
    ("pager", "pagers", _listener(pager, [929.95, 931.05], 2.4e6, LOOK_S, every_s=1800)),
    ("ism915", "LoRa", _listener(lora, LORA, 2.4e6, 5.0, every_s=180, available=fast)),        # a Pi 5 works through 5 s in about 3
    ("marine", "AIS", _listener(ais, [162.0], 250e3, every_s=600)),
]


def register(api):
    for band, name, fn in LISTENERS: api.add_listener(band, name, fn)


def identify(rx, fc, rate_code, seconds=4.0):
    """Unknown signals: every decoder on a few seconds around fc (the receiver is already tuned and set). -> [dict]"""
    fs = rx.caps.rates[rate_code]
    X = [np.asarray(x, np.complex64) for x, _ in rx.stream(None, rate_code, seconds)]
    return datamodes.decode_any(np.concatenate(X), fs, fc) if X else []
