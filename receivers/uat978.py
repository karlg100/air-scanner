"""Aircraft on 978 MHz (US): small aircraft that don't use 1090 MHz, and the weather ground stations send to pilots (uat.py).

They join the aircraft from 1090 MHz in the same tracker, so one that is heard on both is one aircraft. An aircraft sends once a
second and always with its position, so 3 s now and then are enough. Needs 2.4 MS/s like 1090 MHz, and belongs to the same band.
"""
import time
import numpy as np
import uat
from receivers import adsb

TAIL = 10700                      # samples carried over between blocks: a ground station's message takes 4.3 ms
SEEN = {}                         # report -> its text, so that each is stored once and again when it changes
SEEN_MAX = 5000


def receive(blocks, fs, tracker, t0):
    """Feed blocks of complex samples to `tracker`. Returns (messages from aircraft, [ground stations' messages, decoded])."""
    n = 0; ground = []; pos = 0; tail = np.empty(0, np.complex64); done = -1.0
    for b in blocks:
        x = np.concatenate((tail, b[0] if isinstance(b, tuple) else b)); start = pos - len(tail); pos += len(x) - len(tail)
        for m in uat.demodulate(x, fs):
            if m["t"] * fs >= len(x) - TAIL or start / fs + m["t"] < done: continue          # whole in the next block, or had already
            t = start / fs + m["t"]; done = start / fs + m["end"] - 1e-5
            if len(m["msg"]) == 432: ground.append(dict(uat.ground(m["msg"]), t=t0 + t, level=m["level"]))
            else: tracker.say(uat.parse(m["msg"]), t0 + t, m["level"], uat.FREQ); n += 1
        tail = x[-TAIL:]
    return n, ground


def weather(ground):
    """What to store for the ground stations' messages: each new or changed report, and each station itself."""
    out = []; sites = {}
    for g in ground:
        for text in g["texts"]:
            r = uat.report(text); key = f"{r['kind']} {r['station']}"
            if r["kind"] == "PIREP": key = text[:60]                      # one airport can have several
            if SEEN.get(key) == text: continue
            SEEN.pop(key, None); SEEN[key] = text
            while len(SEEN) > SEEN_MAX: del SEEN[next(iter(SEEN))]
            out.append(dict(ts=g["t"], freq_mhz=uat.FREQ, kind="flight weather", model="Flight weather", id=key, title=r["title"], line=r["line"], rssi=g["level"],
                            fields=dict(r["fields"], Report=text), data=dict(report=r["kind"], station=r["station"], text=text)))
        if g["pos"]:
            s = sites.setdefault(tuple(round(v, 3) for v in g["pos"]), dict(n=0)); s["n"] += 1; s.update(t=g["t"], level=g["level"])
    for (la, lo), s in sites.items():
        out.append(dict(ts=s["t"], freq_mhz=uat.FREQ, kind="flight weather", model="Flight weather station", id=f"station {la:.3f},{lo:.3f}", title="Flight weather station",
                        line="sends weather and traffic to pilots", rssi=s["level"], lat=la, lon=lo, fields={"Position": f"{la:.3f}, {lo:.3f}", "Messages": s["n"]},
                        data=dict(messages=s["n"])))
    return out


def listen(rx, band, seconds):
    code = adsb.rate(rx)
    if code is None: return []
    now = time.time(); adsb.TRACK.forget(now); rx.tune(uat.FREQ)
    n, ground = receive(rx.stream(None, code, seconds), rx.caps.rates[code], adsb.TRACK, now)
    return [a for a in adsb.TRACK.report(now, 1) if a["freq_mhz"] == uat.FREQ] + weather(ground)


listen.title, listen.about = "Aircraft, 978 MHz", "Small aircraft, and weather for pilots (US)"
listen.schedule = ("uat_s", "uat_every_s")


def register(api):
    api.add_listener("adsb", "UAT", listen)
