"""Walkie-talkies: the channels handheld radios use, which of them to scan, and the conversations heard on them.

Follow mode (follow.py) does the listening: it checks every channel here several times a second, stops on one where someone
talks, and moves on. This module says which channels those are, keeps a log of the conversations with their privacy code (a
CTCSS tone or a DCS number), and saves the sound of each as a WAV file. Everything stays on the scanner."""
import json, os, re, sqlite3, time, wave
import numpy as np
import digital
from follow import CTCSS, DCS

FS_REC = 15625                               # half the audio rate: the speech ends at 3.4 kHz
KEEP_DAYS, KEEP_MB = 30, 500
MAX_EXTRA = 40
SAFE = re.compile(r"^walkie-[0-9]{8}-[0-9]{6}-[0-9.]{4,12}\.wav$")


def _row(lo, step, nums, name): return [(round(lo + i * step, 4), name.format(n=n)) for i, n in enumerate(nums)]


# key -> (title, what it is, on by default, modes for follow.py, [(MHz, name)]). US channels unless the title says otherwise.
GROUPS = {
    "frs": ("FRS / GMRS", "The common store-bought walkie-talkies, channels 1 to 22", True, "a",
            _row(462.5625, 0.025, range(1, 8), "Channel {n}") + _row(467.5625, 0.025, range(8, 15), "Channel {n}") + _row(462.55, 0.025, range(15, 23), "Channel {n}")),
    "rpt": ("GMRS repeater inputs", "GMRS radios talking to a repeater; the repeater itself answers on channels 15 to 22", True, "a",
            _row(467.55, 0.025, range(15, 23), "Repeater input {n}")),
    "murs": ("MURS", "Licence-free VHF handhelds, driveway alarms and some shops", True, "a",
             [(151.82, "MURS 1"), (151.88, "MURS 2"), (151.94, "MURS 3"), (154.57, "MURS 4 (Blue Dot)"), (154.6, "MURS 5 (Green Dot)")]),
    "biz": ("Business handhelds", "Shops, building sites, events: the frequencies such radios come programmed with. Some are digital (DMR), which is logged without sound", True, "am",
            [(151.505, "Business 151.505"), (151.5125, "Business 151.5125"), (151.625, "Red Dot"), (151.7, "Business 151.700"), (151.76, "Business 151.760"), (151.955, "Purple Dot"),
             (464.5, "Brown Dot"), (464.55, "Yellow Dot"), (467.7625, "J Dot"), (467.8125, "K Dot"), (467.85, "Silver Star"), (467.875, "Gold Star"), (467.9, "Red Star"), (467.925, "Blue Star")]),
    "ham": ("Amateur handhelds", "The calling channels, radio to radio", False, "a", [(146.52, "2 m calling"), (446.0, "70 cm calling")]),
    "pmr": ("PMR446 (Europe)", "Licence-free handhelds in Europe, channels 1 to 16", False, "am", _row(446.00625, 0.0125, range(1, 17), "PMR {n}")),
}


# ---- settings: meta 'walkies' {off: [groups], on: [groups], muted: [MHz], extra: [{mhz, name}], codes: {MHz: [codes]}, record} ----
def settings(s):
    s = dict(s or {}); on = {k for k, g in GROUPS.items() if (g[2] or k in (s.get("on") or [])) and k not in (s.get("off") or [])}
    return dict(groups=[k for k in GROUPS if k in on], muted=sorted(set(s.get("muted") or [])), extra=list(s.get("extra") or []), codes=dict(s.get("codes") or {}), record=s.get("record", True) is not False)


