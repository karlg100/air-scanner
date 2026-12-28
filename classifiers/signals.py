"""Every other signal in a band, steady or bursty, each measured against its own surroundings and named from the band
plan. Runs last: whatever a more specific classifier explained is already claimed."""
import numpy as np
from . import runs, bandplan

ORDER = 90
MAX = 60
NOT_STEADY = ("remote", "Remote", "TPMS", "sensor", "Sensor", "Z-Wave", "ADS-B", "LoRa")          # these only ever send bursts

SOME_DEVICE = ("remote", "Remote", "sensor", "Sensor", "device")       # what kind of thing uses the frequency, not what this one is


def applies(c):
    return c.band not in ("wifi", "wifi5")


def _w(w):
    return f"{w * 1000:.0f} kHz" if w < 1 else f"{w:.2f} MHz"


def find(c):
    import classify as clf
    S = c.stats; n = c.n; esp = c.band in ("dect", "n41")
    # Bursts stand over the bin's own usual level as well as the local floor; over the floor alone only if it's bursting most of the time, when that
    # usual level is the burst itself. On a line already explained, only what rises above the line.
    busy = (S.hits >= S.hit_thr).mean(0) > 0.5
    hits = np.where(c.lines, S.jump, np.where(busy, S.hits, np.minimum(S.hits, S.jump)))
    H = hits >= S.hit_thr
    hop = [(d["lo"], d["hi"]) for d in c.dets if d["kind"] in ("hop", "meter", "lora")]
    own = []
    count = H.sum(0)
    need = max(2, int(np.ceil(0.02 * n)))
    strong = (hits >= max(12.0, 2 * S.hit_thr))
    once = strong & (np.roll(strong, 1, 1) | np.roll(strong, -1, 1))        # one sweep is enough if it's loud and more than one bin
    steady = (S.level >= S.level_thr) & (S.quiet >= 0.35 * S.level) & ~c.lines
    burst = (count >= need) | (once.any(0) if c.step <= 0.05 else False)
    # the profile that peaks are read from: the average for steady signals, the level bursts reach for the others
    reach = np.where(burst, np.where(H, hits, 0).max(0), 0.0)
    prof = np.maximum(np.where(steady, S.level, 0), reach)
    out = []
    for r0 in runs(np.flatnonzero(steady | burst), 2):
        for r in clf._split_peaks(r0, prof, c.chan, c.step, dip=3.0 if steady[r0].any() else 6.0):
            lo, hi = float(c.f[r[0]]) - c.step / 2, float(c.f[r[-1]]) + c.step / 2
            if c.is_claimed(lo, hi): continue
            k = r[int(np.argmax(prof[r]))]; fpk = float(c.f[k]); on = float((hits[:, r].max(1) >= S.hit_thr).mean())
            always = bool(steady[r].any() and S.level[r].max() >= S.level_thr)
            lev = float(S.level[r].max()) if always else float(prof[k])
            near = r[prof[r] >= prof[k] - 10]; w = (near[-1] - near[0] + 1) * c.step
            if always: on = 1.0
            elif any(a <= fpk <= b for a, b in hop) and on < 0.3: continue           # one of the hopping network's channels
            if esp:
                if always:
                    if w <= 1.5 and lev >= 4: own.append((lev, fpk))
                    continue
                if on < 0.05 or w > 3 or (c.band == "n41" and (fpk < 2546 or w < 1.5)): continue     # Wi-Fi leaking in, or beats with the tuning
            d = name(c, fpk, lo, hi, w, lev, always, on)
            if d is None: continue
            label, kind, conf, note = d
            seen = "always on" if always else f"bursts, in {on * 100:.0f}% of sweeps" if on * n >= 1.5 else "one burst"
            out.append(c.det(kind, label, lo, hi, conf, f"{note}{lev:.0f} dB over its surroundings at {fpk:.3f} MHz, {_w(w)} wide, {seen}",
                             peak_db=round(lev, 1), duty=round(on, 2), claims=False,
                             **(dict(guess=True) if kind == "known" and not always and any(t in label for t in SOME_DEVICE) else {})))
    if own:
        lev, fpk = max(own)
        out.append(c.det("spur", f"{len(own)} steady line{'s' if len(own) > 1 else ''}, probably the receiver's own", min(f for _, f in own) - 0.5, max(f for _, f in own) + 0.5,
                         "possible", f"at {', '.join(f'{f:.1f}' for _, f in sorted(own, key=lambda o: o[1]))} MHz, the strongest {lev:.0f} dB over its surroundings. "
                         "Phones and cell towers don't send bare steady carriers", peak_db=round(lev, 1), claims=False))
    out.sort(key=lambda d: -d["peak_db"])
    return out[:MAX]


def name(c, f, lo, hi, w, lev, always, on):
    """(label, kind, confidence, note) or None to leave it out."""
    import classify as clf
    hit = bandplan.lookup(c.expected, f, c.step)
    if hit and hit[2].startswith("FM station"):
        if always and lev >= 10 and w < 0.1: hit = None                      # far too narrow for its strength
        else:
            if c.region == "US":                                             # US stations sit on odd tenths
                near = 87.9 + 0.2 * round((f - 87.9) / 0.2)
                if abs(near - f) > 0.06 and lev < 4: return None             # a ripple between channels
                f = near
            if not always and on < 0.5: return None                          # stations don't come and go
    if hit and "NOAA Weather Radio" in hit[2] and not always:               # those never stop talking
        return ("Unidentified signal (bursts)", "unknown_burst", "possible", "on a weather-radio channel, but those transmit all the time; ")
    if hit:
        label = clf._fill(hit[2], f, (lo + hi) / 2)
        conf = "possible" if label.endswith("?") else "likely" if (always and lev >= 3) or (not always and on >= 0.05) else "possible"
        if always and lev < 3 and any(t in label for t in NOT_STEADY): return None
        if always and any(t in label for t in NOT_STEADY):
            return ("Continuous narrowband carrier", "cw", "likely", "remotes and sensors only send short bursts, so not one of those; ")
        return (label, "known", conf, f"{hit[3]}; " if hit[3] else "")
    if always and lev < 3: return None                                        # a ripple as likely as a signal
    if always and w <= max(0.05, 4 * c.step): return ("Continuous narrowband carrier", "cw", "likely", "")
    if always: return ("Unidentified steady signal", "unknown_burst", "possible", "")
    return ("Unidentified signal (bursts)", "unknown_burst", "possible", "")
