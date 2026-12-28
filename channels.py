"""Police, fire and EMS channels near you: where the list comes from, which ones were picked, and the ranges to sweep.

The reference list (data/channels-us.db) is built monthly from FCC licences by scripts/build-channels.py and downloaded on request;
outside the US, or for anything it lacks, channels are typed in or imported from a CSV file. Everything about this Pi (location,
picked channels, what was heard) stays in the scanner's own database: the download is the same nationwide file for everyone."""
import csv, gzip, io, json, math, os, re, sqlite3, threading, time, urllib.error, urllib.request
import numpy as np
import digital
from follow import tone_value

URL = os.environ.get("AIRSCAN_CHANNELS_URL", "https://raw.githubusercontent.com/karlg100/air-scanner/data/channels-us.db.gz")
MAX_GZ, MAX_DB = 60_000_000, 400_000_000
CATS = {"police": "Police", "fire": "Fire", "ems": "EMS", "dispatch": "Police & fire", "local": "Local government", "other": "Other services"}
SAFETY = ("police", "fire", "ems", "dispatch")
MODES = {"a": "analog", "p": "P25", "m": "DMR", "n": "NXDN", "d": "digital"}
SPAN, MAX_RANGES, STEP = 1.8, 12, 0.005      # one dongle tuning per range; 5 kHz bins keep the database small
HEARD_DB = 10.0
_DL = dict(busy=False, error=None, got=0)
_LOCK = threading.Lock()


# ---- the downloaded reference list ----
def ref_open(path):
    if not os.path.exists(path): raise ValueError("the channel list isn't downloaded yet")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)


def ref_info(path):
    out = dict(ready=False, busy=_DL["busy"], error=_DL["error"], got_mb=round(_DL["got"] / 1e6, 1))
    try:
        c = ref_open(path)
        try: i = dict(c.execute("SELECT key, value FROM info"))
        finally: c.close()
        out.update(ready=True, date=i.get("source_date"), source=i.get("source"), channels=int(i.get("channels", 0)), agencies=int(i.get("agencies", 0)))
    except (ValueError, sqlite3.Error): pass
    return out


def ref_check(path):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if dict(c.execute("SELECT key, value FROM info")).get("format") != "1": raise ValueError("this channel list needs a newer scanner version")
        c.execute("SELECT c.mhz, a.name, s.lat FROM chan c JOIN agency a ON a.id = c.agency JOIN site s ON s.chan = c.id LIMIT 1").fetchone()
    except sqlite3.Error: raise ValueError("the downloaded channel list is damaged")
    finally: c.close()


def ref_download(path, url=None):
    """Fetch and unpack the list next to `path`, check it, then swap it in. Returns True if there was a newer one."""
    url = url or URL; tmp, tag = path + ".part", path + ".etag"
    req = urllib.request.Request(url, headers={"User-Agent": "air-scanner"})
    if os.path.exists(path) and os.path.exists(tag):
        with open(tag) as f: et = f.read().strip()
        if et: req.add_header("If-None-Match", et)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            buf = io.BytesIO(); _DL["got"] = 0
            while True:
                b = r.read(1 << 18)
                if not b: break
                buf.write(b); _DL["got"] += len(b)
                if _DL["got"] > MAX_GZ: raise ValueError("the channel list is far bigger than expected")
            et = r.headers.get("ETag") or ""
    except urllib.error.HTTPError as e:
        if e.code == 304: os.utime(path); return False
        raise ValueError(f"the channel list couldn't be downloaded (HTTP {e.code})")
    buf.seek(0); n = 0
    try:
        with gzip.GzipFile(fileobj=buf) as g, open(tmp, "wb") as f:
            while True:
                b = g.read(1 << 20)
                if not b: break
                n += len(b)
                if n > MAX_DB: raise ValueError("the channel list is far bigger than expected")
                f.write(b)
        ref_check(tmp); os.replace(tmp, path)
    except (OSError, EOFError) as e: raise ValueError(f"the channel list couldn't be unpacked: {e}")
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    with open(tag, "w") as f: f.write(et)
    return True


def ref_download_bg(path):
    with _LOCK:
        if _DL["busy"]: return
        _DL.update(busy=True, error=None, got=0)
    def run():
        try: ref_download(path)
        except Exception as e: _DL["error"] = str(e)
        finally: _DL["busy"] = False
    threading.Thread(target=run, daemon=True, name="channels").start()


