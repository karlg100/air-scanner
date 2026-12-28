"""Lightning: the static crashes of a storm within roughly line of sight, heard at VHF.

A flash is not one click. Leaders and return strokes throw off thousands of microsecond impulses, bunched unevenly over
a tenth of a second to a second or so, and each covers every frequency at once. That is what this looks for: the whole
passband rising together (a transmitter only lifts its own part of it), in an uneven cluster that lasts as long as a
flash does. What else makes impulses in a house is told apart by its timing: light switches and relays are over in a few
milliseconds, dimmers and motors follow the mains or never stop, switching supplies tick evenly, and the Pi's own
touchscreen is one solid block at a moment it reports itself (screenctl.redraws).

It is a listener like rtl_433 (receivers/rtl433.py), on the band "lightning": the dongle has to stay on one frequency
for a while, since a sweep passes in a tenth of a second. It listens lightning_s seconds every lightning_every_s, and
every STORM_EVERY_S for STORM_S after a flash. A receiver that sweeps other bands too therefore misses most flashes;
what it can tell is that a storm is near. One flash alone is called "possible": see storm().
"""
import json, logging, os, sqlite3, time
import numpy as np
import screenctl

log = logging.getLogger("airscan.lightning")

BAND = "lightning"
STORM_EVERY_S, STORM_S, STORM_GAP_S = 20, 1200, 1800
N = 32                          # samples per look: 13 us at 2.4 MS/s
THR_DB = 7.0                    # how far the middle of the passband must rise over its own noise, at least
OVER_DB = 3.0                   # and over what the house's own impulses reach in the quieter moments
SLOT_S = 1e-3                   # activity is judged per millisecond
GAP_S = 0.15                    # return strokes follow each other within this
MIN_S, MAX_S, MIN_SLOTS = 0.03, 2.0, 8
SCREEN_S = 0.13                 # one touchscreen redraw
KEEP = 3                        # listening turns with a flash whose raw I/Q is kept, 48 MB each
_win = np.hanning(N + 1)[:N].astype(np.float32)
_keep = np.r_[3:15, 18:30]      # bins used, after fftshift: not the filter's edges, not the DC spike


