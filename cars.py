"""Cars, by their tire pressure sensors: which sensors belong to one car, and a log of when each car was heard.

  tire_sensor   every sensor ever heard, with a number of its own and the name someone gave its car
  tire_visit    a line per sensor and visit: from when to when, how often it was read, its last pressure and temperature
  tire_listen   how long the scanner listened, per band and hour: a count of visits means little without it

A visit isn't a message: a parked car sends one a minute. It ends once a sensor hasn't been heard for LEFT_S of listening (not of
time: with a few seconds of listening every few minutes, a parked car is silent for hours), or for AWAY_S at the latest.

Nothing in a message says which car it's from, so the cars are a guess, made anew from the log whenever it's asked for (_links):
  - numbers that are alike (the same last three hex digits, or close together) and heard at the same time: sensors made as a set
  - passing within PASS_S of each other, time and again
  - for parked cars: coming and leaving together, time and again. Being parked at the same time says nothing.
The log stays in the scanner's own database, and is kept until it's deleted; the raw messages go after 14 days like everything else."""
import json, sqlite3, time
from collections import Counter

KIND = "car"
LEFT_S, AWAY_S = 600, 12 * 3600
STAY_S = 600                                 # heard for longer than this: parked, not passing
PASS_S, ALIGN_S = 15, 900                    # how close two sensors of a passing car are heard; how close a parked one's come and leave
MOST = 5                                     # tires on a car, with the spare
SEED_GAP_S = 3 * 3600                        # in messages from before there was a log: how long a silence ends a visit
DAY = 86400
_CACHE = {}