def locate(path, q):
    """'01234' or 'Springfield, XX' -> (lat, lon, label)."""
    q = " ".join(str(q or "").split()); c = ref_open(path)
    try:
        m = re.match(r"^(\d{5})(-\d{4})?$", q)
        if m:
            r = c.execute("SELECT lat, lon FROM zip WHERE zip = ?", (m[1],)).fetchone()
            if not r: raise ValueError(f"ZIP code {m[1]} isn't in the list: try the town, or latitude and longitude")
            return r[0], r[1], m[1]
        m = re.match(r"^(-?\d+(?:\.\d+)?)[ ,]+(-?\d+(?:\.\d+)?)$", q)
        if m: return float(m[1]), float(m[2]), q
        m = re.match(r"^(.+?)[, ]+([A-Za-z]{2})$", q)
        if m:
            r = c.execute("SELECT lat, lon, name FROM place WHERE name = ? COLLATE NOCASE AND state = ?", (m[1], m[2].upper())).fetchone()
            if r: return r[0], r[1], f"{r[2]}, {m[2].upper()}"
        r = c.execute("SELECT lat, lon, name, state FROM place WHERE name = ? COLLATE NOCASE", (q,)).fetchall()
        if len(r) == 1: return r[0][0], r[0][1], f"{r[0][2]}, {r[0][3]}"
        if r: raise ValueError(f"there are several places called {r[0][2]}: add the state, e.g. {r[0][2]}, {r[0][3]}")
        raise ValueError("place not found: use a ZIP code, \"Town, ST\", or latitude, longitude")
    finally: c.close()