def change(s, body):
    """The stored settings after {group, on} · {mhz, mute} · {mhz, code, on} (scan it only for its codes; code '' drops them all) · {add: MHz, name} · {remove: MHz} · {record}."""
    s = dict(s or {})
    if "group" in body:
        k = body["group"]
        if k not in GROUPS: raise ValueError("group: " + ", ".join(GROUPS))
        a, b = ("on", "off") if body.get("on", True) else ("off", "on")
        s[a] = sorted(set(s.get(a) or []) | {k}); s[b] = sorted(set(s.get(b) or []) - {k})
    if "mute" in body:
        f = _mhz(body.get("mhz")); s["muted"] = sorted({m for m in s.get("muted") or [] if abs(m - f) > 1e-5} | ({f} if body["mute"] else set()))
    if "code" in body:
        f = f"{_mhz(body.get('mhz')):.5f}"; v = code_value(body["code"]); C = dict(s.get("codes") or {}); L = [x for x in C.get(f) or [] if v is not None and x != code_key(v)]
        if v is not None and body.get("on", True): L = sorted(L + [code_key(v)])
        C.pop(f, None); s["codes"] = {**C, **({f: L} if L else {})}
    if "add" in body:
        f = _mhz(body["add"]); name = " ".join(str(body.get("name") or "").split())[:40] or f"{f:g} MHz"
        x = [e for e in s.get("extra") or [] if abs(e["mhz"] - f) > 1e-5]
        if len(x) >= MAX_EXTRA: raise ValueError(f"no more than {MAX_EXTRA} channels of your own")
        s["extra"] = sorted(x + [dict(mhz=f, name=name)], key=lambda e: e["mhz"])
    if "remove" in body:
        f = _mhz(body["remove"]); s["extra"] = [e for e in s.get("extra") or [] if abs(e["mhz"] - f) > 1e-5]
    if "record" in body: s["record"] = bool(body["record"])
    return s


def code_key(v): return f"{v:.1f}" if isinstance(v, float) else f"DCS {v}"


def _mhz(v):
    try: f = round(float(v), 5)
    except (TypeError, ValueError): raise ValueError("the frequency must be a number in MHz")
    if not 24 <= f <= 1766: raise ValueError("the frequency must be between 24 and 1766 MHz")
    return f


def channels(s, every=False):
    """[{mhz, name, group, modes, muted}] of the groups that are on (every: of all groups), one entry per frequency; your own names win."""
    s = settings(s); out = {}
    for e in s["extra"]: out[e["mhz"]] = dict(mhz=e["mhz"], name=e["name"], group="own", modes="apm")
    for k, g in GROUPS.items():
        if every or k in s["groups"]:
            for f, n in g[4]: out.setdefault(f, dict(mhz=f, name=n, group=k, modes=g[3]))
    for c in out.values(): c["muted"] = c["mhz"] in s["muted"]; c["codes"] = s["codes"].get(f"{c['mhz']:.5f}") or []
    return sorted(out.values(), key=lambda c: c["mhz"])


# The numbers radios print on their screens for the CTCSS tones; from 39 on, makers number the DCS codes each in their own way.
NUMBERED = [t for t in CTCSS if t not in (69.3, 150.0, 159.8, 165.5, 171.3, 177.3, 183.5, 189.9, 196.6, 199.5, 206.5, 213.8, 221.3, 229.1, 237.1, 245.5, 254.1)]


def code_value(s):
    """A privacy code as typed or stored: '67', '67.0 Hz' -> 67.0; 'DCS 23', 'D023N' -> '023'; '' -> None."""
    s = str(s or "").strip().upper()
    if not s: return None
    m = re.fullmatch(r"(?:DCS|DPL|D)\s*(\d{1,3})N?", s)
    if m and m[1].zfill(3) in DCS: return m[1].zfill(3)
    m = re.fullmatch(r"(\d{2,3}(?:\.\d)?)\s*(?:HZ)?", s)
    if m and float(m[1]) in CTCSS: return float(m[1])
    raise ValueError("that isn't a privacy code: use a tone such as 67.0, or DCS and a number such as DCS 023")


def code_list():
    """Every code for the page's menu: [value, label]."""
    return [[f"{t:.1f}", f"{NUMBERED.index(t) + 1} · {t:.1f} Hz" if t in NUMBERED else f"{t:.1f} Hz"] for t in sorted(CTCSS, key=lambda t: (t not in NUMBERED, t))] + [[f"DCS {d}", code(None, d)] for d in DCS]


def title(c): return ("FRS/GMRS " + c["name"].lower() if c["group"] == "frs" else "GMRS " + c["name"].lower() if c["group"] == "rpt" else c["name"])