def looks(x):
    """How far the passband as a whole stands over its usual level, per half-overlapped look of N samples.
    -> (rise as a power ratio, the usual level of each bin)"""
    n = (len(x) - N) // (N // 2) + 1
    if n < 64: return np.zeros(0, np.float32), None
    f = np.lib.stride_tricks.sliding_window_view(x, N)[::N // 2][:n] * _win
    s = np.fft.fftshift(np.fft.fft(f, axis=1), axes=1)[:, _keep]
    p = s.real ** 2 + s.imag ** 2
    usual = np.median(p, 0) + 1e-9
    return np.partition(p / usual, len(_keep) // 2, axis=1)[:, len(_keep) // 2].astype(np.float32), usual


def between_ticks(rise, k):
    """Leave out the part of every millisecond in which the computer itself is noisy. USB moves data in 1 ms frames, and the
    burst of noise that makes comes at the same moment of each (measured beside a Pi 5 at 53 MHz: 45% of the time, 9 dB up).
    k: looks per millisecond. The rest is measured against its own, much lower, level."""
    m = len(rise) // k
    if m < 16: return rise
    usual = np.median(rise[:m * k].reshape(m, k), 0)
    ok = usual <= 1.5 * np.percentile(usual, 20)
    ok = np.all([np.roll(ok, d) for d in range(-3, 4)], 0)                     # the edges wander a little
    if ok.sum() < k // 4: return rise
    ph = np.arange(len(rise)) % k
    return np.where(ok[ph], rise / usual[ph], 1e-3).astype(np.float32)


def in_step(hit, heard):
    """Which milliseconds only repeat their neighbours: impulses that keep to one part of every millisecond are USB transfers
    too, ones that come and go (10 to 20 ms at a time beside a Pi 5, or a single tick now and then). Lightning keeps no such time.
    hit, heard: milliseconds x looks, where one stands out and where the Pi's usual noise lets us listen at all."""
    m, k = hit.shape; per = np.minimum(hit.sum(1), 4); out = np.zeros(m, bool)        # a busy millisecond counts for no more than four
    for w in (5, 12, 32):
        for a in range(0, max(1, m - w // 2), w // 2):
            p = per[a:a + w]; n = int(p.sum() - p.max())                              # those that had to fit in with the busiest one
            if n < 2: continue
            ear = heard[a:a + w].mean(0) > 0.5; at = np.flatnonzero(hit[a:a + w].any(0) & ear); K = int(ear.sum())
            if not len(at) or K < 8: continue
            pos = np.cumsum(ear)[at]; arc = 1 - (np.diff(np.r_[pos, pos[0] + K]).max() - 1) / K      # the part of a millisecond that holds them all
            if 4 * arc ** n < 0.003: out[a:a + w] |= p > 0                            # by chance, this rarely
    return out


class Detector:
    """Feed it I/Q as it arrives; result() then says what the impulses were."""

    def __init__(self, fs):
        self.fs, self.hop = fs, N // 2 / fs
        self.rise, self.usual, self.n, self.clipped, self.rest = [], [], 0, 0, np.zeros(0, np.complex64)

    def feed(self, x, raw=None):
        self.n += len(x)
        self.clipped += int((np.maximum(np.abs(x.real), np.abs(x.imag)) >= 126).sum())
        x = np.concatenate([self.rest, x]); r, u = looks(x)
        if u is None: self.rest = x; return
        self.rest = x[len(r) * (N // 2):]
        k = int(round(1e-3 / self.hop))
        self.rise.append(between_ticks(r, k)); self.usual.append(u)

    def slots(self):
        """Per millisecond: the strongest rise in dB, how many looks were over the threshold; and the threshold.

        Switching supplies make impulses all day long, so the noise has a long tail: the threshold sits above what one
        millisecond in a hundred reaches in the quieter blocks."""
        U = np.stack(self.usual); quiet = np.percentile(U, 20, axis=0)          # a flash can fill a whole block and raise its median
        lift = np.median(U / quiet, axis=1)
        r = np.concatenate([a * max(1.0, l) for a, l in zip(self.rise, lift)])
        k = max(1, int(round(SLOT_S / self.hop))); m = len(r) // k
        r = r[:m * k].reshape(m, k); r[in_step(r > 10 ** (THR_DB / 10), r > 2e-3)] = 1e-3; db = 10 * np.log10(r.max(1) + 1e-9)
        b = max(1, m // 100)                                                   # 0.1 s and up
        tail = np.array([np.percentile(q, 99) for q in np.array_split(db, max(1, m // b))])
        self.thr = max(THR_DB, float(np.percentile(tail, 25)) + OVER_DB)
        self.hit = r > 10 ** (self.thr / 10)                                    # which looks stood out, for tools/lightning_check.py
        return db, self.hit.sum(1), k

    def result(self, t0=0.0, redraws=()):
        """-> dict(flashes=[...], rejected={reason: count}, seconds, clipped_pct, busy_pct). t0: when the first sample was heard."""
        out = dict(flashes=[], rejected={}, seconds=round(self.n / self.fs, 1), clipped_pct=round(100 * self.clipped / max(1, self.n), 2), busy_pct=0.0)
        if not self.rise: return out
        db, hits, k = self.slots(); dt = k * self.hop; out["threshold_db"] = round(self.thr, 1)
        on = np.flatnonzero(hits); out["busy_pct"] = round(100 * len(on) / max(1, len(db)), 2)
        if not len(on): return out
        C = []
        for c in np.split(on, np.flatnonzero(np.diff(on) * dt > GAP_S) + 1):
            why = reject(c, db, hits, dt, len(db), t0, redraws)
            C.append((c, why))
        starts = np.array([c[0] * dt for c, w in C if w is None])
        if len(starts) >= 4 and np.std(np.diff(starts)) < 0.1 * np.mean(np.diff(starts)):       # a fence or a machine keeps time; storms don't
            C = [(c, w or "regular") for c, w in C]
        for c, why in C:
            if why: out["rejected"][why] = out["rejected"].get(why, 0) + 1; continue
            g = np.split(c, np.flatnonzero(np.diff(c) * dt > 0.012) + 1)
            out["flashes"].append(dict(ts=float(t0 + c[0] * dt), duration_s=round(float((c[-1] - c[0] + 1) * dt), 3), impulses=int(hits[c].sum()),
                                       bursts=len(g), peak_db=round(float(db[c].max()), 1)))
        return out


def reject(c, db, hits, dt, total, t0, redraws):
    """Why this cluster of active milliseconds isn't a flash; None if it could be."""
    a, b = c[0] * dt, (c[-1] + 1) * dt
    if any(t0 + a < r + SCREEN_S + 0.1 and t0 + b > r - 0.1 for r in redraws): return "touchscreen"
    if b - a < MIN_S or len(c) < MIN_SLOTS: return "click"
    if len(c) < 16 and (np.diff(c) > 1).sum() < 2: return "click"                             # one or two short lumps, not the scattered crackle of a leader
    if b - a > MAX_S: return "continuous"
    if c[0] == 0 or c[-1] >= total - 1: return "cut off"                                      # began before or ends after we listened: can't be judged
    if hits[c].sum() < 3 * ((np.diff(c) > 1).sum() + 1): return "scattered"                    # single impulses here and there; a stroke is a bunch of them
    if len(c) > 0.9 * (b - a) / dt and np.std(db[c]) < 1.5: return "solid block"
    g = np.array([s[0] for s in np.split(c, np.flatnonzero(np.diff(c) > 2) + 1)]) * dt
    if len(g) >= 6:
        for hz in (100, 120):                                                                 # twice the mains frequency
            if abs(np.mean(np.exp(2j * np.pi * hz * g))) > 0.75: return "mains"
        d = np.diff(g)
        if np.std(d) < 0.2 * np.mean(d): return "regular"
    return None


def storm(flashes, now):
    """What the flashes of the last half hour amount to: None, or dict(level, line, since, last, n)."""
    F = sorted((f for f in flashes if now - STORM_GAP_S <= f["ts"] <= now + 5), key=lambda f: f["ts"])
    if not F: return None
    n = len(F); turns = len({int(f.get("turn") or f["ts"] // 60) for f in F})
    level = "likely" if n >= 3 and turns >= 2 else "possible"
    line = f"{n} flash{'es' if n > 1 else ''} heard in {max(1, round((F[-1]['ts'] - F[0]['ts']) / 60))} min"
    if n >= 6:
        h = n // 2; d = np.median([f["peak_db"] for f in F[-h:]]) - np.median([f["peak_db"] for f in F[:h]])
        if abs(d) >= 4: line += ", getting " + ("stronger" if d > 0 else "weaker")
    return dict(level=level, line=line, since=F[0]["ts"], last=F[-1]["ts"], n=n)


# ---- the listener ----
GAINS = (49.6, 42, 36, 30, 20, 10)
LOUD_RMS = 12.0                 # 8-bit steps: leaves 18 dB for the crashes themselves


def _set_gain(rx):
    """The highest gain that leaves the converter room: a crash that clips still counts, but one buried under a clipped
    FM station doesn't."""
    if getattr(rx, "gain", None) is None: return
    for g in GAINS:
        rx.set_gain(g)
        x, _, _ = rx.capture_iq(None, _rate(rx)[0], 65536)
        if x is None or float(np.sqrt(np.mean(np.abs(x) ** 2) / 2)) < LOUD_RMS: return


def _rate(rx):
    """The fastest rate up to 2.4 MS/s (an impulse stands further out in a wider band), half that on a slower Pi."""
    from receivers import rtl433
    r = sorted(rx.caps.rates.items(), key=lambda kv: kv[1])
    top = 2.4e6 if rtl433.fast() else 1.1e6
    return next((kv for kv in reversed(r) if kv[1] <= top * 1.01), r[0])


def listen(rx, band, seconds):
    """Listen for `seconds`; returns one item per flash. What else was heard goes to the log, for checking on false alarms."""
    import bands
    B = bands.BANDS[band]; code, fs = _rate(rx)
    fc = rx.tune((B["f_lo"] + B["f_hi"]) / 2); _set_gain(rx)
    d = Detector(fs); t0 = None; kept = []
    for x, raw in rx.stream(None, code, seconds):
        if t0 is None: t0 = time.time() - len(x) / fs
        d.feed(x); kept.append(raw)
    if t0 is None: return []
    r = d.result(t0, screenctl.redraws(t0 - 1, time.time()))
    listen.last = dict(r, ts=t0, gain=getattr(rx, "gain", None), mhz=fc)
    log.info("lightning: %d flash(es) in %.0f s at %.1f MHz, gain %s, threshold %s dB; not lightning: %s", len(r["flashes"]), r["seconds"], fc,
             getattr(rx, "gain", None), r.get("threshold_db"), ", ".join(f"{k} {v}" for k, v in sorted(r["rejected"].items())) or "nothing")
    if r["flashes"]:
        try: keep(kept, dict(listen.last, fs=fs))
        except OSError as e: log.warning("lightning: couldn't keep the recording: %s", e)
    return [dict(f, freq_mhz=float(fc), turn=int(t0)) for f in r["flashes"]]


def keep(raw, about):
    """Keep the raw I/Q of the last few turns with a flash in data/lightning, to tell false alarms from the real thing
    afterwards (tools/lightning_check.py replays them)."""
    if not raw or any(b is None for b in raw): return
    folder = os.path.join(os.path.dirname(os.environ.get("AIRSCAN_DB", os.path.expanduser("~/air-scanner/data/airscan.db"))), "lightning")
    os.makedirs(folder, exist_ok=True); name = os.path.join(folder, time.strftime("%Y%m%d-%H%M%S", time.gmtime(about["ts"])))
    for old in sorted(f for f in os.listdir(folder) if f.endswith(".cu8"))[:-(KEEP - 1)]:
        for ext in (".cu8", ".json"):
            try: os.remove(os.path.join(folder, old[:-4] + ext))
            except FileNotFoundError: pass
    with open(name + ".cu8", "wb") as f:
        for b in raw: f.write(np.asarray(b, np.uint8).tobytes())
    with open(name + ".json", "w") as f: json.dump(about, f, default=float)


def recent(db, since):
    """Flashes stored since then, oldest first."""
    try: rows = db.execute("SELECT ts, dev_id, data FROM decodes WHERE band = ? AND source = 'lightning' AND ts >= ? ORDER BY ts", (BAND, since)).fetchall()
    except sqlite3.OperationalError: return []
    return [dict(json.loads(d or "{}").get("data") or {}, ts=t, storm=i) for t, i, d in rows]


def every(db, usual):
    """Seconds between listening turns: often while flashes are being heard."""
    return min(usual, STORM_EVERY_S) if recent(db, time.time() - STORM_S) else usual


def store(db, device, band, flashes, source="lightning"):
    """Each flash is a row; the flashes of one storm share an id. A tag on the timeline says when a storm is first
    suspected, and when more flashes make it likely."""
    import decoded
    if not flashes: return
    now = flashes[-1]["ts"]; old = recent(db, now - STORM_GAP_S); before = storm(old, now); s = storm(old + flashes, now)
    sid = old[-1]["storm"] if old else time.strftime("%Y%m%d-%H%M%S", time.gmtime(flashes[0]["ts"]))
    decoded.store(db, device, band, source, [dict(
        ts=f["ts"], freq_mhz=f["freq_mhz"], id=sid, title="Lightning", line=s["line"], confidence=s["level"],
        fields={"Duration": f"{f['duration_s']:.2f} s", "Impulses": f["impulses"], "Bursts": f["bursts"], "Strength": f"{f['peak_db']:.0f} dB over the noise"},
        data=dict(turn=f["turn"], peak_db=f["peak_db"])) for f in flashes])
    if not before or before["level"] != s["level"]:
        text = "Lightning likely nearby: " + s["line"] if s["level"] == "likely" else "Possible lightning: a flash-like crash at 53 MHz"
        db.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)", (now, text, time.time(), "system"))
    db.commit()


listen.title, listen.about = "Lightning", "Flashes heard as static at 53 MHz"
listen.schedule = ("lightning_s", "lightning_every_s")
listen.gain = "own"
listen.every = every
listen.store = store
listen.last = None


def register(api):
    api.add_listener(BAND, "lightning", listen)