def miles(la1, lo1, la2, lo2):
    a, b = math.radians(la1), math.radians(la2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 7917.5 * math.asin(min(1, math.sqrt(h)))


def merge_cats(cats):
    s = set(cats); best = [c for c in SAFETY if c in s]
    if len(best) > 1: return "dispatch" if set(best) & {"police", "dispatch"} else "fire"      # fire and EMS share: call it fire
    return best[0] if best else ("other" if s == {"other"} else "local")


def nearby(path, lat, lon, dist):
    """Agencies with a licensed site within `dist` miles, nearest first, each with its channels."""
    dist = min(max(float(dist), 1), 100); dla = dist / 69; dlo = dist / max(5, 69 * math.cos(math.radians(lat)))
    c = ref_open(path)
    try:
        rows = c.execute("""SELECT s.lat, s.lon, s.town, c.mhz, c.cat, c.kind, c.modes, c.trunk, c.lapsed, c.call, a.name, a.state
                            FROM site s JOIN chan c ON c.id = s.chan JOIN agency a ON a.id = c.agency
                            WHERE s.lat BETWEEN ? AND ? AND s.lon BETWEEN ? AND ?""", (lat - dla, lat + dla, lon - dlo, lon + dlo)).fetchall()
    finally: c.close()
    ag = {}
    for la, lo, town, f, cat, kind, modes, trunk, lapsed, call, name, st in rows:
        d = miles(lat, lon, la, lo)
        if d > dist: continue
        A = ag.setdefault((name, st), dict(agency=name, state=st, miles=d, town=town, chans={}))
        if d < A["miles"]: A.update(miles=d, town=town)
        ch = A["chans"].setdefault(f, dict(mhz=f, cats=set(), kind=kind, modes=set(), trunk=0, lapsed=lapsed, call=call))
        ch["cats"].add(cat); ch["modes"] |= set(modes); ch["trunk"] |= trunk
        if kind == "b": ch["kind"] = "b"
        if ch["lapsed"] and not lapsed: ch.update(lapsed=0, call=call)
    out = []
    for A in ag.values():
        ch = []
        for x in sorted(A["chans"].values(), key=lambda x: (x["kind"] != "b", x["mhz"])):
            x["cat"] = merge_cats(x.pop("cats")); x["modes"] = "".join(m for m in MODES if m in x["modes"]); ch.append(x)
        cats = [k for k in CATS if any(x["cat"] == k for x in ch)]
        out.append(dict(agency=A["agency"], state=A["state"], miles=round(A["miles"], 1), town=A["town"], cats=cats,
                        safety=any(k in SAFETY for k in cats), channels=ch))
    return sorted(out, key=lambda a: (a["miles"], a["agency"]))


def default_pick(agency):
    """The channels worth sweeping when a whole agency is ticked: its police/fire/EMS base and repeater channels."""
    ch = [x for x in agency["channels"] if not x["trunk"]]
    for f in (lambda x: x["cat"] in SAFETY and x["kind"] == "b", lambda x: x["kind"] == "b", lambda x: True):
        r = [x for x in ch if f(x)]
        if r: return r
    return []


# ---- the picked channels, in the scanner's database ----
COLS = ("id", "mhz", "agency", "state", "cat", "modes", "source", "call", "lapsed", "tone", "added", "last", "n", "peak", "steady", "mute", "gate")


def table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS ps_chan (id INTEGER PRIMARY KEY AUTOINCREMENT, mhz REAL, agency TEXT, state TEXT, cat TEXT, modes TEXT,
                 source TEXT, call TEXT, lapsed INTEGER, tone TEXT, added REAL, last REAL, n INTEGER DEFAULT 0, peak REAL, steady INTEGER DEFAULT 0,
                 mute INTEGER DEFAULT 0, gate INTEGER DEFAULT 0, UNIQUE (mhz, agency))""")
    have = {r[1] for r in c.execute("PRAGMA table_info(ps_chan)")}
    for k in ("mute", "gate"):
        if k not in have: c.execute(f"ALTER TABLE ps_chan ADD COLUMN {k} INTEGER DEFAULT 0")
    c.execute("""CREATE TABLE IF NOT EXISTS ps_call (id INTEGER PRIMARY KEY AUTOINCREMENT, mhz REAL, start REAL, secs REAL, tone REAL, kind TEXT,
                 up REAL, played INTEGER, why TEXT, info TEXT)""")
    if "info" not in {r[1] for r in c.execute("PRAGMA table_info(ps_call)")}: c.execute("ALTER TABLE ps_call ADD COLUMN info TEXT")


def selected(c):
    table(c); return [dict(zip(COLS, r)) for r in c.execute(f"SELECT {','.join(COLS)} FROM ps_chan ORDER BY COALESCE(last, 0) DESC, mhz")]


def clean(r, source):
    try: f = round(float(r.get("mhz")), 5)
    except (TypeError, ValueError): raise ValueError("the frequency must be a number in MHz")
    if not 1 <= f <= 6000: raise ValueError(f"{r.get('mhz')} isn't a frequency in MHz")
    t = lambda k, n: " ".join(str(r.get(k) or "").split())[:n]
    return dict(mhz=f, agency=t("agency", 80) or f"{f:g} MHz", state=t("state", 20), cat=r.get("cat") if r.get("cat") in CATS else "other",
                modes="".join(m for m in MODES if m in str(r.get("modes") or "")) or "a", source=source, call=t("call", 12),
                lapsed=int(r.get("lapsed") or 0), tone=t("tone", 20))


def add(c, rows, source):
    table(c); n = 0
    for r in rows:
        r = clean(r, source)
        n += c.execute("INSERT OR IGNORE INTO ps_chan (mhz, agency, state, cat, modes, source, call, lapsed, tone, added) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (*[r[k] for k in ("mhz", "agency", "state", "cat", "modes", "source", "call", "lapsed", "tone")], time.time())).rowcount
    return n


def _guess_cat(s):
    s = s.lower()
    p, f, e = "police" in s or "law" in s or "sheriff" in s, "fire" in s, "ems" in s or "ambul" in s or "rescue" in s
    return "dispatch" if (p and (f or e)) or "multi-dispatch" in s else "police" if p else "fire" if f else "ems" if e else "other"


def parse_csv(text):
    """Channels from a CSV file: any with a frequency column (MHz or Hz), or two plain columns: frequency, name."""
    text = str(text or "").lstrip("\ufeff")
    if len(text) > 2_000_000: raise ValueError("that file is too big")
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=max(",;\t", key=text[:2000].count)) if any(x.strip() for x in r)]
    if not rows: raise ValueError("the file is empty")
    num = lambda s: bool(re.match(r"^\s*\d+(\.\d+)?\s*$", s))
    head = [h.strip().lower() for h in rows[0]]
    if num(rows[0][0]): head = ["frequency", "name", "category", "mode", "tone"]
    else: rows = rows[1:]
    def col(*names):
        for n in names:
            for i, h in enumerate(head):
                if h == n: return i
        for n in names:
            for i, h in enumerate(head):
                if n in h: return i
    cf = col("frequency output", "frequency", "freq", "mhz"); cn = col("description", "name", "agency", "label", "alpha tag"); ca = col("agency", "alpha tag")
    ct, cm, cp = col("tag", "category", "service"), col("mode", "modulation"), col("pl output tone", "tone")
    if cf is None: raise ValueError("no frequency column found: the first line should name the columns, e.g. frequency,name")
    out, bad = [], 0; g = lambda r, i: r[i].strip() if i is not None and i < len(r) else ""
    for r in rows[:5000]:
        try: f = float(g(r, cf))
        except ValueError: bad += 1; continue
        if f > 10000: f /= 1e6
        md = g(r, cm).lower()
        name = g(r, cn) or g(r, ca); tag = g(r, ct)
        out.append(dict(mhz=f, agency=name, cat=_guess_cat(tag + " " + name), tone=g(r, cp),
                        modes="p" if "p25" in md else "m" if "dmr" in md else "n" if "nxdn" in md else "d" if md in ("d", "de") else "a"))
    if not out: raise ValueError("no channels found in that file")
    return out, bad


# ---- what to sweep ----
def ranges(freqs):
    """Cover the frequencies with as few one-tuning windows as possible: [(lo, hi, n)], busiest first when there are too many."""
    out, cur = [], []
    for f in sorted(set(freqs)) + [None]:
        if cur and (f is None or f - cur[0] > SPAN - 0.1):
            lo, hi = math.floor(round((cur[0] - 0.04) * 10, 4)) / 10, math.ceil(round((cur[-1] + 0.04) * 10, 4)) / 10
            out.append((round(lo, 1), round(hi, 1), len(cur))); cur = []
        if f is not None: cur.append(f)
    return sorted(sorted(out, key=lambda r: -r[2])[:MAX_RANGES])


def activity(freq, step, sweeps, chans):
    """For each frequency: (times heard, sweeps, strongest dB over the floor, last ts, always on?) from [(ts, max levels)]."""
    res = {}; n = len(sweeps)
    if not n: return res
    X = np.array([x for _, x in sweeps], dtype=np.float32); T = [t for t, _ in sweeps]
    for f in chans:
        off = np.abs(freq - f); own = off <= max(0.0055, step * 0.75)
        near = (off <= 0.5) & (off > 0.02); side = (off > 0.0055) & (off <= 0.0205) & ~own
        if not own.any() or near.sum() < 5: continue
        lv = X[:, own].max(1); up = lv - np.median(X[:, near], axis=1)
        hit = up >= HEARD_DB
        if side.any(): hit &= lv >= X[:, side].max(1)              # a neighbour's signal spilling over isn't this channel
        k = np.flatnonzero(hit)
        res[f] = (len(k), n, float(up[k].max()) if len(k) else 0.0, T[k[-1]] if len(k) else None, n >= 6 and len(k) >= 0.9 * n)
    return res


def note_activity(c, res):
    for f, (k, n, pk, last, steady) in res.items():
        if steady: c.execute("UPDATE ps_chan SET steady = 1 WHERE mhz = ?", (f,))
        elif k: c.execute("UPDATE ps_chan SET last = ?, n = n + ?, peak = MAX(COALESCE(peak, 0), ?), steady = 0 WHERE mhz = ?", (last, k, round(pk, 1), f))
        elif n >= 6: c.execute("UPDATE ps_chan SET steady = 0 WHERE mhz = ? AND steady", (f,))


# ---- following: play whichever picked channel is talking (follow.py) ----
def followable(modes): return bool(set(modes) & ({"a"} | digital.LETTERS()))


def nac_value(s):
    """'895 NAC', 'NAC 37F' -> '895': the code that tells P25 agencies on one frequency apart, as a CTCSS tone does for analog."""
    m = re.search(r"\b([0-9A-F]{3})\s*NAC\b|\bNAC\s*([0-9A-F]{3})\b", str(s or ""), re.I); return (m[1] or m[2]).upper() if m else None


def follow_list(rows, can=lambda f: True):
    """The picked channels follow mode visits, one entry per frequency. `gate` rows play only with their own tone, so a
    frequency is filtered only when every agency picked on it asks for that."""
    by = {}
    for r in rows:
        if not r["mute"] and not r["steady"] and followable(r["modes"]) and can(r["mhz"]): by.setdefault(r["mhz"], []).append(r)
    out = []
    for f, L in sorted(by.items()):
        t = [tone_value(r["tone"]) for r in L]
        out.append(dict(mhz=f, name=" / ".join(dict.fromkeys(r["agency"] for r in L)), modes="".join(sorted({m for r in L for m in r["modes"]})),
                        tones=set(t) if all(r["gate"] and x for r, x in zip(L, t)) else None))
    return out


def match(rows, mhz, tone, info=None):
    """The picked channels a call can belong to: by its tone or NAC where several agencies share the frequency."""
    L = [r for r in rows if abs(r["mhz"] - mhz) < 1e-5]; tone = tone or (info or {}).get("nac")
    if not tone: return L
    t = [((nac_value if info else tone_value)(r["tone"]), r) for r in L]
    return [r for x, r in t if x == tone] or [r for x, r in t if not x] or L


def who(rows, mhz, tone, info=None):
    return " / ".join(dict.fromkeys(r["agency"] for r in match(rows, mhz, tone, info))) or f"{mhz:g} MHz"


def _same_call(c, k):
    """The logged call this one continues: a digital call that can't be played is left and looked at again, and is still one call."""
    if k["played"] or not k.get("info"): return None
    r = c.execute("SELECT id, start, secs, kind, played, info FROM ps_call WHERE mhz = ? ORDER BY start DESC LIMIT 1", (k["mhz"],)).fetchone()
    if not r or r[3] != k["kind"] or r[4] or not 0 <= k["start"] - (r[1] + r[2]) < 20: return None
    old = json.loads(r[5] or "{}"); same = all(old.get(x) == k["info"].get(x) for x in ("nac", "cc", "tg", "to", "slot", "control"))
    if not same: return None
    units = list(dict.fromkeys((old.get("units") or []) + (k["info"].get("units") or [])))
    c.execute("UPDATE ps_call SET secs = ?, info = ? WHERE id = ?", (round(k["start"] + k["secs"] - r[1], 1), json.dumps({**old, **k["info"], **({"units": units} if units else {})}), r[0]))
    return r[0]


def call_add(c, k):
    if not _same_call(c, k):
        c.execute("INSERT INTO ps_call (mhz, start, secs, tone, kind, up, played, why, info) VALUES (?,?,?,?,?,?,?,?,?)",
                  (k["mhz"], k["start"], k["secs"], k["tone"], k["kind"], k["up"], int(k["played"]), k["why"], json.dumps(k["info"]) if k.get("info") else None))
    for r in match(selected(c), k["mhz"], k["tone"], k.get("info")):
        c.execute("UPDATE ps_chan SET last = ?, n = n + 1, peak = MAX(COALESCE(peak, 0), ?), steady = 0 WHERE id = ?", (k["start"] + k["secs"], k["up"], r["id"]))
    c.execute("DELETE FROM ps_call WHERE start < ?", (time.time() - 90 * 86400,))


def calls(c, rows, limit=30):
    out = []
    for i, f, t, s, to, k, u, p, inf in c.execute("SELECT id, mhz, start, secs, tone, kind, up, played, info FROM ps_call ORDER BY start DESC LIMIT ?", (limit,)):
        inf = json.loads(inf) if inf else None
        out.append(dict(id=i, mhz=f, start=t, secs=s, tone=to, kind=k, up=u, played=bool(p), name=who(rows, f, to, inf), info=inf,
                        text=digital.describe(k, inf) if inf else None))
    return out


def tones_heard(c):
    out = {}
    for f, t, n in c.execute("SELECT mhz, tone, COUNT(*) FROM ps_call WHERE tone IS NOT NULL GROUP BY mhz, tone ORDER BY COUNT(*) DESC"): out.setdefault(f, []).append([t, n])
    return out


class Source:
    """What follow mode scans and where its calls go (scanner.run_follow): the picked channels here, walkies.Source for walkie-talkies."""
    what = "police & fire channels"; options = {}

    def __init__(self): self.rows = []
    def load(self, c): self.rows = selected(c)
    def chans(self, can): return follow_list(self.rows, can)
    def name(self, mhz, tone=None, info=None): return who(self.rows, mhz, tone, info)
    def audio(self, pcm): pass

    def drop(self): pass
    def ended(self, k): k["name"] = self.name(k["mhz"], k["tone"], k.get("info"))

    def add(self, c, k): call_add(c, k)
