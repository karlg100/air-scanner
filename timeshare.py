"""How a receiver's time is divided.

A receiver does one thing at a time: sweep a band, listen for sensors, read radio stations, survey Wi-Fi. By itself each of those
runs by a clock of its own (its receiver settings), and whatever is due goes first. With shares set on the page ("Scan time"),
every job gets the part of the time it was given instead: the job that is furthest behind its share goes next, so a share holds
whatever the others do. Shares are kept in meta time_shares = {receiver: {on, shares: {job: percent}, turns: {job: seconds},
every: {band: sweep it every N rounds}, ts}}.

Jobs are named "sweep" (all of the receiver's sweeps and the captures between them), "listen:<band>:<listener>" and "task:<id>"
(Receiver.tasks()). The scanner writes the ones a receiver has to meta time_jobs:<receiver>, and how long each really had to the
table rx_time, whether shares are set or not.
"""
import json, sqlite3, threading, time

KEY = "time_shares"
BUCKET_S = 120                         # rx_time has a row per job and stretch of this length
KEEP_S = 25 * 3600
FLUSH_S = 15
TURN = (3, 30)                         # a listening turn, seconds: someone who presses Play waits for the end of it
EVERY = (1, 2, 3, 5, 10, 20)
NEW_SHARE = 5.0                        # a job that came after the shares were set
MIN_SWEEP = 5.0                        # percent: everything the page shows comes from sweeps
EXTRA = {"you": "Used by you", "unknown": "Recording unknown signals"}       # not shared out: these go first


def jobs_key(rx): return f"time_jobs:{rx}"


def table(db):
    db.execute("CREATE TABLE IF NOT EXISTS rx_time (rx TEXT, t0 INTEGER, job TEXT, secs REAL, turns INTEGER, gap REAL, PRIMARY KEY (rx, t0, job))")


def config(meta, rx):
    """This receiver's shares if they're set and on, else None. meta: {key: text}."""
    try: c = (json.loads(meta.get(KEY) or "{}") or {}).get(rx)
    except ValueError: return None
    return c if c and c.get("on") else None


def weights(cfg, jobs):
    """{job id: share} of the jobs that can run now. They needn't add up to 100: a job that can't run leaves its time to the others."""
    S = cfg.get("shares") or {}
    return {j["id"]: float(S.get(j["id"], NEW_SHARE)) * float(j.get("boost") or 1) for j in jobs if j.get("ready", True)}


class Clock:
    """Which job is next. Each job's time used, divided by its share, is its reading; the lowest reading goes first."""
    def __init__(self):
        self.v = {}; self.hold = {}; self.now = 0.0; self.ts = None; self.new = 0

    def configure(self, ts):
        if ts != self.ts: self.ts, self.v, self.now, self.new = ts, {}, 0.0, 0

    def start(self, k, turn, w):
        """The first reading of a job: part of one turn ahead, a different part for each. If all began at 0, every small job would have
        its first turn before a large one had its second: minutes, after each restart."""
        self.new += 1; self.v[k] = self.now + (self.new * 0.618) % 1 * (turn or 0) / max(w, 1e-6)

    def pick(self, w, t, turns=None):
        """w: {job: share}, t: now, turns: {job: about how long a turn is, seconds}."""
        can = {k: x for k, x in w.items() if x > 0 and self.hold.get(k, t) <= t}
        if not can: return None
        for k in can:
            if k not in self.v: self.start(k, (turns or {}).get(k), can[k])
            self.v[k] = max(self.v[k], self.now)                           # time away doesn't add up to a long turn afterwards
        k = min(can, key=lambda k: (self.v[k], -can[k])); self.now = self.v[k]
        return k

    def used(self, k, secs, w):
        self.v[k] = self.v.get(k, self.now) + max(secs, 0.05) / max(w, 1e-6)

    def rest(self, k, until): self.hold[k] = until


