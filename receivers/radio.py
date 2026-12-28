"""Broadcast radio stations on the FM band: who they are and what's playing, from RDS (rds.py) and HD Radio (nrsc5).

One turn records a couple of MHz for some seconds and gives the receiver back; the decoder process then takes every
station in the recording apart. So ten turns cover the whole band, however many stations there are.

HD Radio (NRSC-5, the digital signal either side of a US station) is decoded by nrsc5 (github.com/theori-io/nrsc5,
GPL-3), a separate program like rtl_433: nothing of it is linked in, and without it RDS still works.
scripts/install-nrsc5.sh builds it. AIRSCAN_NRSC5 points at another binary. Which channels and programme types
apply follows from the scanner's location (place()); AIRSCAN_RADIO_REGION=us or eu overrides that.
"""
import logging, os, pickle, re, shutil, subprocess, time

import numpy as np

import rds
from receivers import fmlist, usbutil
from receivers.rtl433 import fast

log = logging.getLogger("airscan.radio")
REGION = os.environ.get("AIRSCAN_RADIO_REGION", "").lower()
US = REGION != "eu"              # until place() knows better
FS_RDS, FS_HD = 240e3, 1488375 / 2
MIN_S = 12.0                     # a 64-character text takes about 5 s to send, and it has to come twice
SPAN = 2.0                       # MHz of stations taken from one tuning at 2.4 MS/s
PILOT_MIN = -6.0                 # dB: weaker than this it's noise, which reaches about -9
PILOT_RDS = 8.0                  # dB: weaker than this, only the call sign can come through
MAX_WEAK = 5                     # weak stations read from one recording, the strongest first
PILOT_HD = 15.0                  # dB: HD Radio needs a stronger signal
WEAK_HALF = 70e3                 # Hz: half the width a weak station is received with (less noise, a little distortion)
WEAK_KEEP_S = 12 * 3600          # what recordings of a weak station say is added up for this long
_weak = {}                       # channel -> dict(w=rds.Weak, rep=rds.Repeats, t0=, t=), in the decoder process
NAME_SHARE = 0.4                 # of the time: less, and a weak station's name may be a piece of a ticker
KEEP_EVERY_S = 1800; KEEP_FORMAT = 1; _kept_at = [None]      # saved this often for the next start (2 or 3 MB); the format goes up when Weak or Repeats change
LONG_S, LONG_TURN = 60.0, 3      # every third turn stays on one weak station this long: a text takes many repeats
LONG_OFF = 250e3                 # Hz: how far beside the station such a recording is centred
LONG_MIN, PILOT_LONG = 2.0, 25.0 # dB: weaker than this a longer look doesn't help either; stronger ones don't need it
BLANKS = 8                       # long recordings of a station without an answer before it's looked at less often
TEXT_KEEP_S = 150                # recordings this close together may add up to one text
EMPTY_EVERY = 6                  # a part of the band with no stations is looked at again every so many rounds


def place(home):
    """Choose between North America's FM band (200 kHz channels, RBDS, HD Radio) and everyone else's from the scanner's (lat, lon).
    Without a location it stays at North America's. In both processes: one records, the other decodes."""
    global US
    US = REGION != "eu" if REGION in ("us", "eu") else home is None or (home[0] > 14 and -170 <= home[1] <= -50)


def available():
    """A Pi 5, or any other computer; the older Pis are too slow."""
    return fast() or not usbutil.pi_model()


def nrsc5(): return os.environ.get("AIRSCAN_NRSC5") or shutil.which("nrsc5")


def channels(lo, hi):
    """The band's channels (MHz): 88.1, 88.3 ... 107.9 in North America, every 100 kHz elsewhere."""
    return [round(88.1 + 0.2 * i, 1) for i in range(100)] if US else [round(87.6 + 0.1 * i, 1) for i in range(204)]


def windows():
    """[(centre MHz, [channels])]: the centre is between two channels, away from the dongle's DC spike."""
    C = channels(0, 0); n = int(round(SPAN / (C[1] - C[0])))
    return [(round((c[0] + c[-1]) / 2, 3), c) for c in (C[i:i + n] for i in range(0, len(C), n))]


