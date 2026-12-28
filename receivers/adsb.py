"""Aircraft on 1090 MHz: the listener that turns the receiver's I/Q into aircraft (modes.py, aircraft.py).

An aircraft says where it is twice a second, how fast it goes twice a second and its callsign every 5 s, so a few seconds on
1090 MHz find everything in reach and the callsigns fill in over a few turns. It has a schedule of its own (settings air_s and
air_every_s) instead of a turn among the sensor bands. Needs 2.4 MS/s: an RTL-SDR has it.
"""
import time, logging
import numpy as np
import aircraft, modes

log = logging.getLogger("airscan.adsb")
RATE = 2.4e6
TAIL = 400                        # samples carried over between blocks: a message (120 us) and some room
TRACK = aircraft.Tracker()        # lives as long as the worker, so turns add up


def receive(blocks, fs, tracker, t0=None, on_block=None):
    """Feed blocks of complex samples (or (samples, raw) pairs) to `tracker`. Returns how many messages there were."""
    t0 = time.time() if t0 is None else t0
    n = 0; pos = 0; tail = np.empty(0, np.complex64)
    for b in blocks:
        x = b[0] if isinstance(b, tuple) else b
        x = np.concatenate((tail, x)); start = pos - len(tail); pos += len(x) - len(tail)
        for m in modes.demodulate(x, fs, tracker.known()):
            if m["t"] * fs >= len(x) - TAIL: continue                    # whole in the next block
            tracker.add(m["msg"], t0 + start / fs + m["t"], m["level"], m["snr"]); n += 1
        tail = x[-TAIL:]
        if on_block: on_block()
    return n


def rate(rx):
    return next((k for k, v in rx.caps.rates.items() if abs(v - RATE) < 1), None) or \
        next((k for k, v in sorted(rx.caps.rates.items(), key=lambda kv: kv[1]) if v >= 2e6), None)


def listen(rx, band, seconds):
    code = rate(rx)
    if code is None: return []
    now = time.time(); TRACK.forget(now); TRACK.home = getattr(rx, "home", None)
    fc = rx.tune(modes.FREQ)
    if abs(fc - modes.FREQ) > 0.3: log.warning("asked for %.1f MHz, got %.3f", modes.FREQ, fc)
    receive(rx.stream(None, code, seconds), rx.caps.rates[code], TRACK, now)
    return TRACK.report(now)


listen.title, listen.about = "Aircraft, 1090 MHz", "Position, altitude and callsign of airliners"
listen.schedule = ("air_s", "air_every_s")


def capture(x, fs, fc, raw):
    """For the raw captures of the band."""
    d = modes.decode(x, fs, fc)
    return {"aircraft": d["aircraft"]} if d and d["messages"] else {}


def register(api):
    api.add_listener("adsb", "ADS-B", listen)
    api.add_decoder("adsb", capture)