def table(db):
    """The tables; the first time, filled from the messages that are still there."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tire_listen'").fetchone(): return
    db.commit(); db.execute("BEGIN IMMEDIATE")
    try:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tire_listen'").fetchone(): db.rollback(); return
        db.execute("CREATE TABLE tire_sensor (no INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT, sensor TEXT, name TEXT, UNIQUE (model, sensor))")
        db.execute("CREATE TABLE tire_visit (id INTEGER PRIMARY KEY, no INTEGER, band TEXT, first REAL, last REAL, n INTEGER, psi REAL, temp REAL, snr REAL, freq REAL, quiet REAL, open INTEGER)")
        db.execute("CREATE INDEX tire_visit_no ON tire_visit(no, first)"); db.execute("CREATE INDEX tire_visit_open ON tire_visit(open)")
        db.execute("CREATE TABLE tire_listen (band TEXT, hour INTEGER, secs REAL, PRIMARY KEY (band, hour))")
        db.execute("INSERT INTO tire_listen VALUES ('', ?, 0)", (int(time.time() // 3600),))              # since when it's been counted
        try: old = db.execute("SELECT band, ts, model, dev_id, freq, snr, data FROM decodes WHERE band IN ('ism315', 'ism433') AND data LIKE '%\"TPMS\"%' ORDER BY ts").fetchall()
        except sqlite3.OperationalError: old = []
        for band, ts, model, i, f, snr, data in old:
            try: d = json.loads(data)
            except ValueError: continue
            if is_tire(d) and i: _add(db, band, dict(d, model=model, id=i, ts=ts, freq_mhz=f, snr=snr), SEED_GAP_S)
        db.execute("UPDATE tire_visit SET open = 0 WHERE last < ?", (time.time() - SEED_GAP_S,)); db.commit()
    except Exception: db.rollback(); raise


def is_tire(d): return d.get("type") == "TPMS"


def psi_of(d):
    if d.get("pressure_PSI") is not None: return float(d["pressure_PSI"])
    return float(d["pressure_kPa"]) / 6.894757 if d.get("pressure_kPa") is not None else None


def _add(db, band, d, gap):
    k = (d["model"], str(d["id"])); r = db.execute("SELECT no FROM tire_sensor WHERE model = ? AND sensor = ?", k).fetchone()
    no = r[0] if r else db.execute("INSERT INTO tire_sensor (model, sensor) VALUES (?, ?)", k).lastrowid; ts = d["ts"]
    v = db.execute("SELECT id, first, last, open, snr FROM tire_visit WHERE no = ? ORDER BY last DESC LIMIT 1", (no,)).fetchone(); new = (psi_of(d), d.get("temperature_C"), d.get("freq_mhz"))
    if v and v[3] and ts - v[2] < gap:
        db.execute("UPDATE tire_visit SET first = MIN(first, ?), last = MAX(last, ?), n = n + 1, psi = COALESCE(?, psi), temp = COALESCE(?, temp), freq = COALESCE(?, freq), snr = ?, quiet = 0 WHERE id = ?",
                   (ts, ts, *new, max((s for s in (v[4], d.get("snr")) if s is not None), default=None), v[0]))
    else:
        if v: db.execute("UPDATE tire_visit SET open = 0 WHERE no = ?", (no,))
        db.execute("INSERT INTO tire_visit (no, band, first, last, n, psi, temp, freq, snr, quiet, open) VALUES (?,?,?,?,1,?,?,?,?,0,1)", (no, band, ts, ts, *new, d.get("snr")))


def heard(db, band, decs, secs):
    """A receiver listened on `band` for `secs` and decoded `decs`: note both. Bands where no tire was ever heard cost nothing."""
    L = [d for d in decs if is_tire(d) and d.get("id") not in (None, "")]
    if band != "ism315" and not L and not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tire_listen'").fetchone(): return
    table(db); now = time.time()
    if L or band == "ism315" or db.execute("SELECT 1 FROM tire_listen WHERE band = ? LIMIT 1", (band,)).fetchone():
        db.execute("INSERT INTO tire_listen VALUES (?, ?, ?) ON CONFLICT (band, hour) DO UPDATE SET secs = secs + excluded.secs", (band, int(now // 3600), secs))
        db.execute("UPDATE tire_visit SET quiet = quiet + ? WHERE open = 1 AND band = ?", (secs, band))
        for d in sorted(L, key=lambda d: d["ts"]): _add(db, band, d, AWAY_S)
        db.execute("UPDATE tire_visit SET open = 0 WHERE open = 1 AND (quiet >= ? OR last < ?)", (LEFT_S, now - AWAY_S))
    db.commit()


# ---- which sensors are one car ----
def alike(a, b):
    """Numbers as sensors made in one batch have: the last three hex digits the same, or a few thousand apart."""
    try: x, y = int(a, 16), int(b, 16)
    except (ValueError, TypeError): return False
    return x != y and ((x ^ y) & 0xFFF == 0 or abs(x - y) < 4096)


def _links(S, V):
    """S: {no: (model, sensor, name)}, V: visits by first [(no, first, last, open)] -> [(sure, times together, a, b, why)], the best first."""
    near, over, park, passes, stays = Counter(), Counter(), Counter(), Counter(), Counter(); act = []
    for v in V:
        no, a, b, op = v; stay = b - a >= STAY_S; (stays if stay else passes)[no] += 1
        act = [w for w in act if w[2] >= a - PASS_S]                                    # everything that was still being heard
        for w in act:
            if w[0] == no or S[w[0]][0] != S[no][0]: continue
            k = (min(no, w[0]), max(no, w[0])); over[k] += 1; stay2 = w[2] - w[1] >= STAY_S
            if not stay and not stay2: near[k] += 1
            elif stay and stay2 and not op and not w[3] and abs(a - w[1]) < ALIGN_S and abs(b - w[2]) < ALIGN_S: park[k] += 1
        act.append(v)
    out = []; by = {}
    for no, (m, i, _) in S.items(): by.setdefault(m, []).append((no, i))
    for m, L in by.items():                                                             # numbers that are alike, by their endings and by their size
        E, pairs = {}, set()
        for no, i in L: E.setdefault(i[-3:].lower(), []).append((no, i))
        for g in E.values(): pairs |= {(min(a, b), max(a, b)) for a, _ in g for b, _ in g if a != b} if len(g) <= 2 * MOST else set()
        try: O = sorted((int(i, 16), no) for no, i in L)
        except ValueError: O = []
        for j, (x, a) in enumerate(O):
            for y, b in O[j + 1:j + 1 + MOST]:
                if y - x < 4096: pairs.add((min(a, b), max(a, b)))
        for k in pairs:
            if not alike(S[k[0]][1], S[k[1]][1]): continue
            if over[k]: out.append((2, over[k], *k, "numbers alike and heard together"))
            elif len(L) < 200: out.append((0, 0, *k, "numbers alike, not heard together yet"))        # among many more, some are alike by chance
    known = {(l[2], l[3]) for l in out if l[0]}
    for k in {*near, *park} - known:
        n = near[k] + park[k]; least = min(passes[k[0]] + stays[k[0]], passes[k[1]] + stays[k[1]])
        if least >= 5 and n / least < 0.2: continue                                     # met in traffic once, and on their own ever since
        out.append((2 if n >= 3 else 1, n, *k, f"heard together {n} time{'s' if n > 1 else ''}"))
    return sorted(out, reverse=True)


def _groups(S, V):
    """-> {car number: (sensor numbers, "likely" or "possible" or None for a single sensor, why)}. A car has the number of its first sensor."""
    G = {no: {no} for no in S}; sure = {no: [] for no in S}
    for q, n, a, b, why in _links(S, V):
        ga, gb = G[a], G[b]
        if ga is gb or len(ga) + len(gb) > MOST: continue
        ra, rb = min(ga), min(gb); ga |= gb; new = sure.pop(ra) + sure.pop(rb) + [(q, why)]; sure[min(ga)] = new
        for x in ga: G[x] = ga
    return {no: (sorted(G[no]), None if not L else "likely" if min(q for q, _ in L) == 2 else "possible", "; ".join(sorted({w for _, w in L}))) for no, L in sure.items()}


def _load(db):
    """Everything there is, worked out: {car number: car}. Kept until the log changes."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'tire_listen'").fetchone(): return {}
    path = db.execute("PRAGMA database_list").fetchone()[2]
    sig = (path, *db.execute("SELECT COUNT(*), MAX(id), MAX(last), SUM(n), SUM(open) FROM tire_visit").fetchone(), *db.execute("SELECT COUNT(*), GROUP_CONCAT(name, '|') FROM tire_sensor").fetchone())
    if _CACHE.get("sig") == sig: return _CACHE["cars"]
    S = {r[0]: r[1:] for r in db.execute("SELECT no, model, sensor, name FROM tire_sensor")}; V = {}; order = []
    for r in db.execute("SELECT no, first, last, n, psi, temp, snr, freq, open, band FROM tire_visit ORDER BY first"):
        if r[0] in S: V.setdefault(r[0], []).append(r); order.append((r[0], r[1], r[2], r[8]))
    cars = {}
    for car, (nos, conf, why) in _groups({n: s for n, s in S.items() if n in V}, order).items():
        T = []                                                                           # the visits of its tires, put together
        for v in sorted((v for n in nos for v in V[n]), key=lambda v: v[1]):
            if T and v[1] <= T[-1]["last"] + LEFT_S: t = T[-1]
            else: T.append(dict(first=v[1], last=v[2], n=0, open=False, tires={})); t = T[-1]
            t["last"] = max(t["last"], v[2]); t["n"] += v[3]; t["open"] |= bool(v[8]); t["tires"][v[0]] = (v[4], v[5])
        cars[car] = dict(no=car, name=next((S[n][2] for n in nos if S[n][2]), None), model=S[car][0], conf=conf, why=why, visits=T, sensors=[(S[n][1], V[n][-1]) for n in nos])
    _CACHE.update(sig=sig, cars=cars); return cars