def next_window(state, now=None):
    """The part of the band to record next: the one waiting longest, parts without stations less often."""
    W = state.setdefault("windows", {}); D = state.get("decoded", {}).get("windows", {}); now = now or time.time()
    def due(w):
        e = W.get(f"{w[0]:g}")
        if not e: return 1e12 - w[0]
        return (now - e["ts"]) / (EMPTY_EVERY if D.get(f"{w[0]:g}", {}).get("n") == 0 else 1)
    return max(windows(), key=due)


# ---- recording ----
def set_level(rx, code, start):
    """A gain that uses a few of the converter's bits and no more. Noise fills the rest: more gain adds nothing to a weak
    station and mixes the strong ones into it (measured on one: a pilot of 9 to 16 dB at 30 dB of gain, 5 to 7 at 44)."""
    lo, hi, _ = rx.caps.gain; g = min(max(start, lo), hi); tried = set()
    for _ in range(8):
        rx.set_gain(g); tried.add(round(g)); x, _fs, _ = rx.capture_iq(None, code, 65536)
        if x is None: return g
        top = float(np.mean(np.maximum(np.abs(x.real), np.abs(x.imag)) >= 126)); rms = float(np.sqrt(np.mean(np.abs(x) ** 2) / 2))
        g2 = g - 5 if top > 1e-3 or rms > 14 else g + 4 if rms < 5 else g
        g2 = min(max(g2, lo), hi)
        if g2 == g or (g2 > g and round(g2) in tried): break
        g = g2
    rx.set_gain(g); return g


class Narrow:
    """One weak station out of a wide recording, as far as it can be worked out while recording. Doing it all at the end took ten
    seconds of a core and a gigabyte at once, enough to make a Pi's weak power supply dip."""
    def __init__(self, fs, off):
        self.ch = rds.Channelizer(fs, {0: (off, FS_RDS, WEAK_HALF, 15e3)}); self.fm = rds.Discriminator(FS_RDS); self.car = rds.Carrier(FS_RDS); self.first = np.zeros(0, np.float32); self.n = 0

    def feed(self, x):
        m = self.fm(self.ch.feed(x)[0]); self.car.feed(m); self.n += len(m)
        if len(self.first) < FS_RDS: self.first = np.concatenate([self.first, m])


def record(rx, code, seconds, need, into=None):
    """I/Q for this long, or None if someone wanted the receiver before `need` seconds of it. `into`: goes there instead (into.feed)."""
    fs = rx.caps.rates[code]; parts = []; n = 0; look = 1.0; wanted = getattr(rx, "wanted", None); src = rx.stream(None, code, seconds)
    try:
        for x, raw in src:
            if into: into.feed(x)
            else: parts.append(np.array(raw) if raw is not None and raw.dtype == np.uint8 else x.astype(np.complex64))
            n += len(x)
            if n / fs >= look:
                look += 1.0
                if wanted and wanted():
                    if n / fs < need: return None
                    break
    finally:
        if hasattr(src, "close"): src.close()
    return into or parts


def listen(rx, band, seconds, state=None):
    """Record one part of the band, or every third time one weak station for longer. Returns what decode() needs."""
    state = {} if state is None else state
    rates = sorted(((v, k) for k, v in rx.caps.rates.items() if v >= SPAN * 1.15e6)) or None
    if not rates: return None
    state["turn"] = state.get("turn", 0) + 1; near = sorted((v, k) for k, v in rx.caps.rates.items() if v >= 1e6)
    if near and state["turn"] % LONG_TURN == 0 and (c := next_long(state)):
        # beside the station: the dongle's spike in the middle, and at 250 kS/s whatever folds in, cost it 5 dB
        fs, code = near[0]; fc = rx.tune(round(c + LONG_OFF / 1e6, 3)); rx.capture_iq(None, code, 4096); L = state["long"][f"{c:.1f}"]; L["gain"] = set_level(rx, code, L.get("gain", 30))
        if hush := getattr(rx, "hush", None): hush(LONG_S + 5)                   # the scanner had the screen stand still for `seconds` only
        t0 = time.time(); one = record(rx, code, LONG_S, MIN_S, Narrow(fs, (c - fc) * 1e6))
        return one and dict(one=c, soft=one.car.bits(listed(c)), db=rds.pilot_db(one.first, FS_RDS), secs=one.n / FS_RDS, ts=t0)
    fs, code = rates[0]; fc_want, chans = next_window(state)
    e = state["windows"].setdefault(f"{fc_want:g}", {}); e["ts"] = time.time()
    fc = rx.tune(fc_want); rx.capture_iq(None, code, 4096)                      # (sets the rate, so the level is measured as recorded)
    e["gain"] = set_level(rx, code, e.get("gain", 30))
    t0 = time.time(); parts = record(rx, code, max(seconds, MIN_S), MIN_S)
    return parts and dict(parts=parts, fs=fs, fc=fc, key=f"{fc_want:g}", chans=chans, ts=t0)