def code(tone, dcs): return (f"{tone:.1f} Hz" + (f" (code {NUMBERED.index(tone) + 1})" if tone in NUMBERED else "")) if tone else f"DCS {dcs}" + (f" (no. {DCS.index(dcs) + 1})" if dcs in DCS else "") if dcs else None


# ---- the log ----
COLS = ("id", "mhz", "name", "start", "secs", "tone", "dcs", "kind", "up", "voice", "played", "info", "file")


def table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS wt_call (id INTEGER PRIMARY KEY AUTOINCREMENT, mhz REAL, name TEXT, start REAL, secs REAL, tone REAL, dcs TEXT,
                 kind TEXT, up REAL, voice INTEGER, played INTEGER, info TEXT, file TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS wt_call_start ON wt_call (start)")


def add(c, k, folder):
    table(c)
    c.execute("INSERT INTO wt_call (mhz, name, start, secs, tone, dcs, kind, up, voice, played, info, file) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (k["mhz"], k["name"], k["start"], k["secs"], k["tone"], k.get("dcs"), k["kind"], k["up"], int(bool(k.get("voice"))), int(bool(k.get("played", True))),
               json.dumps(k["info"]) if k.get("info") else None, k.get("file")))
    prune(c, folder)


def prune(c, folder, now=None):
    """Drop what is older than KEEP_DAYS, and the oldest recordings beyond KEEP_MB (their log lines stay)."""
    old = (now or time.time()) - KEEP_DAYS * 86400
    for (f,) in c.execute("SELECT file FROM wt_call WHERE start < ? AND file IS NOT NULL", (old,)).fetchall(): _unlink(folder, f)
    c.execute("DELETE FROM wt_call WHERE start < ?", (old,)); n = 0
    for i, f in c.execute("SELECT id, file FROM wt_call WHERE file IS NOT NULL ORDER BY start DESC").fetchall():
        try: n += os.path.getsize(os.path.join(folder, f))
        except OSError: c.execute("UPDATE wt_call SET file = NULL WHERE id = ?", (i,)); continue
        if n > KEEP_MB * 1e6: _unlink(folder, f); c.execute("UPDATE wt_call SET file = NULL WHERE id = ?", (i,))


def _unlink(folder, f):
    try:
        if SAFE.match(f or ""): os.remove(os.path.join(folder, f))
    except OSError: pass


def delete(c, folder, ids=None):
    """Remove conversations, recording and log line both: those with these ids, or all (ids None)."""
    table(c); L = c.execute("SELECT id, file FROM wt_call").fetchall()
    if ids is not None: want = {int(i) for i in ids}; L = [r for r in L if r[0] in want]
    for i, f in L: _unlink(folder, f); c.execute("DELETE FROM wt_call WHERE id = ?", (i,))
    return len(L)


def calls(c, limit=100, mhz=None, recorded=False):
    where, a = [], []
    if mhz: where.append("ABS(mhz - ?) < 0.00001"); a.append(float(mhz))
    if recorded: where.append("file IS NOT NULL")
    out = []
    for r in c.execute(f"SELECT {','.join(COLS)} FROM wt_call {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY start DESC LIMIT ?", (*a, int(limit))):
        k = dict(zip(COLS, r)); k["voice"], k["played"] = bool(k["voice"]), bool(k["played"]); k["info"] = json.loads(k["info"]) if k["info"] else None
        k["key"] = code_key(k["tone"] or k["dcs"]) if k["tone"] or k["dcs"] else None; k["code"] = code(k["tone"], k["dcs"]); k["text"] = digital.describe(k["kind"], k["info"]) if k["info"] else None; out.append(k)
    return out


def heard(c):
    """{MHz: (conversations, last)}"""
    return {f: (n, t) for f, n, t in c.execute("SELECT mhz, COUNT(*), MAX(start + secs) FROM wt_call GROUP BY mhz")}