# ---- for people ----
def _span(vals, unit, f="{:.0f}"):
    if not vals: return None
    a, b = f.format(min(vals)), f.format(max(vals)); return f"{a} {unit}" if a == b else f"{a} to {b} {unit}"


def _dur(s): return f"{s:.0f} s" if s < 90 else f"{s / 60:.0f} min" if s < 5400 else f"{s / 3600:.1f} h" if s < 2 * DAY else f"{s / DAY:.0f} days"


def _times(n): return "once" if n == 1 else f"{n} times"


def _state(v, now):
    """What one visit was: 'here for 3.0 h', 'stayed 40 min' or 'passed by'."""
    if v["last"] - v["first"] < STAY_S: return "passed by"
    return ("here for " if v["open"] and now - v["last"] < AWAY_S else "stayed ") + _dur(v["last"] - v["first"])


def _said(v): return ", ".join(x for x in (f"{len(v['tires'])} tire{'s' if len(v['tires']) > 1 else ''}", _span([p for p, _ in v["tires"].values() if p is not None], "psi"), _span([t for _, t in v["tires"].values() if t is not None], "°C")) if x)


def _usual(T):
    """When it's mostly heard, once there are enough visits to say."""
    if len(T) < 5: return None
    L = [time.localtime(v["first"]) for v in T]; H = Counter(t.tm_hour for t in L); h = max(range(24), key=lambda h: (H[h] + H[(h + 1) % 24], H[h])); n = H[h] + H[(h + 1) % 24]; out = []
    wd = sum(t.tm_wday < 5 for t in L); out += ["weekdays"] if wd >= 0.9 * len(L) else ["weekends"] if wd <= 0.1 * len(L) else []
    if n >= 0.4 * len(L): out.append(f"{h}:00 to {(h + 2) % 24}:00 ({n} of {len(L)} visits)")
    return ", ".join(out) or "no fixed time"