def next_long(state):
    """The weak station looked at longest ago, or None. One that isn't identified yet gets a turn for every three of the others,
    and after BLANKS turns without an answer for every twelve: it may well send no station data."""
    D = state.get("decoded", {}); known = D.get("weak", []); L = state.setdefault("long", {}); now = time.time()
    want = {**{float(c): 3 if L.get(f"{float(c):.1f}", {}).get("n", 0) < BLANKS else 12 for c, q in D.get("pilots", {}).items() if LONG_MIN <= q < PILOT_LONG}, **{c: 1 for c in known}}
    if not want: return None
    c = max(want, key=lambda k: ((now - L.get(f"{k:.1f}", {}).get("ts", 0)) / want[k], -k)); e = L.setdefault(f"{c:.1f}", {}); e["ts"] = now; e["n"] = 0 if c in known else e.get("n", 0) + 1; return c


# ---- HD Radio ----
HD_LINE = re.compile(r"^\d\d:\d\d:\d\d (.*)$")


def hd_parse(text):
    """nrsc5's log -> fields. Only what came through its checksums is logged, but a first, half-synchronised frame can still
    be wrong, so a name counts from the second time on."""
    o = dict(sync=False, services={}); seen = {}
    for ln in text.splitlines():
        m = HD_LINE.match(ln)
        if not m: continue
        t = m.group(1); k, _, v = t.partition(": "); v = v.strip()
        if t == "Synchronized": o["sync"] = True
        elif k == "MER":
            q = [float(x) for x in re.findall(r"-?\d+\.\d+", v)]
            if q: o["mer"] = max(q)
        elif k in ("Station name", "Slogan", "Message", "Title", "Artist", "Album", "Genre", "Alert"):
            if k in ("Title", "Artist", "Album", "Genre") or seen.get((k, v)) or k in ("Slogan", "Message", "Alert"): o[k.lower().replace("station name", "name")] = v
            seen[(k, v)] = True
        elif k.startswith("Audio service "):
            ty = re.search(r"type: ([^,]+)", v); n = int(k.split()[-1]); o["services"][n] = ty.group(1) if ty and ty.group(1) != "None" else ""
        elif k.startswith("Country"):
            f = re.search(r"FCC facility ID: (\d+)", t)
            if f and seen.get(f.group(1)): o["facility"] = int(f.group(1))
            if f: seen[f.group(1)] = True
    return {k: v for k, v in o.items() if v not in ("", None)}