def save_wav(folder, k, chunks, fs):
    """The sound of one conversation -> file name, or None if there is none. The wait for a reply at the end is cut off."""
    x = np.concatenate(chunks) if chunks else np.zeros(0, np.int16); on = np.flatnonzero(x)
    if not len(on): return None
    x = x[max(0, on[0] - int(0.1 * fs)):on[-1] + int(0.2 * fs)][::round(fs / FS_REC)]
    os.makedirs(folder, exist_ok=True)
    name = f"walkie-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(k['start']))}-{k['mhz']:.4f}.wav"; p = os.path.join(folder, name)
    with wave.open(p + ".part", "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(FS_REC); w.writeframes(x.astype("<i2").tobytes())
    os.replace(p + ".part", p)
    return name


class Source:
    """What follow mode scans and where its calls go (scanner.run_follow); channels.Source is the one for police and fire."""
    what = "walkie-talkies"; options = dict(voice_only=True, stuck_s=900.0, ghost_db=40)

    def __init__(self, folder, record=True, only=None):
        """only: {mhz, code}: stay on this one channel, with this privacy code (None: any)."""
        self.folder, self.record, self.only, self.L, self.buf = folder, record, only, [], []

    def load(self, c):
        r = c.execute("SELECT value FROM meta WHERE key = 'walkies'").fetchone(); s = json.loads(r[0]) if r else None
        if not self.only: self.L = channels(s); return
        f = self.only["mhz"]; c = next((c for c in channels(s, every=True) if abs(c["mhz"] - f) < 1e-5), dict(mhz=f, name=f"{f:g} MHz", group="own", modes="apm"))
        self.L = [dict(c, muted=False, codes=[self.only["code"]] if self.only.get("code") else [])]

    def chans(self, can): return [dict(mhz=c["mhz"], name=title(c), modes=c["modes"], tones={code_value(x) for x in c["codes"]} or None) for c in self.L if not c["muted"] and can(c["mhz"])]
    def name(self, mhz, tone=None, info=None): return next((title(c) for c in self.L if abs(c["mhz"] - mhz) < 1e-5), f"{mhz:g} MHz")

    def audio(self, pcm):
        if self.record: self.buf.append(pcm)

    def drop(self): self.buf = []

    def ended(self, k):
        """A conversation just ended: save its sound. Runs on the radio's thread, between two streams."""
        buf, self.buf = self.buf, []
        k["name"] = self.name(k["mhz"])
        if self.record and k["played"] and k.get("voice"):
            try: k["file"] = save_wav(self.folder, k, buf, 31250)
            except OSError as e: k["error"] = f"the recording couldn't be saved: {e}"

    def add(self, c, k): add(c, k, self.folder)


def only(body):
    """{mhz, code} of a request to stay on one channel -> checked, or None when it names none."""
    if body.get("mhz") in (None, ""): return None
    v = code_value(body.get("code")); return dict(mhz=_mhz(body["mhz"]), code=code_key(v) if v is not None else None)


def page(c, s, folder, limit=100, mhz=None):
    try: table(c)
    except sqlite3.OperationalError: return dict(settings=settings(s), groups=[], channels=[], calls=[])
    h = heard(c); L = channels(s, every=True); st = settings(s)
    for x in L: x["n"], x["last"] = h.get(x["mhz"], (0, None)); x["title"] = title(x); x["on"] = x["group"] == "own" or x["group"] in st["groups"]
    C = {}
    for f, t, d, n in c.execute("SELECT mhz, tone, dcs, COUNT(*) FROM wt_call WHERE tone IS NOT NULL OR dcs IS NOT NULL GROUP BY mhz, tone, dcs ORDER BY COUNT(*) DESC"): C.setdefault(f, []).append([code_key(t or d), n])
    for x in L: x["heard_codes"] = C.get(x["mhz"], [])
    n, mb = 0, 0
    for (f,) in c.execute("SELECT file FROM wt_call WHERE file IS NOT NULL"):
        try: mb += os.path.getsize(os.path.join(folder, f)) / 1e6; n += 1
        except OSError: pass
    return dict(settings=st, groups=[dict(key=k, title=g[0], about=g[1], on=k in st["groups"]) for k, g in GROUPS.items()], channels=L, codes=code_list(), calls=calls(c, limit, mhz),
                recordings=n, mb=round(mb, 1), keep_days=KEEP_DAYS, keep_mb=KEEP_MB)