def _windows(now):
    t = time.localtime(now); day = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    return (("Today", "today", day), ("Last 7 days", "week", now - 7 * DAY), ("Last 30 days", "month", now - 30 * DAY), ("Last 12 months", "year", now - 365 * DAY))


def _counts(T, now):
    """{"today": (visits, days)...}. A visit counts in every window it reaches into."""
    out = {}
    for _, k, t0 in _windows(now):
        W = [v for v in T if v["last"] >= t0]; D = set()
        for v in W:
            a = max(v["first"], t0)
            while a < v["last"]: D.add(time.strftime("%F", time.localtime(a))); a += DAY
            D.add(time.strftime("%F", time.localtime(v["last"])))
        out[k] = (len(W), len(D))
    return out


def listened(db, band, now):
    """How long the scanner listened on a band -> {"since": when the count began, "today": hours, "week": ...}"""
    since = db.execute("SELECT MIN(hour) FROM tire_listen WHERE band IN (?, ?)", (band, "" if band == "ism315" else band)).fetchone()[0]
    return dict({k: round(db.execute("SELECT COALESCE(SUM(secs), 0) FROM tire_listen WHERE band = ? AND hour >= ?", (band, int(t0 // 3600))).fetchone()[0] / 3600, 2) for _, k, t0 in _windows(now)},
                since=(since if since is not None else int(now // 3600)) * 3600)


def _bands(C): return sorted({s[1][9] for c in C.values() for s in c["sensors"]})


def _item(c, now, L):
    T = c["visits"]; v = T[-1]; N = _counts(T, now); no, model = c["no"], c["model"]; last = [s[1] for s in c["sensors"]]; F = {}
    for label, k, _ in _windows(now):
        n, days = N[k]; F[label] = ("not heard" if not n else _times(n) + (f", on {days} days" if days > 1 else ""))
    F.update({"Ever": f"{_times(len(T))} since {time.strftime('%b %-d, %Y', time.localtime(T[0]['first']))}", "Mostly heard": _usual(T)})
    for i, (sensor, r) in enumerate(c["sensors"], 1):
        F[f"Tire {i}"] = ", ".join(x for x in (_span([r[4]] if r[4] is not None else [], "psi"), _span([r[5]] if r[5] is not None else [], "°C"), time.strftime("%b %-d", time.localtime(r[2])) if max(x[2] for x in last) - r[2] > DAY else None, f"no. {sensor}") if x)
    F.update({"Sensor type": model, "One car because": c["why"] or None}); F = {k: x for k, x in F.items() if x}
    return dict(kind=KIND, id=str(no), model=None, title=c["name"] or f"Car {no}", line=f"{_state(v, now)} · {_said(v)}", confidence=c["conf"] or "decoded", fields=F,
                data=dict(visits=len(T), named=bool(c["name"]), tires=len(c["sensors"]), listened_h=L, **{k: x[0] for k, x in N.items()}), band=last[-1][9], freq=round(last[-1][7], 4) if last[-1][7] else None,
                source="tire sensors", device=None, n=sum(x["n"] for x in T), first=T[0]["first"], last=max(x["last"] for x in T), line_ts=v["last"], at={k: v["last"] for k in F}, rssi=None, snr=max((r[6] for r in last if r[6] is not None), default=None), lat=None, lon=None)


def items(db, t0=0, t1=None, band=None):
    """Every car heard in a window, as decoded.items() gives every other kind."""
    now = time.time(); C = _load(db); t1 = t1 or now
    if not C: return []
    L = {b: listened(db, b, now) for b in _bands(C)}
    return sorted((_item(c, now, L[c["sensors"][-1][1][9]]) for c in C.values() if any(v["last"] >= t0 and v["first"] <= t1 for v in c["visits"]) and (band is None or any(s[1][9] == band for s in c["sensors"]))), key=lambda e: -e["last"])


def summary(db):
    """For the head of the list: how many cars, and how long the scanner listened on each band they were heard on."""
    C = _load(db)
    if not C: return dict(cars=0)
    now = time.time(); return dict(cars=len(C), listened_h={b: listened(db, b, now) for b in _bands(C)})


def log(db, car, limit=200):
    """A car's visits, newest first: [{ts, until, line, n, tires, open}]"""
    c = _load(db).get(int(car)); now = time.time()
    return [dict(ts=v["first"], until=v["last"], line=f"{_state(v, now)} · {_said(v)}", n=v["n"], tires=len(v["tires"]), open=v["open"]) for v in reversed(c["visits"][-limit:])] if c else []


def rename(db, car, name):
    """Give a car a name; an empty one takes it away. It's kept with the car's first sensor, so it survives being regrouped."""
    c = _load(db).get(int(car)); name = " ".join(str(name or "").split())[:40] or None
    if not c: raise ValueError("no such car")
    for sensor, _ in c["sensors"]: db.execute("UPDATE tire_sensor SET name = NULL WHERE model = ? AND sensor = ?", (c["model"], sensor))
    db.execute("UPDATE tire_sensor SET name = ? WHERE no = ?", (name, c["no"])); db.commit(); return dict(id=str(c["no"]), name=name)


def forget(db, car):
    """Delete a car's log and its sensors' messages. If it's heard again it starts afresh, with a new number."""
    c = _load(db).get(int(car))
    if not c: raise ValueError("no such car")
    for sensor, _ in c["sensors"]:
        no = db.execute("SELECT no FROM tire_sensor WHERE model = ? AND sensor = ?", (c["model"], sensor)).fetchone()[0]
        db.execute("DELETE FROM tire_visit WHERE no = ?", (no,)); db.execute("DELETE FROM tire_sensor WHERE no = ?", (no,))
        db.execute("DELETE FROM decodes WHERE band IN ('ism315', 'ism433') AND model = ? AND dev_id = ?", (c["model"], sensor))
    db.commit(); return dict(forgotten=str(c["no"]))