class Ledger:
    """What a receiver's time went to, added up in memory and written every FLUSH_S."""
    def __init__(self, rx):
        self.rx = rx; self.rows = {}; self.last = {}; self.t_start = time.monotonic(); self.t_flush = 0.0; self.lock = threading.Lock(); self.pruned = 0.0

    def add(self, job, secs, turns=1):
        """`job` just ended after `secs`."""
        now, mono = time.time(), time.monotonic(); start = now - secs
        gap = max(0.0, mono - secs - self.last.get(job, self.t_start)); self.last[job] = mono
        with self.lock:
            t = start
            while True:                                     # a long one is spread over the stretches it covers
                b = int(t // BUCKET_S) * BUCKET_S; end = min(now, b + BUCKET_S); r = self.rows.setdefault((b, job), [0.0, 0, 0.0])
                r[0] += max(0.0, end - t)
                if t == start: r[1] += turns; r[2] = max(r[2], gap)
                if end >= now: break
                t = end

    def flush(self, db, force=False):
        if not force and time.monotonic() - self.t_flush < FLUSH_S: return
        self.t_flush = time.monotonic()
        with self.lock: rows, self.rows = self.rows, {}
        if not rows: return
        try:
            table(db)
            db.executemany("INSERT INTO rx_time VALUES (?,?,?,?,?,?) ON CONFLICT(rx, t0, job) DO UPDATE SET secs = secs + excluded.secs, "
                           "turns = turns + excluded.turns, gap = max(gap, excluded.gap)", [(self.rx, b, j, *r) for (b, j), r in rows.items()])
            if time.time() - self.pruned > 3600:
                self.pruned = time.time(); db.execute("DELETE FROM rx_time WHERE rx = ? AND t0 < ?", (self.rx, time.time() - KEEP_S))
            db.commit()
        except sqlite3.OperationalError:                    # busy: with the next ones
            db.rollback()
            with self.lock:
                for k, r in rows.items():
                    o = self.rows.setdefault(k, [0.0, 0, 0.0]); o[0] += r[0]; o[1] += r[1]; o[2] = max(o[2], r[2])


# ---- for the web page and MCP ----
def usage(db, rx, since, now=None):
    """{job: {pct, turns, every_s, longest_s, turn_s}} of the time recorded since then, and how many seconds that is."""
    now = now or time.time()
    try: rows = db.execute("SELECT job, sum(secs), sum(turns), max(gap), min(t0) FROM rx_time WHERE rx = ? AND t0 >= ? GROUP BY job", (rx, since - BUCKET_S / 2)).fetchall()
    except sqlite3.OperationalError: return {}, 0.0
    if not rows: return {}, 0.0
    span = max(1.0, now - min(r[4] for r in rows), sum(r[1] for r in rows if r[0] != "round"))
    return {j: dict(pct=round(100 * s / span, 1), turns=n, every_s=round(span / n, 1) if n else None, longest_s=round(g, 1), turn_s=round(s / n, 2) if n else None)
            for j, s, n, g, _ in rows}, span


def even(shares):
    """Scaled to add up to 100."""
    t = sum(shares.values()); return {k: round(100 * v / t, 2) for k, v in shares.items()} if t > 0 else {k: round(100 / len(shares), 2) for k in shares}


def current(jobs, cfg, day, span):
    """{job: percent, together 100}: the shares set, or without any how the time goes by itself. day, span: usage() of the last day."""
    S = cfg.get("shares") or {}
    if cfg.get("on") and S: out = {j["id"]: S.get(j["id"], NEW_SHARE) for j in jobs}
    elif span >= 1200: out = {j["id"]: (day.get(j["id"]) or {}).get("pct", 0) for j in jobs}
    else: out = {j["id"]: j.get("usual") or 0 for j in jobs if j["id"] != "sweep"}; out["sweep"] = max(MIN_SWEEP, 100 - sum(out.values()))
    return even(out)


def summary(db, meta, names):
    """What the Scan time dialog shows, per receiver that has jobs."""
    now = time.time(); out = []
    try: cfgs = json.loads(meta.get(KEY) or "{}") or {}
    except ValueError: cfgs = {}
    for k in sorted(k for k in meta if k.startswith("time_jobs:")):
        rx = k.split(":", 1)[1]
        try: J = json.loads(meta[k])
        except ValueError: continue
        if rx not in names or not J.get("jobs"): continue
        c = cfgs.get(rx) or {}; on = bool(c.get("on")); since = max(now - 3600, float(c.get("ts") or 0))
        U, span = usage(db, rx, since, now); day, dspan = usage(db, rx, now - 86400, now); jobs = J["jobs"]; S = c.get("shares") or {}
        start = current(jobs, c, day, dspan); jobs = [dict(j, share=start[j["id"]], turn_s=(c.get("turns") or {}).get(j["id"], j.get("turn_s")), own=j["id"] in (c.get("turns") or {}),
                                          used=U.get(j["id"]), typical_s=((day.get(j["id"]) or {}).get("turn_s") if j["id"] not in (c.get("turns") or {}) else None)) for j in jobs]
        bands = [dict(b, own=b["id"] in (c.get("every") or {}), every=(c.get("every") or {}).get(b["id"], b["every"])) for b in J.get("bands") or []]
        out.append(dict(id=rx, name=names[rx], on=on, set_before=bool(S), jobs=jobs, bands=bands, round=U.get("round"), measured_s=round(min(span, now - since), 0),
                        extra=[dict(id=e, title=t, pct=U[e]["pct"]) for e, t in EXTRA.items() if e in U and U[e]["pct"] >= 0.1]))
    return dict(now=now, receivers=out, turn=TURN, every=EVERY, min_sweep=MIN_SWEEP)


def _num(v, lo, hi, what):
    try: v = float(v)
    except (TypeError, ValueError): raise ValueError(f"{what}: not a number")
    if not lo <= v <= hi: raise ValueError(f"{what} must be {lo:g}–{hi:g}")
    return v


def save(db, body, known):
    """Set, change or turn off one receiver's shares. body: {rx, on?, shares?, turns?, every?}; known: the receiver's time_jobs."""
    rx = body.get("rx"); ids = {j["id"]: j for j in (known or {}).get("jobs") or []}; bands = {b["id"] for b in (known or {}).get("bands") or []}
    if not ids: raise ValueError("this receiver has reported nothing to divide its time over yet")
    db.execute("BEGIN IMMEDIATE")
    try:
        r = db.execute("SELECT value FROM meta WHERE key = ?", (KEY,)).fetchone(); C = json.loads(r[0]) if r else {}; c = dict(C.get(rx) or {})
        for k, allowed in (("shares", ids), ("turns", ids), ("every", bands)):
            if not isinstance(body.get(k) or {}, dict): raise ValueError(f"{k} must be an object")
            bad = [x for x in body.get(k) or {} if x not in allowed]
            if bad: raise ValueError(f"{k}: this receiver has no {', '.join(map(str, bad))}. It has {', '.join(sorted(allowed))}")
        if body.get("shares") is not None:
            S = {j: _num(v, 0, 100, f"the share of {j}") for j, v in body["shares"].items()}
            missing = [j for j in ids if j not in S]
            if missing and sum(S.values()) < 100:                      # those not named divide what's left, as they did before
                now = current(list(ids.values()), c, *usage(db, rx, time.time() - 86400)); old = {j: now[j] for j in missing}; left = 100 - sum(S.values()); t = sum(old.values()) or 1
                S.update({j: left * v / t for j, v in old.items()} if sum(old.values()) else {j: left / len(old) for j in old})
            elif missing: S.update({j: 0.0 for j in missing})
            S = even(S)
            if "sweep" in ids and S["sweep"] < MIN_SWEEP - 0.01: raise ValueError(f"sweeps need at least {MIN_SWEEP:g}%: the charts and the list of signals come from them")
            c["shares"] = S
        if body.get("turns") is not None: c["turns"] = {j: _num(v, *TURN, f"the turn of {j}") for j, v in body["turns"].items() if ids[j].get("adjustable")}
        if body.get("every") is not None:
            c["every"] = {b: int(_num(v, 1, max(EVERY), f"the rounds of {b}")) for b, v in body["every"].items()}
        c["on"] = bool(body.get("on", True))
        if c["on"] and not c.get("shares"): raise ValueError("no shares given")
        c["ts"] = time.time(); C[rx] = c
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (KEY, json.dumps(C))); db.commit()
    except BaseException:
        db.rollback(); raise
    return c