def hd_run(iq, program):
    """Decode one programme from I/Q (int16 pairs at 744187.5 S/s)."""
    try:
        p = subprocess.run([nrsc5(), "-r", "-", "--iq-input-format", "cs16", "-t", "raw", "-o", os.devnull, str(program)], input=iq,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("nrsc5: %s", e); return dict(sync=False, services={})
    return hd_parse(p.stderr.decode(errors="replace"))


def hd_decode(z):
    """Channel I/Q -> dict(name, slogan, programs: {1: {title, artist, ...}}), or None if there's no HD signal."""
    s = 8000.0 / (float(np.sqrt(np.mean(np.abs(z) ** 2))) + 1e-9)
    a = np.empty(2 * len(z), np.int16); a[0::2] = np.clip(z.real * s, -32767, 32767); a[1::2] = np.clip(z.imag * s, -32767, 32767); iq = a.tobytes()
    r = hd_run(iq, 0)
    if not r["sync"] or not (r["services"] or r.get("name")): return None
    prog = {1: r}
    for n in sorted(r["services"]):
        if 0 < n < 8: prog[n + 1] = hd_run(iq, n)
    return dict(name=r.get("name"), slogan=r.get("slogan"), message=r.get("message"), alert=r.get("alert"), facility=r.get("facility"), mer=r.get("mer"),
                programs={k: dict(type=r["services"].get(k - 1, ""), **{f: v[f] for f in ("title", "artist", "album", "genre") if v.get(f)}) for k, v in prog.items()})


# ---- what to show ----
CALL = re.compile(r"\b([KW][A-Z]{2,3})(?:-(?:FM|HD\d?|LP))?\b")


def now_line(d):
    return ", ".join(x for x in (d.get("artist"), d.get("title")) if x) or None


def station_name(names, mhz, call, share=1.0):
    """Which of the names a station sends is its own. Many use the name as a ticker, and then a piece of a song ("The Man") may be the only
    one read so far: one with the call sign or the frequency in it is right, any other has to be there much of the time (`share`)."""
    own = re.compile(r"(?<!\d)(?:%d|%d|%d)(?!\d)" % (int(mhz), round(mhz), round(mhz * 10)))                # as "101", "104-5", "Kiss 108" or "1045"
    for n in [n for n in names if call and call in n.upper()] + [n for n in names if own.search(n)]: return n
    return names[0] if names and len(names) <= 2 and share >= NAME_SHARE else None


def item(mhz, r, hd=None, snr=None, ts=None, weak=False):
    """One station as a decoded item (see decoded.py): what it is, what's on, and every field it sent."""
    f = f"{mhz:.1f}"; r = r or {}; h1 = (hd or {}).get("programs", {}).get(1, {})
    m = CALL.search((hd or {}).get("name") or ""); call = m.group(1) if m else r.get("call")
    name = station_name(r.get("names") or [], mhz, call, r.get("share", 1.0))
    song = dict(h1) if h1.get("title") else dict(title=r.get("title"), artist=r.get("artist"), album=r.get("album"))
    F = {"Call sign": call, "Name": name, "Song": song.get("title"), "Artist": song.get("artist"), "Album": song.get("album"), "Text": r.get("text"),
         "Slogan": (hd or {}).get("slogan"), "Message": (hd or {}).get("message"), "Programme": r.get("pty"), "Host": r.get("host"), "PI code": r.get("pi")}
    if hd:
        F["HD Radio"] = ", ".join(f"HD{n}" + (f" {p['type']}" if p.get("type") else "") for n, p in sorted(hd["programs"].items()))
        F.update({f"HD{n} now": now_line(p) for n, p in sorted(hd["programs"].items()) if n > 1})
        F["Alert"] = hd.get("alert")
    if weak and not hd: F["Reception"] = "Weak: put together from repeats" + ("" if r.get("whole") else ", the text partly" if r.get("text") else "")
    title = call or name or f"FM {f}"
    if call and name and call not in name.upper(): title = f"{call} {name}"
    return dict(kind="station", ts=ts or time.time(), freq_mhz=round(mhz, 3), id=f, model=title, title=title, line=now_line(song) or r.get("text") or (hd or {}).get("message"),
                fields={k: v for k, v in F.items() if v}, snr=round(snr, 1) if snr is not None else None)


def decode(cap, state):
    """A recording from listen() -> decoded items. Runs in the decoder process."""
    if "one" in cap:
        c = cap["one"]; f = weak_fields(c, cap["soft"], cap["ts"], cap["secs"]); return found([item(c, f, None, cap["db"], cap["ts"], True)] if f else [], {c: cap["db"]}, 1, c, None, cap["ts"], state)
    fs, fc = cap["fs"], cap["fc"]; off = {c: (c - fc) * 1e6 for c in cap["chans"]}
    to_iq = lambda p: rds_iq(p) if p.dtype == np.uint8 else p
    # a second first: which channels hold a station
    x = np.concatenate([to_iq(p) for p in cap["parts"][:max(1, int(np.ceil(1.2 * fs / len(cap["parts"][0]))))]])
    look = rds.Channelizer(fs, {c: (o, FS_RDS, WEAK_HALF, 15e3) for c, o in off.items()}).feed(x)
    db = {c: rds.pilot_db(rds.Discriminator(FS_RDS)(z), FS_RDS) for c, z in look.items()}; on = {c: q for c, q in db.items() if q >= PILOT_RDS}
    on.update(sorted(((c, q) for c, q in db.items() if PILOT_MIN <= q < PILOT_RDS), key=lambda kv: -kv[1])[:MAX_WEAK])
    out = []; hd_on = {c for c, q in on.items() if q >= PILOT_HD} if nrsc5() and US else set()
    if on:
        want = {c: (off[c], FS_RDS, 95e3, 20e3) for c, q in on.items() if q >= PILOT_RDS}
        want.update({("weak", c): (off[c], FS_RDS, WEAK_HALF, 15e3) for c in on})
        want.update({("hd", c): (off[c], FS_HD, 205e3, 40e3) for c in hd_on})
        ch = rds.Channelizer(fs, want); R = {c: rds.Receiver(FS_RDS, US) for c in want if c in on}; H = {c: [] for c in hd_on}; M = {c: [] for c in on}; E = {c: rds.Discriminator(FS_RDS) for c in on}
        for p in cap["parts"]:
            y = ch.feed(to_iq(p))
            for c in on:
                if c in R and len(y[c]): R[c].feed(y[c], cap["ts"])
                M[c].append(E[c](y[("weak", c)]))
                if c in H: H[c].append(y[("hd", c)])
        for c in on:
            f = R[c].station.fields() if c in R else {}; m = np.concatenate(M.pop(c)) if M[c] else np.zeros(0, np.float32); weak = False
            if not f.get("pi") or not f.get("names") or not f.get("text"):
                w = weak_fields(c, rds.soft_bits(m, FS_RDS, listed(c)), cap["ts"], len(m) / FS_RDS); weak = not f.get("pi") and bool(w)
                if weak: f = w
                elif w.get("pi") == f.get("pi"): f = {**w, **({"share": 1.0} if f.get("names") else {}), **f}      # strong, but it hadn't said it all yet: what repeats add
            hd = hd_decode(np.concatenate(H.pop(c))) if c in H else None
            if f.get("pi") or hd: out.append(item(c, f, hd, on[c], cap["ts"], weak))
        out = [o for o in out if not any(o is not q and o["fields"].get("PI code") and o["fields"]["PI code"] == q["fields"].get("PI code")      # a strong station also
                                         and o["snr"] < q["snr"] and abs(o["freq_mhz"] - q["freq_mhz"]) < 0.25 for q in out)]                    # comes through next door
    return found(out, db, len(on), fc, cap["key"], cap["ts"], state)


def found(out, db, heard, fc, key, ts, state):
    """Keep what the next recordings are chosen by, and log it. `db`: pilots, `key`: the part of the band, if it was one."""
    known = {round(o["freq_mhz"], 1): "Reception" in o["fields"] for o in out}
    state["weak"] = sorted({c for c in state.get("weak", []) if known.get(c, True)} | {c for c, w in known.items() if w})
    if key: state.setdefault("windows", {}).setdefault(key, {}).update(ts=ts, n=heard, decoded=len(out))
    state.setdefault("pilots", {}).update({f"{c:.1f}": round(q, 1) for c, q in db.items()})
    best = ", ".join(f"{c:.1f} {q:.0f} dB" for c, q in sorted(db.items(), key=lambda kv: -kv[1])[:3])
    log.info("radio %.1f MHz: %d station(s) heard, %d identified: %s (strongest pilots: %s)", fc, heard, len(out), ", ".join(f"{o['id']} {o['title']}" for o in out) or "-", best)
    return out


def listed(c):
    """PI codes of the stations on this channel -> call sign, or None where two of them share a code."""
    out = {}
    for call in fmlist.calls(c) if US else ():
        for pi in set(rds.pi_codes(call)): out[pi] = call if pi not in out else None        # (both of its codes can be the same one)
    return out


def _kept(): return os.path.join(os.path.dirname(fmlist.path()), "fm-weak.pickle")


def _load(now):
    """What an earlier run of the scanner had collected on weak stations: a restart shouldn't cost hours of it."""
    try:
        with open(_kept(), "rb") as f: d = pickle.load(f)
        if d["format"] == KEEP_FORMAT: _weak.update({c: e for c, e in d["weak"].items() if c not in _weak and 0 <= now - e["t"] < WEAK_KEEP_S})
    except FileNotFoundError: pass
    except Exception as e: log.warning("weak FM stations: starting afresh (%s)", e)              # (cut off, or from another version)


def _save():
    p = _kept(); tmp = p + ".new"
    try:
        with open(tmp, "wb") as f: pickle.dump(dict(format=KEEP_FORMAT, weak=_weak), f, protocol=5)
        os.replace(tmp, p)
    except OSError as e: log.warning("weak FM stations not saved: %s", e)


def weak_fields(c, soft, ts, secs):
    """What a station too weak for the ordinary decoder says, from this recording and the earlier ones."""
    if _kept_at[0] is None: _load(ts); _kept_at[0] = ts
    try: return _weak_fields(c, soft, ts, secs)
    finally:
        if not 0 <= ts - _kept_at[0] < KEEP_EVERY_S: _kept_at[0] = ts; _save()


def _weak_fields(c, soft, ts, secs):
    e = _weak.get(c)
    if e is None or not 0 <= ts - e["t"] < WEAK_KEEP_S: e = _weak[c] = dict(w=rds.Weak(), rep=None, t0=ts, t=ts)
    elif not 0 <= ts - e["t0"] < WEAK_KEEP_S: e.update(w=rds.Weak(), t0=ts)                       # its name stays while it's still the same station
    calls = listed(c)
    if e["rep"] is None or not rds.Weak.has(soft, e["rep"].pi):
        pi = e["w"].add(soft).best(calls)
        if pi is None: return {}
        if e["rep"] is None or e["rep"].pi != pi: e["rep"] = rds.Repeats(pi)
    rep = e["rep"]
    if ts - e["t"] > TEXT_KEEP_S: rep.new_text()
    e["t"] = ts + secs
    if rds.Weak.has(soft, rep.pi): rep.feed(soft)
    call = (calls.get(rep.pi) or rds.callsign(rep.pi)) if US else None; names, t = rep.names, rep.text
    f = dict(pi=f"{rep.pi:04X}", call=call, names=names, share=rep.share, text=t and t[0], whole=bool(t and t[1]))
    if rep.pty is not None and names: f["pty"] = (rds.PTY_US if US else rds.PTY_EU)[rep.pty]
    return {k: v for k, v in f.items() if v}


def rds_iq(p):
    a = p.reshape(-1).astype(np.float32) - 127.5
    return a.view(np.complex64)


class Live:
    """RDS while someone listens to a station: feed the listening I/Q, read .item (it changes as the station sends)."""
    def __init__(self, mhz, fs):
        self.mhz = round(mhz, 1); self.rx = rds.Receiver(fs, US); self.t = 0.0; self.item = None; self.stored = None; self.t_stored = 0.0

    def feed(self, x):
        self.rx.feed(x - x.mean())
        if time.monotonic() - self.t >= 1.0:
            self.t = time.monotonic(); f = self.rx.station.fields()
            if f.get("pi"): self.item = item(self.mhz, f)

    def due(self):
        """The item, when it's worth storing: something changed, or five minutes went by."""
        i = self.item; k = i and (i["title"], i["line"], str(i["fields"]))
        if not i or (k == self.stored and time.monotonic() - self.t_stored < 300): return None
        self.stored, self.t_stored = k, time.monotonic(); return dict(i, ts=time.time())


listen.gain = "own"                              # broadcast stations overload the gain rtl_433 wants
listen.title, listen.about = "FM radio stations", "Station names, call signs and songs"
listen.schedule = ("radio_s", "radio_every_s")   # its own clock, from these two receiver settings
listen.decode = decode
listen.available = available


def register(api):
    api.add_listener("fm", "radio", listen)
