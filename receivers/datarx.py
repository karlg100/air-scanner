"""Listeners for data signals the scanner decodes itself (datamodes/): ham position reports, weather balloons, pager
transmitters, ships and airliners' text messages. Each takes a turn like rtl_433 does and stores what it decoded in the same table.

Turns are shared by everything a receiver listens to, so these take fewer: every_s is the least time between two turns, and
weather balloons are only listened for in the hours after the launches. Weather radio alerts aren't here: the header lasts
six seconds and a turn would nearly always miss it. It's read whenever the station is played or recorded (same.Watch)."""
import time
import numpy as np
import datamodes
from datamodes import aprs, sonde, pager, lora, ais, acars
from receivers.rtl433 import _pick, fast

LOOK_S = 2.5                                     # the wide windows are taken in looks this long: 2.4 MS/s adds up in memory


def record(rx, fc, rate, seconds):
    """-> (samples: the receiver's own bytes if it has them, sample rate, the frequency it's really tuned to, when it began)"""
    code, fs = _pick(rx.caps.rates, rate); fc = rx.tune(fc); t0 = time.time()
    X = [raw if raw is not None and raw.dtype == np.uint8 else np.asarray(x, np.complex64) for x, raw in rx.stream(None, code, seconds)]
    return (np.concatenate(X) if X else np.zeros(0, np.complex64)), fs, fc, t0


def samples(rec):
    if rec.dtype != np.uint8: return rec
    a = rec.reshape(-1)[:rec.size // 2 * 2].astype(np.float32) - 127.5
    return a.view(np.complex64)


def _listener(module, windows, rate, look_s=None, every_s=0, available=None, schedule=None, title=None, about=""):
    """fn(rx, band, seconds, state) records, fn.decode(recordings, state) decodes in the decoder process while the receiver sweeps on."""
    def listen(rx, band, seconds, state=None):
        state = state if state is not None else {}; each = look_s or seconds; out = []
        for _ in range(max(1, round(seconds / each))):
            i = int(state.get("turn", 0)); state["turn"] = i + 1
            out.append(record(rx, windows[i % len(windows)], rate, each))
        return out

    def decode(recs, state=None):
        out = []
        for rec, fs, fc, t0 in recs:
            x = samples(rec)
            if len(x) < 0.1 * fs: continue
            for d in module.decode(x, fs, fc):
                f = d.pop("freq"); out.append(dict(d, ts=t0 + float(d.pop("t", 0)), freq_mhz=round(float(f), 5)))
        return out
    listen.decode = decode; listen.every_s = every_s; listen.title, listen.about = title, about
    if available: listen.available = available
    if schedule: listen.schedule = schedule
    return listen


def balloons_up(now=None):
    """Weather services launch at about 23 and 11 UTC, and a flight lasts some two hours; it's heard for a while after."""
    return time.gmtime(now if now is not None else time.time()).tm_hour in (23, 0, 1, 2, 11, 12, 13, 14)


# Every other look is at Meshtastic's default channel (906.875 MHz), the others go round its other speeds and LoRaWAN's channels.
LORA = [f for other in (903.3, 913.8, 911.4, 919.8, 909.0, 904.9, 915.5, 924.1, 926.0, 927.1) for f in (906.6, other)]

# ACARS channels lie further apart than one recording is wide: every other look has the busiest ones (129.525-131.825 MHz), the others go
# to 136.65-136.85 and 129.125-131.125 MHz. None is tuned right to a channel, where a dongle has a spike of its own.
ACARS = [130.7, 136.72, 130.7, 130.25]

LISTENERS = [
    ("ham2m", "APRS", _listener(aprs, [144.34], 250e3, title="Amateur radio positions, 2 m", about="APRS: vehicles, weather stations, messages")),
    ("sonde", "RS41", _listener(sonde, [401.1, 403.0, 404.9], 2.4e6, LOOK_S, every_s=600, available=balloons_up, title="Weather balloons", about="Radiosondes near 403 MHz, around launch times")),
    ("pager", "pagers", _listener(pager, [929.95, 931.05], 2.4e6, LOOK_S, every_s=1800, title="Pagers", about="Hospital, restaurant and service pages at 929 to 932 MHz")),
    ("ism915", "LoRa", _listener(lora, LORA, 2.4e6, 5.0, every_s=180, available=fast, title="LoRa, 915 MHz", about="Meshtastic and LoRaWAN nodes")),
    ("marine", "AIS", _listener(ais, [162.0], 250e3, every_s=600, title="Ships", about="AIS at 162 MHz: position, name, course")),
    ("airband", "ACARS", _listener(acars, ACARS, 2.4e6, LOOK_S, schedule=("acars_s", "acars_every_s"), title="Airliner text messages", about="ACARS near 131 and 136.7 MHz")),
]


def register(api):
    for band, name, fn in LISTENERS: api.add_listener(band, name, fn)


def identify(rx, fc, rate_code, seconds=4.0):
    """Unknown signals: every decoder on a few seconds around fc (the receiver is already tuned and set). -> [dict]"""
    fs = rx.caps.rates[rate_code]
    X = [np.asarray(x, np.complex64) for x, _ in rx.stream(None, rate_code, seconds)]
    return datamodes.decode_any(np.concatenate(X), fs, fc) if X else []
