#!/usr/bin/env python3
"""air-scanner web UI: serves index.html and JSON from the capture database."""
import collections, os, json, time, base64, sqlite3, subprocess, threading, re
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import numpy as np
import classify as clf
import aircraft
import antennas
import channels
import unknowns
import decoded, nearby, cars, timeshare, walkies

DB_PATH = os.environ.get("AIRSCAN_DB", os.path.expanduser("~/air-scanner/data/airscan.db"))
HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("AIRSCAN_HTTP_PORT", "8080"))

RADIO = "/usr/local/lib/air-scanner/radio.sh"          # root's copy (scripts/install.sh): sudo allows this one
if not os.path.exists(RADIO): RADIO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "radio.sh")

def win_of(q, default_s, min_s=60, max_s=14 * 86400):
    now = time.time()
    if "t0" in q and "t1" in q:
        t0, t1 = float(q["t0"]), float(q["t1"])
        if t1 < t0: t0, t1 = t1, t0
        t1 = min(t1, now); t0 = max(t0, now - max_s)
        if t1 - t0 < 10: t0 = t1 - 10
        return t0, t1
    secs = min(max(float(q.get("seconds", default_s)), min_s), max_s)
    return now - secs, now

def db_rw(change=False):
    """change: for reading something and writing it back changed. Nobody else can write in between, until commit() or close()."""
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS quiet (start REAL PRIMARY KEY, end REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, text TEXT, created REAL, source TEXT)")
    if change: c.execute("BEGIN IMMEDIATE")
    return c

# ---- user event tags ("powered down the HDMI wireless adapter") shown on every chart ----
EV_COLS = ("id", "ts", "text", "created", "source")
def events_list(t0, t1):
    c = db_rw()
    try:
        rows = c.execute("SELECT id, ts, text, created, source FROM events WHERE ts BETWEEN ? AND ? ORDER BY ts", (t0, t1)).fetchall()
        recent = [r[0] for r in c.execute("SELECT text FROM events GROUP BY text ORDER BY max(created) DESC LIMIT 12")]
    finally:
        c.close()
    return dict(t0=t0, t1=t1, events=[dict(zip(EV_COLS, r)) for r in rows], recent=recent)

def _ev_text(t):
    t = " ".join(str(t or "").split())[:200]
    if not t: raise ValueError("event text is empty")
    return t

def event_save(body):
    now = time.time()
    ts = float(body.get("ts") or now)
    if not (now - 30 * 86400 <= ts <= now + 3600): raise ValueError("time out of range")
    c = db_rw()
    try:
        if body.get("id"):
            sets, vals = [], []
            if "text" in body: sets.append("text = ?"); vals.append(_ev_text(body["text"]))
            if "ts" in body: sets.append("ts = ?"); vals.append(ts)
            if not sets: raise ValueError("nothing to change")
            n = c.execute(f"UPDATE events SET {', '.join(sets)} WHERE id = ?", (*vals, int(body["id"]))).rowcount
            if not n: raise ValueError("no such event")
            eid = int(body["id"])
        else:
            eid = c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                            (ts, _ev_text(body.get("text")), now, str(body.get("source") or "web")[:20])).lastrowid
        c.commit()
        return dict(zip(EV_COLS, c.execute("SELECT id, ts, text, created, source FROM events WHERE id = ?", (eid,)).fetchone()))
    finally:
        c.close()

def event_delete(body):
    c = db_rw()
    try:
        n = c.execute("DELETE FROM events WHERE id = ?", (int(body["id"]),)).rowcount; c.commit()
    finally:
        c.close()
    return dict(ok=bool(n))

def quiet_start(minutes):
    minutes = int(minutes)
    if not 1 <= minutes <= 240:
        raise ValueError("minutes must be 1-240")
    now = time.time()
    c = db_rw()
    try:
        c.execute("INSERT OR REPLACE INTO quiet VALUES (?,?)", (now, now + minutes * 60)); c.commit()
    finally:
        c.close()
    # radio.sh schedules the turn-on timer, waits 2 s, then blocks the radios.
    subprocess.Popen(["sudo", "-n", RADIO, "off", str(minutes)], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return dict(ok=True, start=now, end=now + minutes * 60)

def pi_link(seconds):
    c = db()
    try:
        t0 = time.time() - seconds
        cols = ["ts", "state", "freq", "channel", "bssid", "ap", "signal"]
        ev = [dict(zip(cols, r)) for r in c.execute("SELECT * FROM pi_link WHERE ts >= ? ORDER BY ts", (t0,))]
        before = c.execute("SELECT * FROM pi_link WHERE ts < ? ORDER BY ts DESC LIMIT 1", (t0,)).fetchone()
        now = c.execute("SELECT value FROM meta WHERE key = 'pi_link_now'").fetchone()
    except sqlite3.OperationalError:
        return dict(now=None, before=None, events=[])
    finally:
        c.close()
    return dict(now=json.loads(now[0]) if now else None,
                before=dict(zip(cols, before)) if before else None, events=ev)

import bands as BD
import receivers
receivers.load()                                   # plugins can add bands, classifiers and decoders
VALID_BANDS = tuple(BD.BAND_ORDER) + ("focus",)

def scan_get():
    c = db_rw()
    try:
        r = c.execute("SELECT value FROM meta WHERE key = 'scan_cfg'").fetchone()
        g = c.execute("SELECT value FROM meta WHERE key = 'focus_grid'").fetchone()
    finally:
        c.close()
    cfg = json.loads(r[0]) if r else {"mode": "full"}
    if cfg.get("mode") == "focus" and g:
        cfg["grid"] = json.loads(g[0])
    return cfg

def scan_set(q):
    mode = q.get("mode", "full")
    if mode == "full":
        cfg = {"mode": "full", "set_ts": time.time()}
    elif mode == "focus":
        lo, hi = float(q["lo"]), float(q["hi"])
        if lo > hi: lo, hi = hi, lo
        m = dict(dbq("SELECT key, value FROM meta")); _load_rx(m)
        dev = BD.focus_owner(lo, hi, m)
        if not dev:
            raise ValueError("no switched-on receiver covers that range (" + "; ".join(
                f"{R['name']}: " + ", ".join(f"{a:g}–{b:g}" for a, b in R["rx"]) + " MHz" for R in BD.RECEIVERS.values()) + ")")
        if not 0.05 <= hi - lo <= 300:
            raise ValueError("range must be 0.05-300 MHz wide")
        cfg = {"mode": "focus", "lo": round(lo, 4), "hi": round(hi, 4), "device": dev, "set_ts": time.time()}
    else:
        raise ValueError("mode must be full or focus")
    c = db_rw()
    try:
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("scan_cfg", json.dumps(cfg))); c.commit()
    finally:
        c.close()
    return cfg

def classify_context(m, band):
    """What the classifiers can use beyond the sweeps: the country (from the position set for channels or satellite
    passes), the crystals of the receiver that made the sweeps and of the boards beside it, and the channels picked."""
    import classifiers
    region = None
    for k in ("chan_loc", "station"):
        try: p = json.loads(m.get(k) or "null") or {}
        except ValueError: p = {}
        region = region or classifiers.region_of(p.get("lat"), p.get("lon"))
    _load_rx(m)
    own = BD.read_assign(m).get(band); R = BD.RECEIVERS
    xt = [R[own].get("xtal")] if own in R else []
    if own in R and R[own].get("spectrum") != "onboard":            # the ESP boards' own logic handles their spurs
        xt += [x for x in dict.fromkeys(r.get("xtal") for r in R.values()) if x and x not in xt]
    else: xt = []
    try:
        c = db_rw()
        try: names = [(r["mhz"], f"{r['agency']} {r['mhz']:.4f} MHz") for r in channels.selected(c)]
        finally: c.close()
    except Exception: names = []
    try: learned = _unknown_db(unknowns.rules)
    except Exception: learned = []
    return dict(region=region, xtals=xt, names=names, learned=learned)


_CLS_CACHE = {}
def classify_band(band, seconds):
    key = (band, int(seconds))
    hit = _CLS_CACHE.get(key)
    if hit and time.time() - hit[0] < 10:
        return hit[1]
    c = db()
    try:
        m = dict(c.execute("SELECT key, value FROM meta"))
        bands = dict(json.loads(m.get("bands", "{}")), **BD.bands_meta())   # live table: includes custom ranges
        if band == "focus":
            if not m.get("focus_grid"): return dict(band=band, detections=[], sweeps=0)
            gr = json.loads(m["focus_grid"]); f_lo, step = gr["f_lo"], gr["step"]
        elif band in bands:
            f_lo, step = bands[band]["f_lo"], bands[band]["step"]
        else:
            return dict(band=band, detections=[], sweeps=0)
        t0 = time.time() - seconds
        rows = band_rows(c, band, "mean, max", t0)
    finally:
        c.close()
    if len(rows) < 3:
        res = dict(band=band, detections=[], sweeps=len(rows))
    else:
        ts = np.array([r[0] for r in rows])
        M = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in rows])
        X = np.stack([np.frombuffer(r[2], np.float16).astype(np.float32) for r in rows])
        aps = None
        if band == "wifi5":
            try: aps = ap_channels_from_survey() or None
            except Exception: aps = None
        res = clf.classify(M, X, f_lo, step, ts, band, aps=aps, **classify_context(m, band))
        res.update(band=band, t0=float(ts[0]), t1=float(ts[-1]))
        if band == "wifi":
            try: res["detections"] = cross_check(res["detections"], res["t0"], res["t1"])
            except Exception: pass
        if band == "wifi5":
            try: res["detections"] = cross_check5(res["detections"], res["t0"] - 300, res["t1"])
            except Exception: pass
        if band not in BUILTIN_BANDS and band != "focus":
            try: res["detections"] = cross_check_decoded(res["detections"], band, res["t0"], res["t1"])
            except Exception: pass
        annotate_cases(res["detections"])
        if band in ("wifi", "wifi5"):
            try: res["detections"] = cross_check_radio(res["detections"], band, res["t0"], res["t1"])
            except Exception: pass
            res["detections"].sort(key=lambda d: ({"radio": -1, "high": 0, "likely": 1, "possible": 2}.get(d["confidence"], 3), d["lo"]))
    _CLS_CACHE[key] = (time.time(), res)
    return res

# ---- listeners (rtl_433 and the like): what they decoded, and which detections that confirms ----
def decoded_devices(band, t0, t1, kind=None):
    """What decoders read in a band (decoded.py): [{kind, model, id, source, n, first, last, freq, rssi, snr, brief}], most recent first."""
    c = db()
    try: L = decoded.items(c, t0, t1, [band], kind) if band != "focus" else []
    finally: c.close()
    return [dict(kind=e["kind"], model=e["model"] or e["title"], id=e["id"] if e["model"] else "", title=e["title"], source=e["source"], n=e["n"],
                 first=e["first"], last=e["last"], freq=e["freq"], rssi=e["rssi"], snr=e["snr"], brief=e["line"] or "") for e in L]

def decoded_page(t0, t1, band=None, kind=None, trail=False):
    """/api/decoded: every item in the window, and when lightning struck. trail: where each has been, too."""
    if kind and kind not in decoded.KINDS: raise ValueError("kind: " + ", ".join(decoded.KINDS))
    c = db()
    try:
        bands = [band] if band else None
        if band in SURVEYS: bands += [k for k, _ in survey_parts(band, dict(c.execute("SELECT key, value FROM meta")))]
        L = decoded.items(c, t0, t1, bands, kind)
        for k in {e["kind"] for e in L if e["lat"] is not None} if trail else ():
            T = decoded.trails(c, k, max(t0, t1 - 1800), t1)
            for e in L:
                if e["kind"] == k: e["trail"] = T.get(e["id"], [])
        if kind in (None, "sensor") and band is None: L = [e for e in L if e["fields"].get("Type") != "TPMS"]          # they're under Cars
        if kind in (None, cars.KIND): L += cars.items(c, t0, t1, band)
        if kind in (None, nearby.KIND) and band in (None, nearby.BAND): L += nearby.items(c, t0, t1)
        strikes = decoded.times(c, "lightning", t0, t1) if kind in (None, "lightning") else []
    finally: c.close()
    n = {k: sum(e["kind"] == k for e in L) for k in decoded.KINDS}
    return dict(t0=t0, t1=t1, kinds=[dict(id=k, n=n[k], **v) for k, v in decoded.KINDS.items()], items=L, strikes=strikes)

def decoded_history(kind, ident, model, t0, t1):
    if kind not in decoded.KINDS: raise ValueError("kind: " + ", ".join(decoded.KINDS))
    c = db()
    try: return dict(rows=cars.log(c, ident) if kind == cars.KIND else decoded.history(c, kind, ident, t0, t1, model))
    finally: c.close()

def cars_page():
    """/api/cars: every car ever heard, whenever that was."""
    c = db()
    try: return dict(cars.summary(c), items=cars.items(c))
    finally: c.close()

def cars_set(body):
    c = db_rw()
    try: return cars.forget(c, body.get("id")) if body.get("forget") is True else cars.rename(c, body.get("id"), body.get("name"))
    finally: c.close()

def cross_check_decoded(dets, band, t0, t1):
    """Detections that a listener's decodes explain become "decoded ✓" with the device names; decoded devices that no
    detection covers (too brief for the sweeps to catch) are added as detections of their own."""
    name_by_data(dets, band, t0, t1)
    air = [d for d in dets if (d.get("decoded") or [{}])[0].get("kind") == "aircraft"] if band not in BUILTIN_BANDS else []
    if len(air) > 1:                                          # one entry for the channel, not one per piece
        air[0].update(lo=min(d["lo"] for d in air), hi=max(d["hi"] for d in air), center=air[0]["decoded"][0]["freq"])
        dets[:] = [d for d in dets if not any(d is x for x in air[1:])]
    devs = [e for e in decoded_devices(band, t0 - 120, t1 + 60) if e["kind"] not in OWN_NAMES]
    if not devs: return _dets_sorted(dets)
    used = set()
    for d in dets:
        if d["hi"] - d["lo"] > 1.0 or d["kind"] in ("comb", "spur", "cell") or d.get("decoded"): continue    # one meter doesn't explain a network hopping 25 MHz, or a noise comb
        hit = [e for e in devs if d["lo"] - 0.03 <= e["freq"] <= d["hi"] + 0.03]
        if not hit: continue
        used.update(id(e) for e in hit)
        models = sorted({e["model"] for e in hit})
        n = sum(e["n"] for e in hit)
        d["label"] = (models[0] + (f" #{hit[0]['id']}" if len(hit) == 1 and hit[0]["id"] else f" ({len(hit)} devices)" if len(hit) > 1 else "")
                      if len(models) == 1 else f"{len(hit)} devices: " + ", ".join(models[:3]))
        d["confidence"] = "decoded"; d["decoded"] = hit
        d["evidence"] = f"{hit[0]['source']} decoded {n} packet(s): " + "; ".join(
            f"{e['model']} #{e['id']}" + (f" ({e['brief']})" if e["brief"] else "") for e in hit[:4]) + ". " + d.get("evidence", "")
    left = [e for e in devs if id(e) not in used]; crowd = {}
    for e in left: crowd.setdefault((e["model"], e["freq"]), []).append(e)
    for (model, f), es in crowd.items():                          # many of a kind on one frequency (aircraft) are one entry, not a pile
        if len(es) < 2: continue
        left = [e for e in left if e not in es]
        dets.append(clf._det("decoded", f"{model} ({len(es)})", f - 0.02, f + 0.02, "decoded",
                             f"{es[0]['source']} decoded {len(es)} at {f:.3f} MHz: " + ", ".join(str(e["id"]) for e in es[:8]) + (" and more" if len(es) > 8 else ""), decoded=es))
    for e in left:
        dets.append(clf._det("decoded", e["model"] + (f" #{e['id']}" if e["id"] else ""), e["freq"] - 0.02, e["freq"] + 0.02, "decoded",
                             f"{e['source']} decoded {e['n']} packet(s) at {e['freq']:.3f} MHz" + (f": {e['brief']}" if e["brief"] else "") +
                             (f", RSSI {e['rssi']:.1f} dB" if e.get("rssi") is not None else "") + "; too brief to show in the sweeps", decoded=[e]))
    return _dets_sorted(dets)

OWN_NAMES = ("station", "aircraft", "flight weather", "lightning")          # kinds that don't name a signal the way a sensor does

def on_aircraft_channel(d, f):
    """A detection that aircraft can be the source of: their pulses are 1-2 MHz wide and often found in pieces."""
    return d["lo"] <= f + 0.7 and d["hi"] >= f - 0.7 and d["hi"] - d["lo"] <= 3

def name_by_data(dets, band, t0, t1):
    """Signals that say who they are carry that name: a station its call sign; the aircraft channel, how many are on it."""
    at = lambda d, f: d["lo"] - 0.03 <= f <= d["hi"] + 0.03 and d["hi"] - d["lo"] <= 1.5 and d["kind"] not in ("comb", "spur", "cell")
    names = decoded_devices(band, t0 - decoded.STATION_LOOKBACK_S, t1 + 60, "station")
    for d in dets:
        e = min((e for e in names if at(d, e["freq"])), key=lambda e: abs(e["freq"] - (d["lo"] + d["hi"]) / 2), default=None)
        if e: d.update(label=e["title"], confidence="decoded", decoded=[e], evidence=f"Named by its own data ({e['source']}). " + d.get("evidence", ""))
    air = decoded_devices(band, t0, t1 + 5, "aircraft")
    if air:
        f = air[0]["freq"]; txt = f"{len(air)} aircraft"
        ev = f"{sum(e['n'] for e in air)} reports decoded: " + ", ".join(e["title"] for e in air[:8]) + ("…" if len(air) > 8 else "") + ". "
        hit = [d for d in dets if on_aircraft_channel(d, f)]
        for d in hit: d.update(label=txt, confidence="decoded", decoded=air[:20], evidence=ev + d.get("evidence", ""))
        if not hit: dets.append(clf._det("decoded", txt, f - 0.5, f + 0.5, "decoded", ev, decoded=air[:20]))
    return dets

def name_boxes(boxes, band, t0, t1):
    """The same for the timeline, where a sensor also names the signal it was read from."""
    air = decoded_devices(band, t0, t1, "aircraft")
    if air and not any(on_aircraft_channel(b, air[0]["freq"]) for b in boxes):
        boxes.append(dict(clf._det("decoded", "", air[0]["freq"] - 0.5, air[0]["freq"] + 0.5, "decoded", ""), t0=min(e["first"] for e in air),
                          t1=max(e["last"] for e in air) + 1, chunks=1, wide=False))
    name_by_data(boxes, band, t0, t1)
    air = [b for b in boxes if b.get("decoded") and b["decoded"][0]["kind"] == "aircraft"]
    if len(air) > 1:                                          # pulses found in pieces, chunk by chunk: one box for the channel
        air[0].update(lo=min(b["lo"] for b in air), hi=max(b["hi"] for b in air), center=air[0]["decoded"][0]["freq"], t0=min(b["t0"] for b in air), t1=max(b["t1"] for b in air))
        boxes[:] = [b for b in boxes if not any(b is x for x in air[1:])]
    for e in decoded_devices(band, t0, t1):
        if e["kind"] in OWN_NAMES: continue
        for b in boxes:
            if b.get("decoded") or b["hi"] - b["lo"] > 1.0 or b["kind"] in ("comb", "spur", "cell"): continue
            if b["lo"] - 0.03 <= e["freq"] <= b["hi"] + 0.03 and b["t0"] - 60 <= e["last"] and e["first"] <= b["t1"] + 60:
                b.update(label=e["title"], confidence="decoded", decoded=[e], evidence=f"{e['source']} decoded {e['n']} message(s)" +
                         (f": {e['brief']}" if e["brief"] else "") + ". " + b.get("evidence", ""))
    return boxes

def _dets_sorted(dets):
    order = {"decoded": -1, "radio": -1, "high": 0, "likely": 1, "possible": 2}
    dets.sort(key=lambda d: (order.get(d["confidence"], 3), d["lo"]))
    return dets

def iq_selection(q):
    """Query string -> iqdemod.pick() keywords: a burst by analysis group/example, or by capture segment/start/n,
    and optionally the centre and bandwidth to tune to."""
    out = {}
    for k in ("group", "example", "cap", "start", "n"):
        if q.get(k) not in (None, ""): out[k] = int(q[k])
    for k in ("center_mhz", "bw_khz"):
        if q.get(k) not in (None, ""): out[k] = float(q[k])
    if q.get("burst_only") == "1": out["burst_only"] = True
    return out


# ---- custom ranges and the band catalogue (the band dialog, MCP) ----
_CUST = {"t": 0.0}


def sync_custom(force=False):
    """Pick up custom ranges added or deleted by another process (or request). Cheap: one meta row, every 2 s at most."""
    if not force and time.time() - _CUST["t"] < 2: return
    _CUST["t"] = time.time()
    try:
        r = (dbq("SELECT value FROM meta WHERE key = 'custom_bands'") or [None])[0]
        BD.load_custom({"custom_bands": r[0] if r else "[]"})
    except Exception:
        pass


def _custom_rows(c):
    r = c.execute("SELECT value FROM meta WHERE key = 'custom_bands'").fetchone()
    try: return json.loads(r[0]) if r else []
    except ValueError: return []


def _custom_last(m, rows):
    """The highest range number ever used: a deleted range's number isn't given out again, its old sweeps are still stored."""
    return max([int(r.get("id", 0)) for r in rows] + [int(m.get("custom_last") or 0)])


def custom_add(body):
    """Define a custom scan range {label, lo, hi, step?, receiver?} and optionally give it to a receiver."""
    try: lo, hi = float(body.get("lo")), float(body.get("hi"))
    except (TypeError, ValueError): raise ValueError("lo and hi must be frequencies in MHz")
    if not (np.isfinite(lo) and np.isfinite(hi)) or hi <= lo: raise ValueError("the range needs lo < hi")
    if hi - lo < 0.02: raise ValueError("make the range at least 20 kHz wide")
    if hi - lo > 3000: raise ValueError("ranges up to 3000 MHz wide")
    label = " ".join(str(body.get("label") or "").split())[:40] or f"{lo:g}–{hi:g} MHz"
    c = db_rw(change=True)
    try:
        m = dict(c.execute("SELECT key, value FROM meta")); _load_rx(m)
        can = [d for d in BD.RECEIVERS if any(min(b, hi) > max(a, lo) for a, b in BD.RECEIVERS[d].get("rx", []))]
        if not can: raise ValueError(f"no receiver here tunes {lo:g}–{hi:g} MHz")
        try: step = float(body["step"]) if body.get("step") not in (None, "") else BD.custom_step(lo, hi)
        except (TypeError, ValueError): raise ValueError("step must be a number in MHz")
        if not 0.0005 <= step <= 2 or (hi - lo) / step > 20000: raise ValueError("step: 0.0005–2 MHz, and at most 20000 bins")
        rows = _custom_rows(c)
        nid = _custom_last(m, rows) + 1
        row = dict(id=nid, key=f"u{nid}", label=label, short=label[:14], lo=round(lo, 6), hi=round(hi, 6), step=step, created=time.time())
        rows.append(row)
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("custom_bands", json.dumps(rows)))
        c.execute("INSERT OR REPLACE INTO meta VALUES ('custom_last', ?)", (str(nid),))
        c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                  (time.time(), f"Custom range added: {label} ({lo:g}–{hi:g} MHz)", time.time(), "system"))
        c.commit()
    finally:
        c.close()
    sync_custom(force=True)
    out = dict(ok=True, band=row, note="")
    rx = body.get("receiver")
    if rx:
        r = set_band(rx, row["key"], True); out["note"] = r.get("note", "")
    return out


def custom_delete(body):
    key = str(body.get("key") or body.get("band") or "")
    c = db_rw(change=True)
    try:
        rows = _custom_rows(c)
        row = next((r for r in rows if r.get("key") == key), None)
        if not row: raise ValueError("no such custom range")
        rows = [r for r in rows if r.get("key") != key]
        m = dict(c.execute("SELECT key, value FROM meta"))
        a = BD.read_assign(m); a.pop(key, None)
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("band_assign", json.dumps(a)))
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("custom_bands", json.dumps(rows)))
        c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                  (time.time(), f"Custom range removed: {row.get('label')}", time.time(), "system"))
        c.commit()
    finally:
        c.close()
    sync_custom(force=True); _HW["t"] = 0
    return dict(ok=True)


def _rx_cfg(m, dev):
    try: return json.loads(m.get(BD.RECEIVERS[dev].get("cfg") or f"rx_cfg:{dev}") or "{}")
    except (ValueError, KeyError): return {}


def antenna_of(m, dev):
    """The antenna profile set for a receiver (default by driver: ESP boards have their Wi-Fi antennas)."""
    try: v = json.loads(m.get(BD.meta_keys(dev)[1]) or "{}").get("antenna")
    except (ValueError, KeyError): v = None
    return v or antennas.DEFAULT_BY_DRIVER.get((BD.RECEIVERS.get(dev) or {}).get("driver"), "unknown")


def antenna_cm(m, dev):
    """The length (cm) a receiver's telescopic antenna is set to, when the user has said so."""
    try: return float(json.loads(m.get(BD.meta_keys(dev)[1]) or "{}").get("antenna_cm") or 0) or None
    except (ValueError, KeyError, TypeError): return None


def sweep_cost(m, dev, band, measured=None):
    """Seconds one sweep of `band` takes on `dev`: measured when the scanner has timed it, else estimated."""
    if measured and measured.get("rx") == dev: return dict(s=measured["s"], measured=True)
    try: n = len(BD.plan(dev, band)["los"])
    except Exception: return None
    R = BD.RECEIVERS.get(dev, {}); B = BD.BANDS[band]
    if R.get("spectrum") == "host":
        dwell = B.get("dwell_ms") or _rx_cfg(m, dev).get("dwell_ms") or 120
        s_ = n * (dwell + 50) / 1000
    else:
        s_ = n * 0.06                                       # firmware sweeps: a burst and a reply per tuning
    return dict(s=round(s_, 1), measured=False, tunings=n)


def bands_catalogue():
    """Everything the band dialog needs: every band with its group, range, which receivers can hear it, who sweeps
    it, what it costs per sweep on each receiver, and when it was last swept; plus the receivers and their cycles."""
    sync_custom()
    c = db()
    try:
        m = dict(c.execute("SELECT key, value FROM meta"))
        last = dict(c.execute("SELECT band, MAX(ts) FROM band_sweeps GROUP BY band").fetchall())
        try: last["wifi"] = c.execute("SELECT MAX(ts) FROM sweeps").fetchone()[0]
        except Exception: pass
    finally:
        c.close()
    _load_rx(m)
    a = BD.read_assign(m)
    try: bt = json.loads(m.get("band_times") or "{}")
    except ValueError: bt = {}
    rxs = list(BD.RECEIVERS)
    bands = []
    for k in BD.BAND_ORDER:
        B = BD.BANDS[k]
        sup = {d: BD.support(d, k) for d in rxs}
        if not any(v != "no" for v in sup.values()) and not a.get(k): continue
        cost = {d: sweep_cost(m, d, k, bt.get(k)) for d, v in sup.items() if v != "no"}
        bands.append(dict(id=k, label=B["label"], short=B["short"], group=B.get("group") or "Other", region=B.get("region"),
                          lo=B["f_lo"], hi=B["f_hi"], step=B["step"], about=B.get("about", ""), color=B.get("color"),
                          auto=B.get("auto", True), custom=k in BD.CUSTOM, every_s=B.get("every_s"), assigned=a.get(k),
                          support=sup, notes={d: BD.support_note(d, k) for d, v in sup.items() if v == "partial"},
                          antenna={d: antennas.fit(antenna_of(m, d), B["f_lo"], B["f_hi"], antenna_cm(m, d)) for d, v in sup.items() if v != "no"},
                          cost=cost, last_sweep=last.get(k)))
    receivers = []
    for d in rxs:
        R = BD.RECEIVERS[d]; st = rx_status(m, d)
        mine = [b for b in bands if b["assigned"] == d]
        est = sum((b["cost"].get(d) or {}).get("s", 0) for b in mine if not b["every_s"])
        receivers.append(dict(id=d, name=R.get("name", d), ranges=[list(r) for r in R.get("rx", [])], state=st.get("state"),
                              antenna=antenna_of(m, d), antenna_cm=antenna_cm(m, d), antenna_label=antennas.PRESETS.get(antenna_of(m, d), ("?",))[0],
                              plays=audio_ranges(R), gapfree="gapfree" in (R.get("features") or []), gapfree4="gapfree4" in (R.get("features") or []),
                              bands=[b["id"] for b in mine], cycle_est_s=round(est, 1),
                              cycle_s=((bt.get("_cycle") or {}).get(d) or {}).get("s")))
    return dict(bands=bands, receivers=receivers, groups=BD.GROUP_ORDER, now=time.time(), antenna_options=antennas.options(),
                antennas=antennas.profiles())


def _time_names(m):
    """The receivers with something to do."""
    _load_rx(m); a = set(BD.read_assign(m).values())
    return {d: R.get("name", d) for d, R in BD.RECEIVERS.items() if d in a}


def scan_time():
    """How each receiver divides its time: its jobs, their shares, and what they really got (timeshare.py)."""
    c = db()
    try: m = dict(c.execute("SELECT key, value FROM meta")); return timeshare.summary(c, m, _time_names(m))
    finally: c.close()


def scan_time_set(body):
    m = dict(dbq("SELECT key, value FROM meta")); rx = body.get("rx"); names = _time_names(m)
    if rx not in names: raise ValueError("rx: one of " + ", ".join(names))
    c = db_rw()
    try: timeshare.save(c, body, json.loads(m.get(timeshare.jobs_key(rx)) or "null"))
    finally: c.close()
    return scan_time()


_OV = {}


def band_overview(seconds=900):
    """One summary per band being swept or with recent data: receiver, timing, floor and peak, a small average
    spectrum, the classifier's findings and decodes. Cached 20 s; for the band dialog and MCP."""
    seconds = min(max(float(seconds), 60), 86400)
    hit = _OV.get(int(seconds))
    if hit and time.time() - hit[0] < 20: return hit[1]
    cat = bands_catalogue(); now = time.time(); t0 = now - seconds
    c = db()
    try:
        out = []
        for b in cat["bands"]:
            k = b["id"]
            ts_all = [r[0] for r in band_rows(c, k, "1", t0)]          # timestamps only (index); blobs just for the newest 120
            rows = list(reversed(band_rows(c, k, "mean, max", t0, limit=120))) if ts_all else []
            if not rows and not b["assigned"]: continue
            card = dict(id=k, label=b["label"], short=b["short"], group=b["group"], color=b["color"], lo=b["lo"], hi=b["hi"],
                        custom=b["custom"], receiver=b["assigned"],
                        receiver_name=(BD.RECEIVERS.get(b["assigned"]) or {}).get("name") if b["assigned"] else None,
                        sweeps=len(ts_all), last_sweep=b["last_sweep"], every_s=b["every_s"],
                        sweep_s=(b["cost"].get(b["assigned"]) or {}).get("s") if b["assigned"] else None,
                        sweep_measured=(b["cost"].get(b["assigned"]) or {}).get("measured") if b["assigned"] else None,
                        antenna=(b.get("antenna") or {}).get(b["assigned"]) if b["assigned"] else None)
            if rows:
                ts = np.array(ts_all)
                if len(ts) > 2: card["interval_s"] = round(float(np.median(np.diff(ts))), 1)
                M = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in rows])
                X = np.stack([np.frombuffer(r[2], np.float16).astype(np.float32) for r in rows])
                avg = np.median(M, 0); pk = np.percentile(X, 90, 0)
                floor = float(np.percentile(avg, 20))
                card.update(floor=round(floor, 1), peak_over_floor=round(float(pk.max() - floor), 1),
                            busy_pct=round(float(np.mean(pk - np.percentile(pk, 20) >= 8) * 100), 1))
                n = len(avg); idx = np.linspace(0, n, min(96, n) + 1).astype(int)
                card["spark"] = [round(float(pk[a:max(b_, a + 1)].max() - floor), 1) for a, b_ in zip(idx[:-1], idx[1:])]
                try:
                    cl = classify_band(k, min(seconds, 1800))
                    dets = cl.get("detections") or []
                    conf = {}
                    for d in dets: conf[d.get("confidence")] = conf.get(d.get("confidence"), 0) + 1
                    rank = {"decoded": 0, "radio": 1, "high": 2, "likely": 3, "possible": 4}
                    top = sorted(dets, key=lambda d: (rank.get(d.get("confidence"), 5), -(d.get("hi", 0) - d.get("lo", 0))))[:4]
                    card.update(detections=len(dets), by_confidence=conf,
                                top=[dict(label=d.get("label"), confidence=d.get("confidence"), lo=d.get("lo"), hi=d.get("hi"), media=d.get("media")) for d in top])
                except Exception as e:
                    card["classify_error"] = str(e)
            try:
                card["decoded"] = c.execute("SELECT COUNT(DISTINCT model || '#' || COALESCE(dev_id, '')) FROM decodes WHERE band = ? AND ts >= ?",
                                            (k, t0)).fetchone()[0]
            except Exception:
                pass
            out.append(card)
    finally:
        c.close()
    res = dict(seconds=seconds, now=now, cards=out, receivers=cat["receivers"])
    _OV[int(seconds)] = (time.time(), res)
    return res


# ---- audio: listen to a station in the browser or on the Pi's speaker (audio.py demodulates in the receiver's worker) ----
import queue as _queue
AUDIO_PORT = int(os.environ.get("AIRSCAN_AUDIO_PORT", "8091"))
_LISTENERS = {}                        # session id -> set of queues, one per browser stream
_LIS_LOCK = threading.Lock()


def _audio_rx_loop():
    """Workers send PCM as UDP packets: b"ASA1" + 16-byte session id + int16 samples. Fan them out to the browsers."""
    import socket
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: sk.bind(("127.0.0.1", AUDIO_PORT))
    except OSError as e:
        print(f"web: audio port {AUDIO_PORT} unavailable: {e}", flush=True); return
    while True:
        pkt = sk.recv(65536)
        if pkt[:4] != b"ASA1": continue
        sid = pkt[4:20].rstrip().decode(errors="replace")
        with _LIS_LOCK: qs = list(_LISTENERS.get(sid, ()))
        for q_ in qs:
            if q_.full():
                try: q_.get_nowait()                    # a slow browser drops the oldest audio, not the newest
                except _queue.Empty: pass
            q_.put_nowait(pkt[20:])


def _audio_meta(c=None):
    own = c is None; c = c or db()
    try:
        m = dict(c.execute("SELECT key, value FROM meta WHERE key IN ('audio', 'audio_state')"))
    finally:
        if own: c.close()
    try: req = json.loads(m.get("audio") or "null")
    except ValueError: req = None
    try: st = json.loads(m.get("audio_state") or "null")
    except ValueError: st = None
    return req, st


def audio_ranges(R, link=False):
    """Where a receiver can play sound: [[lo, hi]...]. All it tunes if it streams continuous I/Q (host-spectrum receivers: RTL-SDR...);
    only a soundbar's wireless link if it records without gaps (an ESP32-C5). link: where it can play such a link that was recognised."""
    import soundlink
    if link: return [[max(a, soundlink.BAND[0]), min(b, soundlink.BAND[1])] for a, b in R.get("rx", []) if a < soundlink.BAND[1] and b > soundlink.BAND[0]] if "gapfree4" in (R.get("features") or []) else []
    if R.get("spectrum") == "host": return [list(r) for r in R.get("rx", [])]
    lo, hi = soundlink.LO, soundlink.HI
    return [[lo, hi]] if "gapfree4" in (R.get("features") or []) and any(a <= lo and hi <= b for a, b in R.get("rx", [])) else []


def audio_receivers(mhz, link=None):
    """Receivers that can play `mhz`: they tune it and stream continuous I/Q (host-spectrum receivers: RTL-SDR...), or, for a
    soundbar's wireless link, record it without gaps (an ESP32-C5)."""
    import soundlink
    if link is None: link = soundlink.LO <= mhz <= soundlink.HI
    c = db()
    try: m = dict(c.execute("SELECT key, value FROM meta"))
    finally: c.close()
    _load_rx(m)
    out = []
    for d, R in BD.RECEIVERS.items():
        if not ("gapfree4" in (R.get("features") or []) if link else R.get("spectrum") == "host") or not any(a <= mhz <= b for a, b in R.get("rx", [])): continue
        st = rx_status(m, d).get("state")
        if st in ("disabled", "absent", "gone"): continue
        out.append((0 if st == "ok" else 1, d))
    return [d for _, d in sorted(out)]


def follow_start(body):
    """Follow the picked police/fire/EMS channels, or with what=walkies the walkie-talkie channels: sound in this browser, on the
    Pi (pi) or nowhere (quiet: only the call log, and the recordings of walkie-talkies)."""
    what = body.get("what") or None
    if what not in (None, "walkies"): raise ValueError("what: walkies, or leave it out for police and fire")
    c = db_rw()
    try:
        src = walkies.Source(CALL_DIR, only=walkies.only(body)) if what else channels.Source(); src.load(c); c.commit()
        ws = walkies.settings(_meta_json(c, "walkies")) if what else {}
    finally: c.close()
    fs = [r["mhz"] for r in src.chans(lambda f: True)]
    if not fs: raise ValueError("switch on some channels first" if what else "pick some analog, P25 or DMR channels first")
    can = {}
    for f in set(fs):
        for d in audio_receivers(f): can[d] = can.get(d, 0) + 1
    if not can: raise ValueError("no receiver here can play these channels")
    rx = max(can, key=can.get); pi, quiet = bool(body.get("pi")), bool(body.get("quiet"))
    minutes = min(max(float(body.get("minutes") or 60), 1), 1440)
    req = dict(id=f"{int(time.time() * 1000) % 10**10:x}", rx=rx, mode="follow", pi=pi and not quiet, quiet=quiet, label="Walkie-talkies" if what else "Police & fire",
               until=time.time() + (minutes * 60 if pi or quiet else 45), started=time.time())
    if what:
        req.update(what=what, only=src.only, record=ws["record"] if body.get("record") is None else bool(body["record"]))
        cur, _ = _audio_meta()
        if quiet and cur and cur.get("until", 0) > time.time() and cur.get("what") != what and not body.get("force"):
            raise ValueError("the receiver is in use (listening, following or recording); stop that first")
    _audio_request(req, body.get("force"))
    return dict(req, fs=31250, rx_name=(BD.RECEIVERS.get(rx) or {}).get("name", rx), channels=can[rx],
                note="this receiver does nothing else while it follows")


CALL_DIR = os.path.join(os.path.dirname(DB_PATH), "calls")


def _meta_json(c, k):
    try: return json.loads((c.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone() or ["null"])[0])
    except ValueError: return None


def _following(what=None):
    """The running follow session of police and fire (None) or of walkie-talkies, for its page."""
    au = audio_status(); r = au["request"] if au["active"] else None
    return dict(request=r, state=au["state"]) if r and r.get("mode") == "follow" and r.get("what") == what else None


def walkies_page(limit=100, mhz=None):
    c = db_rw()
    try: out = walkies.page(c, _meta_json(c, "walkies"), CALL_DIR, min(max(int(limit), 1), 500), mhz); m = dict(c.execute("SELECT key, value FROM meta")); c.commit()
    finally: c.close()
    _load_rx(m)
    for x in out["channels"]: x["receiver"] = _chan_can(m, x["mhz"])
    return dict(out, following=_following("walkies"), ts=time.time())


def walkies_expire():
    c = db_rw()
    try: walkies.table(c); walkies.prune(c, CALL_DIR); c.commit()
    finally: c.close()


def walkies_post(what, body):
    """set {group, on} · {mhz, mute} · {mhz, code, on} · {add, name} · {remove} · {record}; delete {ids | all}"""
    if what == "set": return dict(ok=True, settings=walkies.settings(_meta_rw("walkies", lambda s: walkies.change(s, body))))
    if not body.get("all") and not isinstance(body.get("ids"), list): raise ValueError("ids: which conversations to delete, or all")
    c = db_rw()
    try: n = walkies.delete(c, CALL_DIR, None if body.get("all") else body["ids"]); c.commit()
    finally: c.close()
    return dict(ok=True, deleted=n)


def aircraft_start(body):
    """Stay on 1090 MHz while someone watches. The page keeps it going with /api/audio/keep; `minutes` runs without one."""
    can = audio_receivers(1090.0)
    if not can: raise ValueError("no receiver here can stream 1090 MHz")
    mins = body.get("minutes"); mins = min(max(float(mins), 1), 240) if mins else None
    req = dict(id=f"{int(time.time() * 1000) % 10**10:x}", rx=can[0], mhz=1090.0, mode="aircraft", label="Aircraft", quiet=bool(mins),
               until=time.time() + (mins * 60 if mins else 45), started=time.time())
    cur, _ = _audio_meta()
    if cur and cur.get("until", 0) > time.time() and cur.get("mode") != "aircraft" and not body.get("force"):
        raise ValueError("the receiver is in use (listening, following or recording); stop that first")
    _audio_request(req, body.get("force"))
    return dict(req, rx_name=(BD.RECEIVERS.get(can[0]) or {}).get("name", can[0]), note="sweeps on this receiver pause meanwhile")


def sensors_start(body):
    """Stay on one sensor band while someone waits for a remote or sensor, instead of a few seconds a minute shared between bands."""
    from receivers import rtl433
    band = body.get("band") or "ism433"
    if band not in rtl433.LIVE: raise ValueError("band: " + ", ".join(rtl433.LIVE))
    fc = rtl433.LISTEN[band][0][0]; can = audio_receivers(fc)
    if not rtl433.available(): raise ValueError("rtl_433 isn't installed on the scanner")
    if not can: raise ValueError(f"no receiver here can stream {fc:g} MHz")
    c = db()
    try: rx = BD.read_assign(dict(c.execute("SELECT key, value FROM meta"))).get(band)
    finally: c.close()
    rx = rx if rx in can else can[0]
    mins = body.get("minutes"); mins = min(max(float(mins), 1), 240) if mins else None
    req = dict(id=f"{int(time.time() * 1000) % 10**10:x}", rx=rx, mhz=fc, mode="sensors", band=band, label=f"{BD.BANDS[band]['short']} MHz sensors", quiet=bool(mins),
               until=time.time() + (mins * 60 if mins else 45), started=time.time())
    cur, _ = _audio_meta()
    if cur and cur.get("until", 0) > time.time() and cur.get("mode") != "sensors" and not body.get("force"):
        raise ValueError("the receiver is in use (listening, following or recording); stop that first")
    _audio_request(req, body.get("force"))
    return dict(req, rx_name=(BD.RECEIVERS.get(rx) or {}).get("name", rx), note="sweeps on this receiver pause meanwhile")


def aircraft_status():
    """For the aircraft map: where this scanner is (if it was told), who can receive 1090 MHz, and whether someone is watching live."""
    c = db()
    try: m = dict(c.execute("SELECT key, value FROM meta"))
    finally: c.close()
    _load_rx(m); au = audio_status(); rq = au["request"] or {}; rx = BD.read_assign(m).get("adsb"); cfg = _rx_cfg(m, rx) if rx else {}
    return dict(home=aircraft.home(m), receivers=audio_receivers(1090.0), band_rx=rx, listen_s=cfg.get("air_s", 4), every_s=cfg.get("air_every_s", 30),
                live=dict(id=rq["id"], until=rq["until"], state=au["state"]) if rq.get("mode") == "aircraft" else None, busy=bool(rq) and rq.get("mode") != "aircraft")


def audio_skip():
    """Leave the channel being played and don't come back to it for a minute."""
    c = db_rw(change=True)
    try:
        req, _ = _audio_meta(c)
        if not req or req.get("mode") != "follow": raise ValueError("nothing is being followed")
        req["skip"] = time.time()
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("audio", json.dumps(req))); c.commit()
    finally:
        c.close()
    return dict(ok=True)


def _audio_request(req, force=False):
    c = db_rw(change=True)
    try:
        cur, _ = _audio_meta(c)
        if cur and cur.get("kind") == "rec" and cur.get("until", 0) > time.time() and not force:
            raise ValueError(f"a scheduled recording is running ({cur.get('label') or cur.get('mhz')}) until "
                             f"{time.strftime('%H:%M', time.localtime(cur['until']))}; stop it first")
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("audio", json.dumps(req))); c.commit()
    finally:
        c.close()


def audio_start(body):
    import audio, soundlink
    if body.get("mode") == "follow": return follow_start(body)
    if body.get("mode") == "aircraft": return aircraft_start(body)
    if body.get("mode") == "sensors": return sensors_start(body)
    try: mhz = float(body.get("mhz"))
    except (TypeError, ValueError): raise ValueError("mhz: the station's frequency in MHz")
    mode = (body.get("mode") or "auto").lower()
    if mode == "soundlink" or soundlink.LO <= mhz <= soundlink.HI:
        mode, mhz = "soundlink", soundlink.place(mhz)
        if mhz is None: raise ValueError(f"a soundbar's link can be at {soundlink.BAND[0]}-{soundlink.BAND[1]} MHz")
    channel = _channel(body.get("channel"))
    if mode == "auto": mode = audio.auto_mode(mhz)
    if mode not in audio.MODES and mode != "soundlink": raise ValueError(f"mode: auto, {', '.join(audio.MODES)}")
    can = audio_receivers(mhz, link=mode == "soundlink")
    rx = body.get("rx") or (can[0] if can else None)
    if not rx or rx not in can:
        raise ValueError("no receiver here can play this link (it needs an ESP32-C5 with the current firmware)" if mode == "soundlink" else f"no receiver here can play {mhz:g} MHz (it needs a streaming receiver such as an RTL-SDR that tunes it)")
    pi = bool(body.get("pi"))
    dec = body.get("decoder") or None
    if dec not in (None, "wefax", "sstv", "auto"): raise ValueError("decoder: wefax, sstv or auto (pictures from the audio)")
    minutes = min(max(float(body.get("minutes") or 30), 1), 240)
    sid = f"{int(time.time() * 1000) % 10**10:x}"
    req = dict(id=sid, rx=rx, mhz=round(mhz, 6), mode=mode, pi=pi, squelch=body.get("squelch"), decoder=dec if mode != "soundlink" else None,
               until=time.time() + (minutes * 60 if pi else 45), started=time.time())
    if mode == "soundlink": req["channel"] = channel
    _audio_request(req, body.get("force"))
    return dict(req, fs=audio.FS_AUDIO, label="Soundbar link" if mode == "soundlink" else audio.MODES[mode]["label"], rx_name=(BD.RECEIVERS.get(rx) or {}).get("name", rx),
                note="sweeps on this receiver pause while it plays")


def _channel(v):
    try: n = int(v or 0)
    except (TypeError, ValueError): n = -1
    if not 0 <= n <= 8: raise ValueError("channel: 0 for all together, or a channel's number from the state's channels")
    return n


def audio_channel(body):
    """Play another channel of the soundbar's link that is on now, without a break."""
    n = _channel(body.get("channel")); c = db_rw(change=True)
    try:
        req, _ = _audio_meta(c)
        if not req or req.get("mode") != "soundlink" or body.get("id") not in (None, req.get("id")): raise ValueError("no soundbar link is playing")
        req["channel"] = n; c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("audio", json.dumps(req))); c.commit()
    finally: c.close()
    return dict(ok=True, id=req["id"], channel=n)


def audio_stop(body=None):
    c = db_rw(change=True)
    try:
        req, _ = _audio_meta(c)
        if req and (not body or not body.get("id") or body.get("id") == req.get("id")):
            c.execute("DELETE FROM meta WHERE key = 'audio'"); c.commit()
    finally:
        c.close()
    return dict(ok=True)


def listen_now(body):
    """Read every radio station now (or whatever a band's scheduled listeners decode), instead of waiting for their turns."""
    import receivers
    band = body.get("band") or "fm"; receivers.load(); c = db_rw()
    try:
        m = dict(c.execute("SELECT key, value FROM meta")); _load_rx(m); rx = BD.read_assign(m).get(band)
        if not any(getattr(f, "schedule", None) for _n, f in receivers.LISTENERS.get(band, [])): raise ValueError(f"nothing to read on band {band}")
        if not rx: raise ValueError(f"no receiver scans the {BD.BANDS[band]['label']} band; assign it to one first")
        turns = min(max(int(body.get("turns") or 10), 1), 20)
        c.execute("INSERT OR REPLACE INTO meta VALUES ('listen_now', ?)", (json.dumps(dict(band=band, turns=turns, ts=time.time())),)); c.commit()
    finally: c.close()
    return dict(ok=True, band=band, receiver=rx, seconds=turns * 14, note="results come in part by part; listening or recording stops it")


def audio_extend(sid, seconds=45):
    """A browser is still listening: keep the session alive (Pi-speaker sessions keep their own end time)."""
    c = db_rw(change=True)
    try:
        req, _ = _audio_meta(c)
        if req and req.get("id") == sid and not req.get("pi") and not req.get("quiet") and not req.get("kind") and req["until"] < time.time() + seconds:
            req["until"] = time.time() + seconds
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("audio", json.dumps(req))); c.commit()
    finally:
        c.close()


def audio_status():
    import audio
    req, st = _audio_meta()
    live = req and req.get("until", 0) > time.time()
    with _LIS_LOCK: n = len(_LISTENERS.get((req or {}).get("id"), ()))
    return dict(active=bool(live), request=req if live else None, state=st if st and live and st.get("id") == req.get("id") else None,
                browsers=n, fs=audio.FS_AUDIO, modes={k: v["label"] for k, v in audio.MODES.items()})




# ---- sound, pictures and video: where they are and where they've been heard (see media.py) ----
def _media_table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS media_seen (key TEXT PRIMARY KEY, type TEXT, mode TEXT, decoder TEXT, mhz REAL, band TEXT,
                 label TEXT, first REAL, last REAL, n INTEGER, peak REAL)""")


def media_record(band, boxes, now=None):
    """Detections in the last few minutes that sit where audio/pictures/video are carried."""
    now = now or time.time()
    hits = [b for b in boxes if b.get("media") and b["t1"] >= now - 400]
    if not hits: return 0
    c = db_rw()
    try:
        _media_table(c)
        for b in hits:
            md = b["media"]; key = f"{md['type']}:{md.get('mode')}:{md['mhz']:.5f}"
            row = c.execute("SELECT n, peak FROM media_seen WHERE key = ?", (key,)).fetchone()
            pk = float(b.get("peak_db") or 0)
            if row:
                c.execute("UPDATE media_seen SET last = ?, n = n + 1, peak = MAX(peak, ?), label = ?, band = ? WHERE key = ?",
                          (now, pk, md["label"], band, key))
            else:
                c.execute("INSERT INTO media_seen VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (key, md["type"], md.get("mode"), md.get("decoder"), md["mhz"], band, md["label"], now, now, 1, pk))
        c.commit()
    finally:
        c.close()
    return len(hits)


def media_page():
    """The Media page: everything heard, and every band and channel where sound, pictures or video may be."""
    import media
    c = db_rw()
    try:
        _media_table(c); c.commit()
        m = dict(c.execute("SELECT key, value FROM meta"))
        seen = c.execute("SELECT type, mode, decoder, mhz, band, label, first, last, n, peak FROM media_seen ORDER BY last DESC LIMIT 400").fetchall()
    finally:
        c.close()
    _load_rx(m)
    assign = BD.read_assign(m); now = time.time()
    plays = {d: r for d, R in BD.RECEIVERS.items() if (r := audio_ranges(R))}
    links = {d: r for d, R in BD.RECEIVERS.items() if (r := audio_ranges(R, link=True))}
    def tuners(lo, hi, mode=None):
        return [d for d, r in (links if mode == "soundlink" else plays).items() if any(a <= lo and hi <= b for a, b in r)]
    def bands_over(lo, hi):
        return [k for k, B in BD.BANDS.items() if B["f_lo"] <= lo and hi <= B["f_hi"] and k not in ("survey", "hfsurvey")]
    c = db()
    try: names = decoded.items(c, now - 7 * 86400, now, kind="station")
    finally: c.close()
    def near(f):
        e = min((e for e in names if abs(e["freq"] - f) < 0.03), key=lambda e: abs(e["freq"] - f), default=None)
        return e and dict(title=e["title"], line=e["line"], line_ts=e["line_ts"])
    heard = [dict(type=t, mode=mo, decoder=de, mhz=f, band=b, label=l, first=a, last=z, times=n, peak_db=p,
                  live=z > now - 400, receivers=tuners(f, f, mo), station=near(f)) for t, mo, de, f, b, l, a, z, n, p in seen]
    keep = []                                                 # one FM station, however its centre was measured: the frequency it was seen on most
    for h in sorted(heard, key=lambda h: -h["times"]):
        k = next((k for k in keep if h["mode"] == "wfm" and k["mode"] == "wfm" and abs(k["mhz"] - h["mhz"]) < 0.15
                  and (not (h["station"] and k["station"]) or h["station"]["title"] == k["station"]["title"])), None)       # two names are two stations
        if not k: keep.append(h); continue
        k.update(times=k["times"] + h["times"], first=min(k["first"], h["first"]), last=max(k["last"], h["last"]), live=k["live"] or h["live"],
                 peak_db=max(k["peak_db"] or 0, h["peak_db"] or 0), station=k["station"] or h["station"])
    heard = sorted(keep, key=lambda h: -h["last"])
    places = []
    for e in media.catalogue():
        bs = bands_over(e["lo"], e["hi"])
        scanned = [dict(band=k, rx=assign.get(k)) for k in bs if assign.get(k)]
        ds = tuners(e["lo"], e["hi"])
        weak = bool(ds) and (antennas.fit(antenna_of(m, ds[0]), e["lo"], e["hi"], antenna_cm(m, ds[0])) or {}).get("fit") == "poor"
        places.append(dict(e, receivers=ds, weak=weak, bands=bs, scanned=scanned,
                           heard=sum(1 for h in heard if e["lo"] - 0.002 <= h["mhz"] <= e["hi"] + 0.002)))
    pics = pictures(limit=6)["pictures"]
    return dict(heard=heard, places=places, pictures=pics, ts=now,
                receivers=[dict(id=d, name=BD.RECEIVERS[d].get("name", d), ranges=r) for d, r in plays.items()])

# ---- police, fire and EMS channels near here (channels.py; the Police & Fire page) ----
CHAN_REF = os.path.join(os.path.dirname(DB_PATH), "channels-us.db")
_CHAN = {"t": 0.0}


def _chan_rx(m):
    """Receivers that can sweep and play a narrow channel, enabled ones first."""
    try: en = json.loads(m.get("rx_enabled") or "{}")
    except ValueError: en = {}
    return sorted((d for d, R in BD.RECEIVERS.items() if R.get("spectrum") == "host"), key=lambda d: en.get(d) is False)


def _chan_can(m, f):
    return next((d for d in _chan_rx(m) if any(a <= f <= b for a, b in BD.RECEIVERS[d].get("rx", []))), None)


def _chan_cover(m, f, own=True):
    """The swept band that shows this channel in fine enough detail; own=False leaves out the ranges made for this page."""
    a = BD.read_assign(m); auto = {r["key"] for r in json.loads(m.get("custom_bands") or "[]") if r.get("auto") == "channels"}
    c = [k for k, B in BD.BANDS.items() if a.get(k) and B["f_lo"] + 0.01 <= f <= B["f_hi"] - 0.01 and B["step"] <= 0.0125 and not B.get("every_s")
         and (own or k not in auto)]
    return min(c, key=lambda k: BD.BANDS[k]["step"]) if c else None


def channels_sync():
    """Make the scan ranges match the picked channels: a range is kept while it's still needed, added or removed otherwise."""
    c = db_rw(change=True)
    try:
        m = dict(c.execute("SELECT key, value FROM meta")); _load_rx(m)
        fs = [r["mhz"] for r in channels.selected(c)]
        want = {(lo, hi): n for lo, hi, n in channels.ranges([f for f in fs if _chan_can(m, f) and not _chan_cover(m, f, own=False)])}
        rows = _custom_rows(c); a = BD.read_assign(m); keep, have = [], set()
        for r in rows:
            if r.get("auto") == "channels" and (r["lo"], r["hi"]) not in want: a.pop(r["key"], None); continue
            if r.get("auto") == "channels": have.add((r["lo"], r["hi"]))
            keep.append(r)
        nid = _custom_last(m, rows); added = 0
        for (lo, hi) in want:
            if (lo, hi) in have: continue
            nid += 1; added += 1
            keep.append(dict(id=nid, key=f"u{nid}", label=f"Police & fire {lo:g}–{hi:g} MHz", short=f"P&F {lo:g}"[:14], lo=lo, hi=hi, step=channels.STEP,
                             created=time.time(), auto="channels", group="Police & fire", color="#dc2626",
                             about="Made by the Police & Fire page for the channels picked there."))
            a[f"u{nid}"] = _chan_can(m, (lo + hi) / 2) or _chan_can(m, lo)
        gone = len(rows) + added - len(keep)
        if added or gone:
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("custom_bands", json.dumps(keep)))
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("band_assign", json.dumps(a)))
            c.execute("INSERT OR REPLACE INTO meta VALUES ('custom_last', ?)", (str(nid),))
            c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                      (time.time(), f"Police & fire: {len(want)} range{'' if len(want) == 1 else 's'} swept for {len(fs)} channels", time.time(), "system"))
        c.commit()
    finally:
        c.close()
    if added or gone: sync_custom(force=True); _HW["t"] = 0; _OV.clear()
    return dict(ranges=len(want), added=added, removed=gone)


def channels_page():
    c = db_rw()
    try:
        sel = channels.selected(c); m = dict(c.execute("SELECT key, value FROM meta")); c.commit()
        calls, tones = channels.calls(c, sel), channels.tones_heard(c)
    finally: c.close()
    _load_rx(m); now = time.time()
    try: loc = json.loads(m.get("chan_loc") or "null")
    except ValueError: loc = None
    try: st = json.loads(m.get("station") or "{}") or {}
    except ValueError: st = {}
    for r in sel:
        r["receiver"] = _chan_can(m, r["mhz"]); r["band"] = _chan_cover(m, r["mhz"])
        r["live"] = bool(r["last"] and r["last"] > now - 90)
        r["playable"] = bool(r["receiver"]) and bool(set(r["modes"]) & set("ap")); r["followable"] = bool(r["receiver"]) and channels.followable(r["modes"]); r["tones"] = tones.get(r["mhz"], [])
    rs = [dict(key=k, lo=B["f_lo"], hi=B["f_hi"], rx=BD.read_assign(m).get(k)) for k, B in BD.BANDS.items()
          if any(r["band"] == k for r in sel)]
    return dict(following=_following(), calls=calls, location=loc, station=st.get("lat") is not None, selected=sel, ranges=rs, data=channels.ref_info(CHAN_REF), categories=channels.CATS,
                modes=channels.MODES, tunable=[r for d in _chan_rx(m) for r in BD.RECEIVERS[d].get("rx", [])], ts=now)


def channels_near():
    m = dict(dbq("SELECT key, value FROM meta")); loc = json.loads(m.get("chan_loc") or "null")
    if not loc: raise ValueError("set a location first")
    c = db_rw()
    try: have = {(r["mhz"], r["agency"]) for r in channels.selected(c)}
    finally: c.close()
    ag = channels.nearby(CHAN_REF, loc["lat"], loc["lon"], loc["miles"])
    for a in ag:
        for x in a["channels"]: x["picked"] = (x["mhz"], a["agency"]) in have
    return dict(location=loc, agencies=ag)


def channels_post(what, body):
    """location {q | station, miles} · data · pick {agency, state, mhz?, on} · add {mhz, agency, ...} · import {csv} · remove {ids | all}"""
    if what == "data": channels.ref_download_bg(CHAN_REF); return dict(ok=True)
    if what == "location":
        if body.get("clear"): _meta_rw("chan_loc", lambda _: None); return dict(ok=True, location=None)
        def upd(cur):
            cur = dict(cur or {})
            if body.get("station"):
                st = json.loads((dbq("SELECT value FROM meta WHERE key = 'station'") or [("{}",)])[0][0]) or {}
                if st.get("lat") is None: raise ValueError("no satellite location is set")
                cur.update(lat=st["lat"], lon=st["lon"], label="Satellite location")
            elif body.get("q"):
                la, lo, label = channels.locate(CHAN_REF, body["q"])
                if not (-90 <= la <= 90 and -180 <= lo <= 180): raise ValueError("latitude, longitude: out of range")
                cur.update(lat=round(la, 3), lon=round(lo, 3), label=label[:60])
            if "lat" not in cur: raise ValueError("give a ZIP code, a town, or latitude and longitude")
            cur["miles"] = min(max(float(body.get("miles") or cur.get("miles") or 15), 1), 100)
            return cur
        return dict(ok=True, location=_meta_rw("chan_loc", upd))
    near = None
    if what == "pick":
        near = next((a for a in channels_near()["agencies"] if a["agency"] == body.get("agency") and a["state"] == body.get("state")), None)
        if not near: raise ValueError("that agency isn't in the list for this location")
    note = ""; c = db_rw()
    try:
        channels.table(c); n = 0
        if what == "pick":
            f = body.get("mhz")
            ch = [x for x in near["channels"] if abs(x["mhz"] - float(f)) < 1e-6] if f is not None else \
                 channels.default_pick(near) if body.get("on", True) else near["channels"]
            if body.get("on", True):
                n = channels.add(c, [dict(x, agency=near["agency"], state=near["state"]) for x in ch], "fcc")
                if not ch: note = "only trunked channels, which can't be followed here"
            else:
                for x in ch: n += c.execute("DELETE FROM ps_chan WHERE mhz = ? AND agency = ?", (x["mhz"], near["agency"])).rowcount
        elif what == "add": n = channels.add(c, [body], "manual"); note = "" if n else "already in the list"
        elif what == "import":
            rows, bad = channels.parse_csv(body.get("csv")); n = channels.add(c, rows[:500], "import")
            note = f"{n} added" + (f", {len(rows[:500]) - n} already there" if len(rows[:500]) > n else "") + (f", {bad} lines skipped" if bad else "") + \
                   (f", the first 500 of {len(rows)} taken" if len(rows) > 500 else "")
        elif what == "set":                                  # {id, mute?, gate?, tone?}: skip it when following; play only its tone
            i = int(body.get("id") or 0)
            if "mute" in body: n = c.execute("UPDATE ps_chan SET mute = ? WHERE id = ?", (int(bool(body["mute"])), i)).rowcount
            if "tone" in body:
                t = channels.tone_value(body["tone"])
                if body["tone"] and not t: raise ValueError("that isn't a CTCSS tone, e.g. 94.8")
                n = c.execute("UPDATE ps_chan SET tone = ?, gate = ? WHERE id = ?", (f"{t:g}" if t else "", int(bool(t and body.get("gate", True))), i)).rowcount
            if not n: raise ValueError("no such channel")
        elif what == "remove":
            if body.get("all"): n = c.execute("DELETE FROM ps_chan").rowcount
            else:
                for i in body.get("ids") or []: n += c.execute("DELETE FROM ps_chan WHERE id = ?", (int(i),)).rowcount
        else: raise ValueError("unknown action")
        c.commit()
    finally:
        c.close()
    r = channels_sync()
    return dict(ok=True, changed=n, note=note, ranges=r["ranges"])


def channels_watch():
    """Every minute: which picked channels carried something since the last look; and refresh the list when it's a month old."""
    t0 = max(_CHAN["t"], time.time() - 600); now = time.time()
    c = db_rw()
    try:
        sel = channels.selected(c)
        if not sel: return
        m = dict(c.execute("SELECT key, value FROM meta")); _load_rx(m)
        by = {}
        for f in {r["mhz"] for r in sel}:
            k = _chan_cover(m, f)
            if k: by.setdefault(k, []).append(f)
        for k, fs in by.items():
            B = BD.BANDS[k]; n = len(B["freq"])
            sw = [(t, np.frombuffer(x, np.float16)) for t, x in c.execute("SELECT ts, max FROM band_sweeps WHERE band = ? AND ts > ? AND ts <= ?", (k, t0, now))]
            channels.note_activity(c, channels.activity(B["freq"], B["step"], [s for s in sw if len(s[1]) == n], fs))
        c.commit(); _CHAN["t"] = now
    finally:
        c.close()
    if os.path.exists(CHAN_REF) and time.time() - os.path.getmtime(CHAN_REF) > 32 * 86400:
        os.utime(CHAN_REF); channels.ref_download_bg(CHAN_REF)                            # at most one try a month


# ---- pictures (fax, SSTV, satellites) and scheduled recordings (see imaging.py, recorder.py, satpass.py) ----
IMG_DIR = os.path.join(os.path.dirname(DB_PATH), "images")
BB_DIR = os.path.join(os.path.dirname(DB_PATH), "baseband")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def _json_files(folder):
    out = []
    try: names = os.listdir(folder)
    except OSError: return out
    for f in names:
        if not f.endswith(".json"): continue
        try:
            with open(os.path.join(folder, f)) as fh: out.append(json.load(fh))
        except (OSError, ValueError): continue
    return out


def pictures(limit=200):
    imgs = [m for m in _json_files(IMG_DIR) if m.get("lines", 1) or m.get("kind") == "satellite"]
    for m in imgs:
        p = os.path.join(IMG_DIR, m.get("file") or "")
        m["ready"] = os.path.exists(p); m["size"] = os.path.getsize(p) if m["ready"] else 0
        if m.get("state") == "receiving" and time.time() - (m.get("updated") or m.get("started") or 0) > 120: m["state"] = "stopped"
    imgs.sort(key=lambda m: m.get("started") or 0, reverse=True)
    return dict(pictures=imgs[:limit])


def pictures_page():
    """The Pictures page: the pictures, how the last tries for one ended, and which kinds can be received here (pictures.py)."""
    import pictures as P, scanner
    c = db()
    try: m = dict(c.execute("SELECT key, value FROM meta"))
    finally: c.close()
    _load_rx(m)
    try: off = {d for d, on in json.loads(m.get("rx_enabled") or "{}").items() if on is False}
    except ValueError: off = set()
    off |= {g["id"] for g in json.loads(m.get("rx_inventory") or "{}").get("absent") or [] if not g.get("running")}
    rx = {d: (R.get("name", d), R.get("rx", [])) for d, R in BD.RECEIVERS.items() if d not in off}
    streams = {d: v for d, v in rx.items() if BD.RECEIVERS[d].get("spectrum") == "host"}
    gapfree = {d: v for d, v in rx.items() if "gapfree" in (BD.RECEIVERS[d].get("features") or ())}
    fit = lambda d, lo, hi: antennas.fit(antenna_of(m, d), lo, hi, antenna_cm(m, d))
    return dict(pictures(), tries=P.tries(m), sources=P.sources(streams, gapfree, fit, json.loads(m.get("station") or "{}"), bool(scanner.satdump_bin())))


def picture_delete(body):
    i = str(body.get("id") or "")
    if not _SAFE_ID.match(i): raise ValueError("id")
    n = 0
    for ext in (".png", ".json"):
        try: os.remove(os.path.join(IMG_DIR, i + ext)); n += 1
        except OSError: pass
    return dict(ok=bool(n))


def basebands():
    import scanner
    out = _json_files(BB_DIR)
    for m in out:
        p = os.path.join(BB_DIR, m.get("file") or "")
        m["kept"] = os.path.exists(p)
        if m.get("state") == "recording" and time.time() - (m.get("started") or 0) > 4 * 3600: m["state"] = "stopped"
    out.sort(key=lambda m: m.get("started") or 0, reverse=True)
    return dict(recordings=out[:100], satdump=bool(scanner.satdump_bin()))


def recordings_get():
    import recorder
    c = db()
    try: m = dict(c.execute("SELECT key, value FROM meta"))
    finally: c.close()
    j = lambda k, d: json.loads(m[k]) if m.get(k) else d
    now = time.time()
    recs = j("recordings", [])
    for r in recs:
        o = recorder.occurrences(r, now)
        r["next"] = o[1] if o else None
    st = j("station", {}) or {}
    ps = (j("passes", {}) or {}).get("passes", []) if st.get("sats") else []
    import satpass
    return dict(recordings=recs, presets=recorder.PRESETS, station=st, passes=[p for p in ps if p["los"] > now][:12],
                satellites=[dict(catnr=k, **v) for k, v in satpass.SATS.items()],
                tles={k: dict(name=v.get("name"), fetched=v.get("fetched")) for k, v in (j("tles", {}) or {}).items()},
                meteor_pipeline=recorder.METEOR_PIPELINE)


def _meta_rw(key, fn):
    c = db_rw(change=True)
    try:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        cur = json.loads(row[0]) if row else None
        new = fn(cur)
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(new))); c.commit()
        return new
    finally:
        c.close()


def recording_save(body):
    """Add or change a scheduled recording: daily at HH:MM UTC, or once at a unix time."""
    import audio
    try: mhz = float(body.get("mhz"))
    except (TypeError, ValueError): raise ValueError("mhz: frequency in MHz (for fax, the dial frequency: 1.9 kHz below the published one)")
    mode = (body.get("mode") or "auto").lower()
    if mode not in ("auto", "iq") and mode not in audio.MODES: raise ValueError("mode")
    dec = body.get("decoder") or None
    if dec not in (None, "wefax", "sstv", "auto"): raise ValueError("decoder: wefax, sstv or auto")
    minutes = min(max(float(body.get("minutes") or 15), 1), 240)
    r = dict(id=str(body.get("id") or f"r{int(time.time() * 1000) % 10**9:x}"), label=str(body.get("label") or f"{mhz:g} MHz")[:80],
             mhz=round(mhz, 6), mode=mode, decoder=dec, minutes=minutes, rx=body.get("rx") or None, enabled=body.get("enabled", True) is not False)
    if body.get("daily"):
        hh, mm = (int(x) for x in str(body["daily"]).split(":")[:2])
        if not (0 <= hh < 24 and 0 <= mm < 60): raise ValueError("daily: HH:MM (UTC)")
        r["daily"] = f"{hh:02d}:{mm:02d}"
    elif body.get("at"):
        r["at"] = float(body["at"])
    else: raise ValueError("when: daily (HH:MM UTC) or at (a time)")
    def upd(cur):
        cur = [x for x in (cur or []) if x.get("id") != r["id"]]
        if len(cur) >= 50: raise ValueError("50 recordings at most")
        return cur + [r]
    _meta_rw("recordings", upd)
    return r


def recording_delete(body):
    i = body.get("id")
    _meta_rw("recordings", lambda cur: [x for x in (cur or []) if x.get("id") != i])
    return dict(ok=True)


def recording_enable(body):
    i = body.get("id"); on = body.get("enabled", True) is not False
    _meta_rw("recordings", lambda cur: [dict(x, enabled=on) if x.get("id") == i else x for x in (cur or [])])
    return dict(ok=True)


def station_set(body):
    """This Pi's location (for satellite passes). Kept only in this Pi's database."""
    def upd(cur):
        cur = dict(cur or {})
        if "lat" in body or "lon" in body:
            if body.get("lat") in (None, "") or body.get("lon") in (None, ""):
                cur.pop("lat", None); cur.pop("lon", None)
            else:
                lat, lon = round(float(body["lat"]), 3), round(float(body["lon"]), 3)
                if not (-90 <= lat <= 90 and -180 <= lon <= 180): raise ValueError("lat/lon")
                cur.update(lat=lat, lon=lon)
        if "sats" in body: cur["sats"] = bool(body["sats"])
        if "min_el" in body: cur["min_el"] = min(max(float(body["min_el"]), 5), 80)
        if "sat_ids" in body: cur["sat_ids"] = [int(x) for x in body["sat_ids"] or []]
        return cur
    st = _meta_rw("station", upd)
    c = db_rw()
    try: c.execute("DELETE FROM meta WHERE key = 'passes'"); c.commit()
    finally: c.close()
    return st

# ---- API tokens for the MCP endpoint (see apitokens.py) ----
def token_list():
    import apitokens
    c = db_rw()
    try: toks = apitokens.list_tokens(c)
    finally: c.close()
    return dict(tokens=toks, required=bool(toks), scopes=list(apitokens.SCOPES))


def token_create(body):
    import apitokens
    c = db_rw()
    try: row, token = apitokens.create(c, body.get("name"), body.get("scope") or "full")
    finally: c.close()
    return dict(row, token=token, note="Copy it now: only a hash is kept, so it can't be shown again.")


def token_revoke(body):
    import apitokens
    c = db_rw()
    try: ok = apitokens.revoke(c, body.get("id"))
    finally: c.close()
    if not ok: raise ValueError("no such token")
    return dict(ok=True)


def netlabel_set(body):
    """Label a network from the page. kind 'ap' (key = ap_id: applies to all the AP's BSSIDs heard in the last day),
    'ssid' or 'bssid'; owner 'mine' | 'neighbour' | 'auto' (back to automatic); name '' clears it."""
    kind, key = body.get("kind"), str(body.get("key") or "")
    owner = body.get("owner"); name = body.get("name")
    if kind not in ("ap", "ssid", "bssid") or not key: raise ValueError("kind must be ap, ssid or bssid, with a key")
    if owner not in (None, "mine", "neighbour", "auto"): raise ValueError("owner must be mine, neighbour or auto")
    if name is not None and len(str(name)) > 60: raise ValueError("name too long (60 characters max)")
    keep = tuple(k for k, v in (("owner", owner), ("name", name)) if v is None)
    c = db_rw()
    try:
        if kind == "ap":
            now = time.time(); nets = modem_summary(now - 86400, now)["networks"]
            members = [n["bssid"] for n in nets if n.get("ap_id") == key.lower()] or [key]
            for b in members: netlabels.set_label(c, "bssid", b, owner=owner, name=name, keep=keep)
        else:
            netlabels.set_label(c, kind, key, owner=owner, name=name, keep=keep)
        c.commit()
    finally:
        c.close()
    _MOD.clear(); _NM["t"] = 0; _CLS_CACHE.clear()
    return dict(ok=True)

def ble_summary(t0, t1):
    c = db()
    try:
        try:
            devs = c.execute("""SELECT addr, addr_type, first_seen, last_seen, name, vendor, kind, adv_type, rssi_last, rssi_max, count
                                FROM ble_dev WHERE last_seen >= ? AND first_seen <= ? ORDER BY rssi_last DESC""", (t0, t1)).fetchall()
            st = c.execute("SELECT ts, reports, devices FROM ble_stats WHERE ts >= ? AND ts <= ? ORDER BY ts", (t0, t1)).fetchall()
        except sqlite3.OperationalError:
            return dict(devices=[], groups=[], total=0, reports_per_min=0)
    finally:
        c.close()
    cols = ["addr", "addr_type", "first_seen", "last_seen", "name", "vendor", "kind", "adv_type", "rssi_last", "rssi_max", "count"]
    D = [dict(zip(cols, r)) for r in devs]
    groups = {}
    for d in D:
        k = (d["vendor"] or "Unknown", d["kind"] or ("named device" if d["name"] else "unidentified"))
        g = groups.setdefault(k, dict(vendor=k[0], kind=k[1], n=0, best_rssi=-127, names=set()))
        g["n"] += 1; g["best_rssi"] = max(g["best_rssi"], d["rssi_last"] or -127)
        if d["name"]: g["names"].add(d["name"].strip())
    G = sorted(groups.values(), key=lambda g: -g["n"])
    for g in G: g["names"] = sorted(g["names"])[:6]
    span = (st[-1][0] - st[0][0]) / 60 if len(st) > 1 else 0
    rpm = sum(r[1] for r in st) / span if span > 0 else 0
    return dict(total=len(D), named=sum(1 for d in D if d["name"]), groups=G, devices=D[:60], reports_per_min=round(rpm),
                note="Phones and AirTags rotate random addresses every ~15 min, so device counts over long windows overstate the number of physical devices.")

# ---- decoded-packet summaries (802.11, 802.15.4, DECT, cellular, burst inventory) ----
import netlabels, modem
from burstclass import label_at
PI_OUIS = ("b8:27:eb", "dc:a6:32", "e4:5f:01", "d8:3a:dd", "2c:cf:67", "28:cd:c1")
_OWN = {"t": 0, "v": frozenset()}
def own_macs(root="/sys/class/net"):
    """Addresses of this machine's network interfaces (re-read every minute: USB adapters come and go)."""
    if not _OWN["t"] or time.time() - _OWN["t"] > 60:
        v = set()
        try: names = os.listdir(root)
        except OSError: names = []
        for n in names:
            try:
                with open(os.path.join(root, n, "address")) as f: a = f.read().strip().lower()
            except OSError: continue
            if len(a) == 17 and a not in ("00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"): v.add(a)
        _OWN.update(t=time.time(), v=frozenset(v))
    return _OWN["v"]
_NM = {"t": 0, "v": {}}
def net_map(force=False):
    """{bssid: network} for every BSSID the radio heard in the last 6 h, with owner and AP name (netlabels.resolve)."""
    if force or time.time() - _NM["t"] > 30:
        now = time.time()
        try: _NM["v"] = {n["bssid"].lower(): n for n in modem_summary(now - 6 * 3600, now)["networks"]}
        except Exception: pass
        _NM["t"] = time.time()
    return _NM["v"]
def ap_name(m, nm=None):
    """Name of one of your APs that broadcasts BSSID m, or None."""
    n = (net_map() if nm is None else nm).get((m or "").lower())
    return n.get("ap") if n else None
def mac_label(m, nm=None):
    if not m or m in ("ff:ff:ff:ff:ff:ff",): return None
    if m.lower() in own_macs(): return "this scanner"
    o = m.split(":")
    n = (net_map() if nm is None else nm).get(m.lower()) if len(o) == 6 else None
    if n and n.get("owner") == "mine": return (n.get("ap_name") or "your AP") + " (your AP)"
    if n and n.get("ap_name"): return n["ap_name"] + " (neighbour)"
    if m[:8].lower() in PI_OUIS: return "Raspberry Pi"
    if int(o[0], 16) & 2: return "randomised / private address"
    return None
INV_NAMES = {"other": None}

def decoded_summary(rows):
    W = dict(captures=0, packets=0, formats={}, rates={}, colors={}, frames={}, saturated=0, macs={}, ssids={}, by_channel={},
             strong_gain_captures=0, last=None)
    W5 = json.loads(json.dumps(W))
    Z = dict(captures=0, frames=[], pans={}, channels={}, last=None)
    D = dict(captures=0, sync_hits=0, packets=[], rfpis={}, overload=0, last=None)
    C = dict(captures=0, by_lo={}, nr=0, lte=0, overload=0, last=None)
    INV = {"2.4": {}, "5": {}, "dect": {}, "n41": {}}
    GB = {}                                  # other bands (sub-GHz, plugin bands): captures, burst inventory, plugin decoder output
    STD = {"inventory", "band", "gain", "fs", "decode_s", "device", "error", "plugin_errors", "inventory_error"}
    for ts, kind, tgt, freq, res in rows:
        if kind not in ("wifi", "wifi5", "iot", "dect", "cell", "band"): continue
        try: r = json.loads(res)
        except Exception: continue
        if kind == "band":
            b = r.get("band") or "?"; G = GB.setdefault(b, dict(captures=0, last=None, outputs={}, errors=0, freqs={}))
            G["captures"] += 1; G["last"] = max(G["last"] or 0, ts); G["freqs"][f"{freq:.3f}"] = G["freqs"].get(f"{freq:.3f}", 0) + 1
            if r.get("error") or r.get("plugin_errors"): G["errors"] += 1
            for k, v in r.items():
                if k not in STD and v: G["outputs"][k] = G["outputs"].get(k, 0) + (len(v) if isinstance(v, (list, dict)) else 1)
            I = INV.setdefault(b, {})
            for lab, n in ((r.get("inventory") or {}).get("by_label") or {}).items():
                if lab == "other": continue
                lab = label_at(lab, freq)                # captures stored before labels depended on the frequency
                I[lab] = I.get(lab, 0) + n
            continue
        band = "dect" if kind == "dect" else "n41" if kind == "cell" else "5" if kind == "wifi5" else "2.4"
        for lab, n in ((r.get("inventory") or {}).get("by_label") or {}).items():
            if lab == "other": continue
            if lab.startswith("receiver overload") and band == "2.4": lab = "saturated (very strong, likely this Pi)"
            lab = label_at(lab, freq)
            INV[band][lab] = INV[band].get(lab, 0) + n
        if kind in ("wifi", "wifi5"):
            Wd = W if kind == "wifi" else W5; base = 2407 if kind == "wifi" else 5000
            Wd["captures"] += 1
            if r.get("gain") is not None and r.get("gain") < 50: Wd["strong_gain_captures"] += 1
            for p in r.get("wifi_packets", []):
                Wd["packets"] += 1; Wd["last"] = ts
                fmt = {"legacy": "802.11a (legacy OFDM)" if kind == "wifi5" else "802.11a/g (legacy OFDM)", "HT": "802.11n (HT)", "HE": "802.11ax (HE)",
                       "HT?": "802.11n (HT)", "HE?": "802.11ax (HE)", "VHT": "802.11ac (VHT)", "VHT?": "802.11ac (VHT)"}.get(p.get("format"), "802.11b (DSSS)") if p.get("kind") != "dsss" else "802.11b (DSSS)"
                Wd["formats"][fmt] = Wd["formats"].get(fmt, 0) + 1
                if p.get("ht"): rk = f"11n MCS {p['ht']['mcs']}{' 40 MHz' if p['ht'].get('cbw') == 40 else ''}"
                elif p.get("he"): rk = f"11ax MCS {p['he']['mcs']}" + (f" {p['he']['bw']} MHz" if kind == "wifi5" and p["he"].get("bw") else "")
                elif p.get("vht"): rk = f"11ac {'MU-MIMO' if p['vht'].get('mu') else 'MCS ' + str(p['vht']['mcs'])} {p['vht']['cbw']} MHz"
                elif p.get("kind") == "dsss": rk = f"{p.get('rate')} Mbps (11b)"
                else: rk = f"{p.get('l_rate')} Mbps"
                Wd["rates"][rk] = Wd["rates"].get(rk, 0) + 1
                ch = str(int(round((freq + (p.get("f_off_mhz") or 0) - base) / 5)))
                Wd["by_channel"][ch] = Wd["by_channel"].get(ch, 0) + 1
                if p.get("he"):
                    col = str(p["he"]["bss_color"]); e = Wd["colors"].setdefault(col, dict(color=int(col), count=0, uplink=0, channels=set()))
                    e["count"] += 1; e["uplink"] += bool(p["he"].get("uplink")); e["channels"].add(int(ch))
                mc = p.get("mac") or {}
                if mc and not (mc.get("fcs_ok") or (not p.get("complete") and mc.get("ssid"))): mc = {}   # only checksum-valid frames
                if mc:
                    Wd["frames"][mc.get("type", "?")] = Wd["frames"].get(mc.get("type", "?"), 0) + 1
                    for role in ("bssid", "ta", "ra"):
                        a = mc.get(role)
                        if not a or a == "ff:ff:ff:ff:ff:ff": continue
                        e = Wd["macs"].setdefault(a, dict(mac=a, count=0, roles=set(), last=0, label=mac_label(a), channels=set()))
                        e["count"] += 1; e["roles"].add(role); e["last"] = max(e["last"], ts); e["channels"].add(int(ch))
                    if mc.get("ssid"):
                        key = (mc["ssid"], mc.get("bssid"))
                        e = Wd["ssids"].setdefault(key, dict(ssid=mc["ssid"], bssid=mc.get("bssid"), ap=mac_label(mc.get("bssid")), count=0, last=0, channel=int(ch)))
                        e["count"] += 1; e["last"] = max(e["last"], ts)
        if kind in ("wifi", "iot"):
            Z["captures"] += 1
            for f in r.get("ieee154", []):
                if not f.get("fcs_ok"): continue
                Z["last"] = ts; Z["channels"][str(f["channel"])] = Z["channels"].get(str(f["channel"]), 0) + 1
                pan = f.get("pan") or "?"
                e = Z["pans"].setdefault(pan, dict(pan=pan, count=0, stack=None, channel=f["channel"], addrs=set(), last=0))
                e["count"] += 1; e["last"] = max(e["last"], ts); e["stack"] = f.get("stack") or e["stack"]
                for k in ("src", "dst"):
                    if f.get(k) and f[k] != "0xffff": e["addrs"].add(f[k])
                Z["frames"].append(dict(ts=ts, channel=f["channel"], type=f.get("type"), stack=f.get("stack"), pan=pan, src=f.get("src"), dst=f.get("dst"), snr_db=f.get("snr_db")))
        if kind == "dect":
            D["captures"] += 1; dd = r.get("dect") or {}
            D["sync_hits"] += dd.get("sync_hits", 0)
            if (r.get("inventory") or {}).get("overload_pct", 0) > 5: D["overload"] += 1
            for p in dd.get("packets", []):
                D["last"] = ts; D["packets"].append(dict(ts=ts, **p))
                if p.get("rfpi"):
                    e = D["rfpis"].setdefault(p["rfpi"], dict(rfpi=p["rfpi"], count=0, carriers=set(), last=0, region=p["region"]))
                    e["count"] += 1; e["carriers"].add(p["channel"]); e["last"] = max(e["last"], ts)
        if kind == "cell":
            C["captures"] += 1; cc = r.get("cell") or {}
            if (r.get("inventory") or {}).get("overload_pct", 0) > 5: C["overload"] += 1
            e = C["by_lo"].setdefault(str(int(freq)), dict(lo=int(freq), tries=0, nr=0, lte=0, last_verdict=None, best_cp=0))
            e["tries"] += 1; e["last_verdict"] = cc.get("verdict")
            e["best_cp"] = max(e["best_cp"], cc.get("cp15", 0), cc.get("cp30", 0))
            if cc.get("scs_khz") == 30: e["nr"] += 1; C["nr"] += 1; C["last"] = ts
            elif cc.get("scs_khz") == 15: e["lte"] += 1; C["lte"] += 1; C["last"] = ts
    fix = lambda d: {k: (sorted(v) if isinstance(v, set) else v) for k, v in d.items()}
    for Wd in (W, W5):
        Wd["macs"] = sorted((fix(v) for v in Wd["macs"].values()), key=lambda e: (-(e["label"] is not None and "AP" in (e["label"] or "")), -e["count"]))[:40]
        Wd["colors"] = sorted((fix(v) for v in Wd["colors"].values()), key=lambda e: -e["count"])
        Wd["ssids"] = sorted(Wd["ssids"].values(), key=lambda e: -e["count"])[:20]
    Z["pans"] = sorted((fix(v) for v in Z["pans"].values()), key=lambda e: -e["count"]); Z["frames"] = Z["frames"][-20:][::-1]
    D["rfpis"] = sorted((fix(v) for v in D["rfpis"].values()), key=lambda e: -e["count"]); D["packets"] = D["packets"][-20:][::-1]
    C["by_lo"] = sorted(C["by_lo"].values(), key=lambda e: e["lo"])
    return dict(wifi=W, wifi5=W5, ieee154=Z, dect=D, cell=C, inventory=INV, bands=GB)

# ---- cross-check the spectral classifier against what the raw-capture decoders actually decoded ----
_EV = {"t": 0, "key": None, "v": None}
def decode_evidence(t0, t1):
    t0 = min(t0, t1 - 1800)                                  # judge over at least the last 30 min of captures
    key = (int(t0 // 30), int(t1 // 30))
    if _EV["key"] == key and time.time() - _EV["t"] < 30: return _EV["v"]
    c = db()
    try:
        rows = c.execute("SELECT ts, kind, target, freq, result FROM rawcap WHERE ts BETWEEN ? AND ? AND kind IN ('wifi','iot')", (t0, t1)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        c.close()
    los, zf, wf = [], {}, {}
    for ts, kind, tgt, freq, res in rows:
        try: r = json.loads(res)
        except Exception: continue
        los.append(freq)
        for f in r.get("ieee154", []):
            if f.get("fcs_ok"):
                e = zf.setdefault(f["channel"], dict(n=0, pans=set(), stack=None)); e["n"] += 1
                if f.get("pan"): e["pans"].add(f["pan"])
                e["stack"] = f.get("stack") or e["stack"]
        for pk in r.get("wifi_packets", []):
            ch = int(round((freq + (pk.get("f_off_mhz") or 0) - 2407) / 5))
            e = wf.setdefault(ch, dict(n=0, fmt={})); e["n"] += 1
            fm = {"HE": "11ax", "HT": "11n", "legacy": "11a/g"}.get(pk.get("format"), "11b" if pk.get("kind") == "dsss" else "OFDM")
            e["fmt"][fm] = e["fmt"].get(fm, 0) + 1
    v = dict(los=los, zigbee=zf, wifi=wf)
    _EV.update(t=time.time(), key=key, v=v)
    return v

# ---- modem layer: what the C5's own Wi-Fi receiver decoded (SURVEY) and the bursts it labelled (CAPSNIFF) ----
_MOD = {}
def modem_summary(t0, t1):
    key = (int(t0 // 20), int(t1 // 20))
    hit = _MOD.get(key)
    if hit and time.time() - hit[0] < 20: return hit[1]
    c = db()
    try:
        try:
            rows = c.execute("SELECT ts, channel, result FROM modem_survey WHERE ts >= ? AND ts <= ? ORDER BY ts", (t0, t1)).fetchall()
            lrows = c.execute("SELECT ts, channel, result FROM modem_label WHERE ts >= ? AND ts <= ? ORDER BY ts", (t0, t1)).fetchall()
        except sqlite3.OperationalError:
            rows, lrows = [], []
        labels = netlabels.load_labels(c)
        try: pi_bssid = (json.loads((c.execute("SELECT value FROM meta WHERE key = 'pi_link_now'").fetchone() or ["null"])[0]) or {}).get("bssid")
        except Exception: pi_bssid = None
        if not pi_bssid:          # Wi-Fi off for now (quiet mode, Ethernet): the last network it was on is still yours
            try: pi_bssid = (c.execute("SELECT bssid FROM pi_link WHERE state = 'connected' AND bssid IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone() or [None])[0]
            except sqlite3.OperationalError: pi_bssid = None
    finally:
        c.close()
    nets, chans, clients = {}, {}, {}
    for ts, ch, res in rows:
        try: r = json.loads(res)
        except Exception: continue
        if r.get("error") is not None or not r.get("totals"): continue
        T = r["totals"]
        chans[ch] = dict(channel=ch, ts=ts, frames=T["frames"], bad_fcs=T["bad_fcs"], data=T["data"], noise_floor=T["noise_floor"],
                         formats=T["formats"], networks=len(r.get("bss", [])), addresses=len(r.get("addrs", [])), dwell_ms=r.get("dwell_ms"))
        for b in r.get("bss", []):
            e = nets.get(b["bssid"])
            if e is None:
                e = nets[b["bssid"]] = dict(bssid=b["bssid"], first=ts, ap=None, ssid=None, hidden=True)
            e.update(last=ts, channel=b["ds_channel"] or ch, width=b["width"], block=b["block"], color=b["color"] if b["color"] >= 0 else e.get("color"),
                     he=b["he"], rssi=b["rssi"], rssi_max=b["rssi_max"], band="5" if (b["ds_channel"] or ch) > 14 else "2.4", interval_tu=b["interval_tu"])
            if b.get("ssid"): e.update(ssid=b["ssid"], hidden=False)
        for a in r.get("addrs", []):
            if a["role"] == "s" and a.get("bssid"):
                cl = clients.setdefault(a["bssid"], {})
                k = cl.setdefault(a["addr"], dict(addr=a["addr"], frames=0, rssi=a["rssi"], last=ts, label=None))
                k["frames"] += a["frames"]; k["rssi"] = a["rssi"]; k["last"] = ts
    # who owns what, and what the APs are called (netlabels: discovered from the Pi's own link, plus your labels)
    if labels == {"bssid": {}, "ssid": {}} and netlabels.legacy_names():
        try:
            w = db_rw()
            try:
                if netlabels.seed_from_legacy(w, list(nets.values())): labels = netlabels.load_labels(w)
            finally:
                w.close()
        except Exception:
            pass
    owners = netlabels.resolve(list(nets.values()), labels, pi_bssid, netlabels.legacy_names())
    nm = {b.lower(): e for b, e in nets.items()}
    for cl in clients.values():
        for k in cl.values(): k["label"] = mac_label(k["addr"], nm)
    for b, e in nets.items():
        cl = clients.get(b, {})
        e["clients"] = len(cl)
        e["client_list"] = sorted(cl.values(), key=lambda x: -x["frames"])[:12]
    L = dict(runs=0, captures=0, bursts=0, matched=0, by_frame={}, unclaimed={}, by_channel={}, sources={}, last=None)
    for ts, ch, res in lrows:
        try: r = json.loads(res)
        except Exception: continue
        if r.get("error"): continue
        L["runs"] += 1; L["captures"] += r.get("captures", 0); L["bursts"] += r.get("bursts", 0); L["matched"] += len(r.get("matched", [])); L["last"] = ts
        e = L["by_channel"].setdefault(str(ch), dict(channel=ch, runs=0, bursts=0, matched=0, unclaimed={}))
        e["runs"] += 1; e["bursts"] += r.get("bursts", 0); e["matched"] += len(r.get("matched", []))
        for k, v in (r.get("matched_by_frame") or {}).items(): L["by_frame"][k] = L["by_frame"].get(k, 0) + v
        for k, v in (r.get("unclaimed_by_kind") or {}).items():
            k = modem.kind_on(k, ch)
            L["unclaimed"][k] = L["unclaimed"].get(k, 0) + v; e["unclaimed"][k] = e["unclaimed"].get(k, 0) + v
        for m in r.get("matched", []):
            src = m.get("addr")
            if not src: continue
            nm_ = (nets.get(src) or {}).get("ssid") or ap_name(src, nm) or mac_label(src, nm) or src
            s_ = L["sources"].setdefault(src, dict(addr=src, name=nm_, bursts=0, rssi=m["rssi"]))
            s_["bursts"] += 1; s_["rssi"] = m["rssi"]
    L["sources"] = sorted(L["sources"].values(), key=lambda x: -x["bursts"])[:15]
    out = dict(networks=sorted(nets.values(), key=lambda e: (e["band"], e["channel"], -(e.get("rssi") or -200))),
               channels=sorted(chans.values(), key=lambda e: e["channel"]), labels=L, owners=owners,
               last_survey=max((r[0] for r in rows), default=None), t0=t0, t1=t1)
    try: out["zigbee"] = zigbee_summary(min(t0, t1 - 6 * 3600), t1)        # sparse traffic: always look back 6 h
    except Exception as e: out["zigbee"] = {"error": str(e)}
    _MOD[key] = (time.time(), out)
    if len(_MOD) > 50: _MOD.clear()
    return out

_ZS = {}
def zigbee_summary(t0, t1):
    """802.15.4 networks (Zigbee / Thread PANs) the C5's own 802.15.4 receiver heard between t0 and t1."""
    key = (int(t0 // 30), int(t1 // 30))
    hit = _ZS.get(key)
    if hit and time.time() - hit[0] < 30: return hit[1]
    import modem
    c = db()
    try:
        try: rows = c.execute("SELECT ts, result FROM modem_zsurvey WHERE ts >= ? AND ts <= ? ORDER BY ts", (t0, t1)).fetchall()
        except sqlite3.OperationalError: rows = []
    finally:
        c.close()
    res = []
    for ts, r in rows:
        try: res.append(json.loads(r))
        except Exception: pass
    out = modem.z_networks(res)
    last = {}
    for r in res:
        if r.get("n"): last[r["channel"]] = max(last.get(r["channel"], 0), r.get("ts", 0))
    for n in out["networks"]: n["last"] = last.get(n["channel"])
    out.update(surveys=len({round(r.get("ts", 0) / 60) for r in res if r.get("dwell_ms", 0) < 1000}), last_survey=max((r[0] for r in rows), default=None))
    _ZS[key] = (time.time(), out)
    if len(_ZS) > 50: _ZS.clear()
    return out

_CAL = {"t": 0, "v": {}}
def dbm_cal():
    """Relative sweep dB -> approx dBm per band, for bands the ESP32-C5 sweeps. Primary: the modem's own noise-floor
    estimate (dBm in 20 MHz) against the sweep's quiet level per 0.3125 MHz bin. Cross-check: beacon RSSI of your APs vs
    the sweep peak on their channel (biased high when something louder, e.g. this Pi, shares the channel)."""
    if time.time() - _CAL["t"] < 600: return _CAL["v"]
    import bands as BD
    now = time.time(); t0 = now - 1800; out = {}
    try:
        M = modem_summary(t0, now)
        c = db()
        try:
            mt = dict(c.execute("SELECT key, value FROM meta"))
            _load_rx(mt)
            assign = BD.read_assign(mt)
            for band in ("wifi", "wifi5"):
                dev = assign.get(band)                     # only a receiver whose own modem measures the noise floor in dBm
                if not dev or "wifi_survey" not in (BD.RECEIVERS.get(dev, {}).get("features") or []): continue
                rows = band_rows(c, band, "mean, max", t0)
                nfs = [ch["noise_floor"] for ch in M["channels"] if (ch["channel"] > 14) == (band == "wifi5") and ch.get("noise_floor")]
                if len(rows) < 10 or not nfs: continue
                Mn = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in rows])
                X = np.stack([np.frombuffer(r[2], np.float16).astype(np.float32) for r in rows])
                floor = float(np.percentile(Mn, 10)); nf = float(np.median(nfs))
                k = (nf - 10 * np.log10(20 / 0.3125)) - floor
                f = BD.BANDS[band]["freq"]; ks = []
                for n in M["networks"]:
                    if not n.get("ap") or (n["band"] == "5") != (band == "wifi5") or n.get("rssi") is None: continue
                    fc = 2407 + 5 * n["channel"] if n["channel"] <= 14 else 5000 + 5 * n["channel"]
                    lvl = float(np.percentile(np.median(X[:, np.abs(f - fc) <= 8], 1), 90))
                    ks.append((n["rssi"] - 10 * np.log10(52)) - lvl)
                out[band] = dict(offset=round(k, 1), method="modem noise floor", modem_nf_dbm=nf, sweep_floor=round(floor, 1),
                                 beacon_check=round(float(np.median(ks)), 1) if ks else None, beacon_n=len(ks),
                                 gain=(json.loads(mt.get(BD.meta_keys(dev)[0]) or "{}").get("gain") or int(mt.get("sdr5_gain") or 0)), device=dev, ts=now)
        finally:
            c.close()
    except Exception as e:
        out = {"error": str(e)}
    _CAL.update(t=time.time(), v=out)
    return out

# ---- signals nothing could name: cases, their captures, and the classifiers added for them (unknowns.py) ----
def _unknown_db(fn, *a, **kw):
    c = db_rw()
    try: unknowns.ensure(c); return fn(c, *a, **kw)
    finally: c.close()

def annotate_cases(dets):
    try: return _unknown_db(lambda c: unknowns.annotate(dets, unknowns.cases(c)))
    except Exception: return dets                                     # the detections matter more than their notes

def unknown_watch(band, boxes):
    if band not in SURVEYS and band not in ("focus", "lightning"): _unknown_db(unknowns.observe, band, boxes)     # a survey's bins are too coarse; focus is someone looking; lightning is all about noise

def screen_watch(band):
    """Weak signals on the touchscreen's frequencies often show only when 15 minutes of sweeps are looked at together, not in the
    timeline's 2-minute pieces: open their cases from that view."""
    if band in SURVEYS or band in BUILTIN_BANDS or band in ("focus", "lightning"): return
    if not _unknown_db(lambda c: unknowns.screen_lines(unknowns.cases(c))): return
    r = classify_band(band, 900)
    L = [dict(d, t0=r["t0"], t1=r["t1"]) for d in r["detections"] if d.get("screen_line")]
    if L: _unknown_db(unknowns.observe, band, L)

def _case_brief(k):
    R = k["result"] or {}
    return dict({a: k[a] for a in ("id", "band", "lo", "hi", "center", "label", "state", "level", "steady", "first", "last", "seen", "tries", "note", "rule_id")},
                found=R.get("label"), how=R.get("how"), summary=R.get("summary"), captured=R.get("ts"), capture=R.get("sid"))

def unknown_list(state=None, band=None):
    if state and state not in unknowns.STATES: raise ValueError("state: " + ", ".join(unknowns.STATES))
    ks = _unknown_db(unknowns.cases); counts = {s: sum(k["state"] == s for k in ks) for s in unknowns.STATES}
    return dict(counts=counts, signals=[_case_brief(k) for k in ks if (not state or k["state"] == state) and (not band or k["band"] == band)])

def unknown_get(cid):
    def go(c):
        k = unknowns.case(c, cid)
        return dict(_case_brief(k), result=k["result"], captures=unknowns.captures(c, IQ_DIR, k["id"]),
                    classifier=next((r for r in unknowns.rules(c) if r["id"] == k["rule_id"]), None))
    return _unknown_db(go)

def unknown_capture(body):
    """Capture a case's range now, on request (an automatic one waits for the signal to show in a sweep)."""
    m = dict(dbq("SELECT key, value FROM meta")); _load_rx(m)
    k = _unknown_db(unknowns.case, body.get("id"))
    dev = iq_pick_device(k["lo"], k["hi"], m)
    if not dev: raise ValueError(f"no switched-on receiver tunes {k['center']:g} MHz")
    lo, hi = unknowns.selection(k, BD.RECEIVERS[dev]["bw_max"])
    return iq_request(dict(lo=lo, hi=hi, n=body.get("n") or 24, seconds=body.get("seconds") or 20, msps=body.get("msps")), case=k["id"], steady=bool(k["steady"]))

def classifiers_post(what, body):
    if what == "test":
        from classifiers import learned
        out = _unknown_db(unknowns.test_rule, IQ_DIR, body.get("rule"), body.get("case"))
        s = out["rule"]["sweep"]; on = BD.read_assign(dict(dbq("SELECT key, value FROM meta")))
        near = [b for b, B in BD.BANDS.items() if on.get(b) and b not in SURVEYS and B["f_lo"] < s["hi"] and B["f_hi"] > s["lo"]][:4]
        out["would_name_now"] = [dict(band=b, center=d["center"], width_khz=round((d["hi"] - d["lo"]) * 1e3, 1), duty=d.get("duty"), label=d["label"])
                                 for b in near for d in classify_band(b, 900)["detections"] if learned.fits(s, d) and (d.get("case") or unknowns.is_unknown(d))]
        return out
    res = _unknown_db(unknowns.delete_rule, body.get("id")) if what == "delete" else _unknown_db(unknowns.save_rule, IQ_DIR, body.get("rule"), body.get("case"))
    _TL_CACHE.clear(); _CLS_CACHE.clear(); _OV.clear()                # past detections get the new names too
    return res

# ---- "Capture I/Q" sessions (the scanner does the capture; see scanner.run_iq / iqanalyse.py) ----
IQ_DIR = os.path.join(os.path.dirname(DB_PATH), "iqdwell")     # data/iq holds older bench captures

def iq_pick_device(lo, hi, m, feature=None):
    """The receiver that sweeps the band containing the selection, else any switched-on receiver that can tune it. feature: only
    one that has it."""
    _load_rx(m)
    assign = BD.read_assign(m)
    try: en = json.loads(m.get("rx_enabled") or "{}")
    except Exception: en = {}
    on = lambda d: en.get(d, True) is not False
    covers = lambda d: any(a <= lo and hi <= b for a, b in BD.RECEIVERS[d]["rx"]) and (not feature or feature in (BD.RECEIVERS[d].get("features") or []))
    c = (lo + hi) / 2
    for band, B in BD.BANDS.items():
        d = assign.get(band)
        if B["f_lo"] <= c <= B["f_hi"] and d and on(d) and covers(d): return d
    for d in BD.RECEIVERS:
        if on(d) and covers(d): return d
    return None

def iq_request(q, case=None, steady=False, still=None):
    lo, hi = sorted((float(q["lo"]), float(q["hi"])))
    if hi - lo < 0.05: lo, hi = (lo + hi) / 2 - 0.5, (lo + hi) / 2 + 0.5        # a click: 1 MHz around it
    n = min(max(int(q.get("n", 24)), 2), 60); secs = min(max(float(q.get("seconds", 20)), 3), 120)
    msps = min(max(float(q["msps"]), 0.2), 80.0) if q.get("msps") else None
    rec = {}
    if str(q.get("gapfree") or "0").lower() not in ("0", "false"):
        secs = min(max(float(q.get("seconds") or 5), 0.1), 60); rec = dict(gapfree=True, squelch_db=min(max(float(q["squelch_db"]), 0), 40) if q.get("squelch_db") not in (None, "") else 6)
        bits = int(q.get("bits") or 8)
        if bits not in (4, 8): raise ValueError("bits: 4 or 8")
        if bits == 4:
            if (msps or 8) > 8: raise ValueError("4-bit samples go up to 8 million samples a second")
            rec["bits"] = 4
        if still: rec.update(still=True, mhz=round(still, 4))
    c = db_rw()
    try:
        unknowns.ensure(c); c.commit(); c.execute("BEGIN IMMEDIATE")         # held until the request is stored (unknowns.free_id)
        m = dict(c.execute("SELECT key, value FROM meta"))
        cur = json.loads(m["iq_req"]) if m.get("iq_req") else {}
        if cur.get("state") in ("queued", "capturing") and time.time() - cur.get("ts", 0) < 300:
            raise ValueError("an I/Q capture is already running")
        dev = iq_pick_device(still or lo, still or hi, m, ("gapfree4" if rec.get("bits") == 4 else "gapfree") if rec else None)     # a video signal may reach over the end of the receiver's range
        if not dev and still: raise ValueError(f"no switched-on receiver can record video at {still:g} MHz: it takes an ESP32-C5 with the current firmware, which covers 2.4 and 5 GHz")
        if not dev and rec: raise ValueError(f"no switched-on receiver can record {lo:.1f}-{hi:.1f} MHz without gaps; an ESP32-C5 with the current firmware can, at 2.4 and 5 GHz")
        if not dev: raise ValueError(f"no switched-on receiver can tune {lo:.1f}-{hi:.1f} MHz")
        if not still and hi - lo > BD.RECEIVERS[dev]["bw_max"] * 0.85: raise ValueError(f"too wide for one capture with the {BD.RECEIVERS[dev]['name']} (max about {BD.RECEIVERS[dev]['bw_max'] * 0.85:.3g} MHz)")
        req = dict(id=unknowns.free_id(c, IQ_DIR, time.time()), ts=time.time(), lo=round(lo, 4), hi=round(hi, 4), n=n, seconds=secs, device=dev, state="queued", **(dict(msps=msps) if msps else {}), **rec, **(dict(case=case, steady=steady) if case else {}), **({} if q.get("by") == "page" else dict(program=True)))
        c.execute("INSERT OR REPLACE INTO meta VALUES ('iq_req', ?)", (json.dumps(req),)); c.commit()
        return req
    finally:
        c.close()

def video_still(body):
    """Record a quarter second around mhz and try to make a picture of it, if it's analog video (videostill.py)."""
    import videostill
    f = float(body.get("mhz") or 0)
    if not 0 < f < 1e5: raise ValueError("mhz: the middle of the signal")
    return iq_request(dict(lo=f - videostill.HALF_MHZ, hi=f + videostill.HALF_MHZ, gapfree=1, squelch_db=0, seconds=videostill.SECONDS, msps=videostill.RATE, by=body.get("by")), still=f)

def iq_list():
    c = db()
    try: r = c.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone()
    finally: c.close()
    req = json.loads(r[0]) if r else None
    out = []
    if os.path.isdir(IQ_DIR):
        for f in sorted(os.listdir(IQ_DIR), reverse=True):
            if not f.endswith(".json"): continue
            try: j = json.load(open(os.path.join(IQ_DIR, f)))
            except Exception: continue
            out.append({k: j.get(k) for k in ("id", "ts", "lo", "hi", "fc", "fs", "device", "captures", "active_captures", "verdict", "error", "case", "program", "still")})
    return dict(request=req, sessions=out)

def iq_result(i):
    if not i.replace("-", "").isdigit(): raise ValueError("bad id")
    return json.load(open(os.path.join(IQ_DIR, i + ".json")))

def ap_channels_from_survey(seconds=1800):
    """{AP name: {"5g": [primary, width], "2g": [...]}} from beacons heard recently (live, unlike ap_radios.json)."""
    now = time.time(); M = modem_summary(now - seconds, now); out = {}
    for n in M["networks"]:
        if not n.get("ap") or not n.get("width"): continue
        e = out.setdefault(n["ap"], {}); k = "5g" if n["band"] == "5" else "2g"
        if k not in e or (n.get("rssi") or -200) > e[k + "_rssi"]: e[k] = [n["channel"], n["width"]]; e[k + "_rssi"] = n.get("rssi") or -200
    return {a: {k: v for k, v in e.items() if not k.endswith("_rssi")} for a, e in out.items()}

def cross_check_zigbee(dets, t1):
    """802.15.4: a spectral 'Zigbee / Thread?' guess on a channel where the C5's 802.15.4 receiver decoded frames in the
    last 6 h becomes 'radio'; PANs the radio heard with no spectral detection are added as their own entries."""
    try: Z = zigbee_summary(t1 - 6 * 3600, t1)
    except Exception: return dets
    byc = {}
    for n in Z.get("networks", []):
        if n["frames"] >= 2: byc.setdefault(n["channel"], []).append(n)
    listened = {c["channel"]: c for c in Z.get("channels", [])}
    def desc(ns):
        return "; ".join(f"{n['stack']} PAN {n['pan']}: {n['frames']} frames from {n['devices']} address(es), strongest {n['rssi_max']} dBm" for n in ns)
    out, done = [], set()
    for d in dets:
        d = dict(d)
        if d.get("kind") == "zigbee":
            k = int(round((d["center"] - 2405) / 5)) + 11
            if k in byc:
                ns = byc[k]; done.add(k)
                stacks = " + ".join(sorted({n["stack"] for n in ns}))
                import re as _re
                ev = _re.sub(r"; but no 802\.15\.4 frame decoded[^;]*", "", d.get("evidence", ""))   # sparse traffic: the radio outranks a few raw captures
                d.update(confidence="radio", radio=True, label=f"{stacks} ch {k} · PAN {', '.join(n['pan'] for n in ns)}",
                         evidence=ev + f"; confirmed by the 802.15.4 radio: {desc(ns)}")
            elif k in listened and listened[k]["dwell_ms"] >= 10000 and not listened[k]["frames"]:
                L = listened[k]
                d.update(confidence="possible", radio_checked=True, label=f"2 MHz bursts at 802.15.4 ch {k} (not heard by the 802.15.4 radio)",
                         evidence=d.get("evidence", "") + f"; but the 802.15.4 radio listened {L['dwell_ms'] / 1000:.0f} s on ch {k} in the last 6 h "
                         "and decoded no frames: probably not Zigbee / Thread (a spur or another narrowband signal)")
        out.append(d)
    for k, ns in byc.items():
        if k in done: continue
        fc = 2405 + 5 * (k - 11)
        stacks = " + ".join(sorted({n["stack"] for n in ns}))
        out.append(dict(kind="zigbee", label=f"{stacks} ch {k} · PAN {', '.join(n['pan'] for n in ns)}", lo=fc - 1, hi=fc + 1, center=fc,
                        confidence="radio", radio=True, color="#16a34a",
                        evidence=f"decoded by the C5's 802.15.4 receiver in the last 6 h (too sparse for the sweeps to show): {desc(ns)}"))
    return out

def cross_check_radio(dets, band, t0, t1):
    """The modem layer: a detection the chip's own Wi-Fi receiver confirms (beacons from networks operating on that
    channel / width) becomes 'radio', above everything else."""
    M = modem_summary(t0 - 600, t1)
    nets = [n for n in M["networks"] if n["band"] == ("5" if band == "wifi5" else "2.4") and n.get("last", 0) >= t0 - 600]
    if band == "wifi": dets = cross_check_zigbee(dets, t1)
    if not nets: return dets
    out = []
    for d in dets:
        d = dict(d)
        if d.get("kind") == "wifi":
            chs = d.get("channels") or ([d["channel"]] if d.get("channel") else [])
            if band == "wifi5":
                hit = [n for n in nets if n.get("block") and any(n["block"][0] <= c <= n["block"][1] for c in chs)]
            else:
                hit = [n for n in nets if n["channel"] in chs]
            if hit:
                names = sorted({(n["ssid"] or "hidden") for n in hit})
                aps = sorted({n["ap"] for n in hit if n.get("ap")})
                w = max((n.get("width") or 0) for n in hit)
                strong = max(hit, key=lambda n: n.get("rssi") or -200)
                ncl = sum(n.get("clients", 0) for n in hit)
                d.update(confidence="radio", radio=True, networks=names, aps=aps or None,
                         evidence=d.get("evidence", "") + f"; confirmed by the radio: beacons from {len(hit)} network(s) ({', '.join(names)})"
                         + (f" on {', '.join(aps)}" if aps else "") + f", operating at {w} MHz, strongest {strong.get('rssi')} dBm, {ncl} client(s) seen")
                if aps and not any(a in d["label"] for a in aps): d["label"] += f" · {', '.join(aps)}"
                if band == "wifi5" and w and d.get("width") and w > d["width"]:
                    import re as _re
                    d["label"] = _re.sub(r"· (\d+) MHz", f"· {w} MHz", d["label"], count=1)
        out.append(d)
    return out

_EV5 = {"t": 0, "key": None, "v": None}
def decode_evidence5(t0, t1):
    """Per 5 GHz channel: decoded packet headers, formats, the widths they announce, and BSS colours."""
    key = (int(t0 // 30), int(t1 // 30))
    if _EV5["key"] == key and time.time() - _EV5["t"] < 30: return _EV5["v"]
    c = db()
    try: rows = c.execute("SELECT freq, result FROM rawcap WHERE kind = 'wifi5' AND ts >= ? AND ts <= ?", (t0, t1)).fetchall()
    except sqlite3.OperationalError: rows = []
    finally: c.close()
    ch = {}
    for freq, res in rows:
        try: r = json.loads(res)
        except Exception: continue
        c5 = int(round((freq - 5000) / 5))
        e = ch.setdefault(c5, dict(n=0, tries=0, fmt={}, widths={}, colors=set()))
        e["tries"] += 1
        for p in r.get("wifi_packets", []):
            e["n"] += 1
            f = {"HE": "11ax", "HE?": "11ax", "VHT": "11ac", "VHT?": "11ac", "HT": "11n", "HT?": "11n"}.get(p.get("format"), "11a")
            e["fmt"][f] = e["fmt"].get(f, 0) + 1
            w = (p.get("he") or {}).get("bw") or (p.get("vht") or {}).get("cbw") or (p.get("ht") or {}).get("cbw")
            if w: e["widths"][w] = e["widths"].get(w, 0) + 1
            if p.get("he"): e["colors"].add(p["he"]["bss_color"])
    _EV5.update(t=time.time(), key=key, v=ch)
    return ch

def cross_check5(dets, t0, t1):
    ev = decode_evidence5(t0, t1); out = []
    for d in dets:
        d = dict(d)
        if d.get("kind") == "wifi" and "not seen" not in d.get("label", ""):
            chs = d.get("channels") or ([d["channel"]] if d.get("channel") else [])
            hit = [ev[c] for c in chs if c in ev and ev[c]["n"]]
            if hit:
                n = sum(e["n"] for e in hit); fm = {}; wd = {}; col = set()
                for e in hit:
                    for k, v in e["fmt"].items(): fm[k] = fm.get(k, 0) + v
                    for k, v in e["widths"].items(): wd[k] = wd.get(k, 0) + v
                    col |= e["colors"]
                mix = ", ".join(f"{k} {v}" for k, v in sorted(fm.items(), key=lambda x: -x[1]))
                ann = max(wd) if wd else None          # widest announced: an 80 MHz BSS still sends many 20 MHz packets
                txt = f"; confirmed: {n} packet header(s) decoded here ({mix})"
                if ann: txt += f", announcing up to {ann} MHz" + (" — matches" if ann == d.get("width") else f" (the spectrum alone suggested {d.get('width')} MHz)")
                if ann and d.get("width") and ann > d["width"]:
                    import re as _re
                    d["label"] = _re.sub(r"· (\d+) MHz", f"· {ann} MHz (from packet headers)", d["label"], count=1)
                if col: txt += f", 11ax BSS colour {', '.join('#' + str(c) for c in sorted(col))}"
                d.update(confidence="high", evidence=d.get("evidence", "") + txt, decoded=True, announced_width=ann)
        out.append(d)
    return out

def cross_check(dets, t0, t1):
    """Upgrade spectral guesses that the decoders confirmed; flag the ones repeated captures never confirmed."""
    import re
    ev = decode_evidence(t0, t1)
    out = []
    for d in dets:
        d = dict(d)
        if d.get("kind") == "zigbee":
            m = re.search(r"ch (\d+)", d.get("label", "")); k = int(m.group(1)) if m else None
            fc = 2405 + 5 * (k - 11) if k else d.get("center")
            cov = sum(1 for lo in ev["los"] if abs(lo - fc) <= 6.5)
            z = ev["zigbee"].get(k)
            if z:
                d.update(confidence="high", label=f"{z['stack'] or 'Zigbee / Thread'} ch {k} · decoded",
                         evidence=d.get("evidence", "") + f"; confirmed: {z['n']} 802.15.4 frame(s) with a valid checksum"
                         + (f", network (PAN) {', '.join(sorted(z['pans']))}" if z["pans"] else ""), decoded=True)
            elif cov >= 6:
                d.update(confidence="possible", label=f"2 MHz bursts at 802.15.4 ch {k} (unconfirmed)",
                         evidence=d.get("evidence", "") + f"; but no 802.15.4 frame decoded in {cov} raw captures covering this channel, "
                         "so these are more likely Bluetooth hops or Wi-Fi edges", decoded=False)
        elif d.get("kind") == "wifi":
            m = re.search(r"Wi-Fi ch (\d+)", d.get("label", ""))
            if m and int(m.group(1)) in ev["wifi"]:
                w = ev["wifi"][int(m.group(1))]
                mix = ", ".join(f"{k} {v}" for k, v in sorted(w["fmt"].items(), key=lambda x: -x[1]))
                d.update(confidence="high", evidence=d.get("evidence", "") + f"; confirmed: {w['n']} packet header(s) decoded on this channel ({mix})", decoded=True)
        out.append(d)
    return out

def rawcap_summary(t0, t1):
    import ble_scan
    seconds = t1 - t0
    c = db()
    try:
        try:
            rows = c.execute("SELECT ts, kind, target, freq, result FROM rawcap WHERE ts >= ? AND ts <= ? ORDER BY ts", (t0, t1)).fetchall()
            names = {r[0]: (r[1], r[2], r[3]) for r in c.execute("SELECT addr, name, vendor, kind FROM ble_dev WHERE last_seen >= ?", (t0 - 3600,))}
        except sqlite3.OperationalError:
            return dict(ofdm={}, ble={}, packets=[])
    finally:
        c.close()
    ofdm, ble, pk = {}, {}, []
    for ts, kind, tgt, freq, res in rows:
        r = json.loads(res)
        if kind in ("iot", "dect", "cell", "wifi5"): continue
        if kind in ("ofdm", "wifi"):
            o = ofdm.setdefault(str(tgt), dict(channel=tgt, attempts=0, with_packets=0, ofdm=0, ax=0, last_ofdm=None, best_cp=0, on_channel=0, seen={}))
            for sc in r.get("seen_channels", []):
                o["seen"][str(sc)] = o["seen"].get(str(sc), 0) + 1
                if sc == tgt: o["on_channel"] += 1
            o["attempts"] += 1
            if r.get("bursts"): o["with_packets"] += 1
            if r.get("verdict") == "OFDM confirmed": o["ofdm"] += 1; o["last_ofdm"] = ts
            if r.get("ofdm_ax"): o["ax"] += 1
            o["best_cp"] = max(o["best_cp"], r.get("best_cp_metric", 0) or 0)
        else:
            b = ble.setdefault(str(tgt), dict(channel=tgt, attempts=0, packets=0, last=None))
            b["attempts"] += 1
            for p in r.get("packets", []):
                b["packets"] += 1; b["last"] = ts
                ad = ble_scan.parse_ad(bytes.fromhex(p["adv_data"]))
                nm = names.get(p["adv_addr"])
                pk.append(dict(ts=ts, ch=tgt, pdu=p["pdu"], addr=p["adv_addr"], level_db=p.get("level_db"),
                               name=ad["name"] or (nm[0] if nm else None), vendor=ad["vendor"] or (nm[1] if nm else None),
                               kind=ad["kind"] or (nm[2] if nm else None), also_seen_by_scanner=bool(nm)))
    for o in ofdm.values():
        others = sorted((int(k) for k in o["seen"] if int(k) != o["channel"]))
        if o["on_channel"]:
            o["verdict"] = "OFDM confirmed on this channel"
        elif o["ofdm"] and others:
            o["verdict"] = "OFDM seen, but centred on ch " + "/".join(map(str, others)) + " (overlap)"
        elif o["ofdm"]:
            o["verdict"] = "OFDM confirmed"
        else:
            o["verdict"] = "packets, none OFDM yet" if o["with_packets"] else "no packets caught yet"
    dec = decoded_summary(rows)
    try: dec["devices"] = {b: decoded_devices(b, t0, t1) for b in BD.BAND_ORDER if b not in BUILTIN_BANDS}
    except Exception: dec["devices"] = {}
    return dict(ofdm=ofdm, ble=ble, packets=pk[-40:][::-1], window_s=seconds, decoded=dec)

_TL_CACHE = {}          # (band, chunk_len, chunk_start) -> detections   (past chunks never change)
def classify_timeline(band, t0, t1):
    """Run the classifier over consecutive chunks and merge repeated detections into time spans (boxes)."""
    now = time.time(); seconds = t1 - t0
    chunk = max(120, int(seconds / 30) // 60 * 60)
    start = int(t0 // chunk * chunk); stop = t1
    c = db()
    try:
        m = dict(c.execute("SELECT key, value FROM meta"))
        bands = dict(json.loads(m.get("bands", "{}")), **BD.bands_meta())   # live table: includes custom ranges
        if band == "focus":
            if not m.get("focus_grid"): return dict(band=band, boxes=[])
            gr = json.loads(m["focus_grid"]); f_lo, step = gr["f_lo"], gr["step"]
        elif band in bands:
            f_lo, step = bands[band]["f_lo"], bands[band]["step"]
        else:
            return dict(band=band, boxes=[])
        need = [cs for cs in range(start, int(stop), chunk) if (band, chunk, cs, f_lo, step) not in _TL_CACHE or cs + chunk > now - 5]
        rows = band_rows_thin(c, band, "mean, max", need, chunk, 120) if need else []
    finally:
        c.close()
    if rows:
        ts = np.array([r[0] for r in rows])
        M = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in rows])
        X = np.stack([np.frombuffer(r[2], np.float16).astype(np.float32) for r in rows])
    cctx = None
    for cs in need:
        sel = (ts >= cs) & (ts < cs + chunk) if rows else np.zeros(0, bool)
        if sel.sum() >= 3:
            idx = np.where(sel)[0]                         # already thinned to <= 120 per chunk by band_rows_thin
            aps = None
            if band == "wifi5":
                try: aps = ap_channels_from_survey() or None
                except Exception: aps = None
            if cctx is None: cctx = classify_context(m, band)
            r = clf.classify(M[idx], X[idx], f_lo, step, ts[idx], band, aps=aps, **cctx)
            dets = r["detections"]
        else:
            dets = []
        _TL_CACHE[(band, chunk, cs, f_lo, step)] = dets
    # merge the same signal in consecutive chunks into one box
    rank = {"high": 0, "likely": 1, "possible": 2}
    boxes, open_ = [], {}
    for cs in range(start, int(stop), chunk):
        for d in _TL_CACHE.get((band, chunk, cs, f_lo, step), []):
            if d["kind"] == "spur": continue
            # a measured centre wobbles by a bin, and the name with it (FM station 90.8, 90.9, 91.0): the same name but for
            # its numbers, on mostly the same frequencies, is the same signal
            # (not on the Wi-Fi, DECT and cell bands: overlapping channels there are different signals)
            name = d["label"] if band in BUILTIN_BANDS else re.sub(r"\d+(\.\d+)?", "#", d["label"])
            same = lambda b: min(b["hi"], d["hi"]) - max(b["lo"], d["lo"]) >= 0.5 * max(b["hi"] - b["lo"], d["hi"] - d["lo"], step) or \
                b["label"] == d["label"] and (round(b["lo"]), round(b["hi"])) == (round(d["lo"]), round(d["hi"]))
            b = next((b for b in open_.get((d["kind"], name), ()) if cs - 1 <= b["t1"] < cs + chunk and same(b)), None)
            if b:
                b["t1"] = cs + chunk; b["chunks"] += 1; b["evidence"] = d["evidence"]; b["seen"].append(d)
                if rank.get(d["confidence"], 3) < rank.get(b["confidence"], 3): b["confidence"] = d["confidence"]
            else:
                b = dict(d, t0=cs, t1=cs + chunk, chunks=1, seen=[d]); boxes.append(b)
                open_[(d["kind"], name)] = [o for o in open_.get((d["kind"], name), ()) if o["t1"] >= cs - 1] + [b]
    for b in boxes:                                          # named and placed as it was measured most often
        L = b.pop("seen"); best = collections.Counter(d["label"] for d in L).most_common(1)[0][0]; d = next(d for d in L if d["label"] == best)
        b.update({k: d[k] for k in ("label", "lo", "hi", "center", "media", "channel") if k in d})
    for b in boxes:
        b["t0"] = max(b["t0"], t0); b["t1"] = min(b["t1"], t1, now)
        b["wide"] = b["hi"] - b["lo"] > 60                                    # band-wide labels: list only, no box
    boxes = [b for b in boxes if b["t1"] > b["t0"]]
    # trim cache to chunks still inside a 14-day window
    if len(_TL_CACHE) > 20000:
        for k in sorted(_TL_CACHE, key=lambda k: k[2])[:5000]: _TL_CACHE.pop(k, None)
    if band == "wifi":
        try: boxes = cross_check(boxes, t0, t1)
        except Exception: pass
    if band == "wifi5":
        try: boxes = cross_check5(boxes, t0, t1)
        except Exception: pass
    if band in ("wifi", "wifi5"):
        try: boxes = cross_check_radio(boxes, band, t0, t1)
        except Exception: pass
    if band not in BUILTIN_BANDS and band != "focus" and band not in SURVEYS:
        try: boxes = name_boxes(boxes, band, t0, t1)
        except Exception as e: print(f"web: naming signals in {band}: {e!r}", flush=True)
    annotate_cases(boxes)
    if band in SURVEYS:                       # the survey also lists what the bands inside its range found
        for k, B in survey_parts(band, m):
            try: sub = classify_timeline(k, t0, t1)["boxes"]
            except Exception: continue
            boxes += [dict(b, src_band=k) for b in sub if B["f_lo"] <= b["center"] <= B["f_hi"]]
    return dict(band=band, chunk_s=chunk, t0=t0, t1=t1, boxes=boxes)


SURVEYS = ("survey", "hfsurvey")


def survey_parts(band, m=None):
    """The bands swept inside a survey's range (currently assigned to a receiver): their sweeps and detections are
    shown in the survey's waterfall and list too, at their own (finer, more frequent) sweeps."""
    S = BD.BANDS.get(band)
    if not S: return []
    if m is None:
        c = db()
        try: m = dict(c.execute("SELECT key, value FROM meta"))
        finally: c.close()
    on = BD.read_assign(m)
    return [(k, B) for k, B in BD.BANDS.items() if k not in SURVEYS and on.get(k) and B["f_lo"] < S["f_hi"] and B["f_hi"] > S["f_lo"]]

def quiet_end():
    now = time.time()
    c = db_rw()
    try:
        c.execute("UPDATE quiet SET end = ? WHERE end > ? AND start <= ?", (now, now, now)); c.commit()
    finally:
        c.close()
    subprocess.Popen(["sudo", "-n", RADIO, "end"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return dict(ok=True, end=now)

def quiet_list(seconds):
    c = db_rw()
    try:
        t0 = time.time() - seconds
        rows = c.execute("SELECT start, end FROM quiet WHERE end >= ? ORDER BY start", (t0,)).fetchall()
    finally:
        c.close()
    return dict(periods=[[a, b] for a, b in rows])

def db():
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    return c

def dbq(sql, args=()):
    """One read-only query on a connection that is closed straight after."""
    c = db()
    try: return c.execute(sql, args).fetchall()
    finally: c.close()

_THR = {"t": 0, "v": None}
def throttled():
    """Pi power flags from the firmware (cached 30 s): bit 0 undervoltage now, bit 16 since boot."""
    if time.time() - _THR["t"] > 30:
        _THR["t"] = time.time()
        try:
            out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
            _THR["v"] = int(out.strip().split("=")[1], 16)
        except Exception:
            _THR["v"] = None
    v = _THR["v"]
    return None if v is None else dict(raw=hex(v), undervolt_now=bool(v & 1), throttled_now=bool(v & 4),
                                       undervolt_since_boot=bool(v & 0x10000))


# ---- hardware inventory: everything the scanner depends on, with status and settings ----
def _sh(args, timeout=4):
    try: return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception: return ""
def _read(path, default=None):
    try:
        with open(path) as f: return f.read().strip()
    except Exception: return default
def _services(*names):
    out = _sh(["systemctl", "is-active", *names]).split()
    return dict(zip(names, out + ["unknown"] * (len(names) - len(out))))
def _rfkill(kind):
    for d in (os.listdir("/sys/class/rfkill") if os.path.isdir("/sys/class/rfkill") else []):
        if _read(f"/sys/class/rfkill/{d}/type") == kind:
            return dict(soft=_read(f"/sys/class/rfkill/{d}/soft") == "1", hard=_read(f"/sys/class/rfkill/{d}/hard") == "1")
    return None
def _usb():
    devs = []
    for ln in _sh(["lsusb"]).splitlines():
        p = ln.split(" ID ", 1)
        if len(p) == 2: devs.append((p[1][:9].lower(), p[1][10:].strip()))
    return devs
USB_KNOWN = {"cace:0102": "AirPcap (ZD1211B, 802.11b/g)",
             "0424:9514": None, "0424:ec00": None, "1d6b:0002": None, "1d6b:0001": None, "1d6b:0003": None}   # None = Pi's own hub / Ethernet

def _load_rx(m):
    """Refresh bands.RECEIVERS from what the supervisor has seen."""
    BD.load_receivers(m)
    try: return json.loads(m.get("rx_inventory") or "{}") or {}
    except Exception: return {}

def supervisor_alive(m):
    try: return time.time() - (json.loads(m.get("rxd") or "{}").get("ts") or 0) < 30
    except Exception: return False

def rx_status(m, dev, last_ts=None):
    """A receiver's status as its worker recorded it, judged against the clock: stalled, stopped, disabled."""
    st = json.loads(m.get(BD.meta_keys(dev)[0]) or "null") or {}
    now = time.time()
    if st.get("last_ok"): last_ts = st["last_ok"]
    try: en = json.loads(m.get("rx_enabled") or "{}")
    except Exception: en = {}
    if en.get(dev, True) is False:
        st.update(state="disabled", disabled=True)
    elif not supervisor_alive(m) and st.get("state") not in ("disconnected", None):
        st.update(state="stopped", svc="supervisor not running")
    elif st.get("state") in ("idle", "disconnected"):
        pass
    elif st.get("state") in (None, "ok", "starting") and st and (not last_ts or now - last_ts > 90):
        st.update(state="stalled", since=last_ts or st.get("since"))
    if st.get("state") == "starting" and now - st.get("since", now) < 90: st["state"] = "ok"
    st["power"] = throttled()
    return st

def sdr_status(m, last_ts, key="sdr"):
    """The two original receivers' status under their old names (the touchscreen and page banner read these)."""
    return rx_status(m, "sdr24" if key == "sdr" else "sdr5", last_ts)

def rx_cmd(target, action, args=None):
    """Queue a hardware job for the supervisor (rxd.py)."""
    c = db_rw()
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS rx_cmd (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, target TEXT, action TEXT, args TEXT,
                     state TEXT DEFAULT 'queued', result TEXT, done_ts REAL)""")
        cur = c.execute("INSERT INTO rx_cmd (ts, target, action, args, state) VALUES (?,?,?,?, 'queued')", (time.time(), target, action, json.dumps(args or {})))
        c.commit()
        return cur.lastrowid
    finally:
        c.close()

def rx_cmd_wait(cid, timeout=2.0):
    """Short wait for quick commands (restart, ignore) so the reply can say whether it worked."""
    end = time.time() + timeout
    while time.time() < end:
        r = (dbq("SELECT state, result FROM rx_cmd WHERE id = ?", (cid,)) or [None])[0]
        if r and r[0] != "queued": return dict(state=r[0], result=json.loads(r[1]) if r[1] else None)
        time.sleep(0.2)
    return dict(state="queued")

def sdr_recover():
    """Power-cycle the Pi's USB sockets (through the supervisor)."""
    cid = rx_cmd("host", "power_cycle"); r = rx_cmd_wait(cid, 30)
    res = r.get("result") or {}
    return dict(ok=bool(res.get("ok")), msg=res.get("msg"), state=r["state"])

def fmt_dur(s):
    s = float(s or 0)
    return f"{s:.0f} s" if s < 120 else f"{s / 60:.0f} min" if s < 7200 else f"{s / 3600:.1f} h"

def _ago(t, now):
    return "never" if not t else f"{now - t:.0f} s ago" if now - t < 120 else f"{(now - t) / 60:.0f} min ago" if now - t < 7200 else f"{(now - t) / 3600:.1f} h ago"

_HW = {"t": 0, "v": None}
def fmt_ranges(rr, short=False):
    """[(1850, 2850)] -> '1850–2850 MHz'; short=True gives GHz when the whole range is above 1 GHz ('1.85–2.85 GHz')."""
    rr = [tuple(r) for r in rr or []]
    if not rr: return ""
    if short and all(a >= 1000 for a, _ in rr):
        return " + ".join(f"{a / 1000:g}–{b / 1000:g}" for a, b in rr) + " GHz"
    return (" + " if short else " and ").join(f"{a:g}–{b:g}" for a, b in rr) + " MHz"


def band_coverage(dev):
    """The bands a receiver can sweep, with the part it hears when only part: '2.4 GHz, 5 GHz, n41 (2496–2650 MHz only)'."""
    out = []
    for b in BD.BAND_ORDER:
        s = BD.support(dev, b)
        if s == "no": continue
        B = BD.BANDS[b]; name = B["short"] + (" MHz" if B["short"].isdigit() else "")
        if s == "partial":
            parts = [f"{max(lo, B['f_lo']):.0f}–{min(hi, B['f_hi']):.0f}" for lo, hi in BD.RECEIVERS[dev]["rx"] if min(hi, B["f_hi"]) > max(lo, B["f_lo"])]
            out.append(f"{name} ({', '.join(parts)} MHz only)")
        else: out.append(name)
    if len(out) > 12:                                                    # a wide-range receiver: summarise by group
        groups = {}
        for b in BD.BAND_ORDER:
            if BD.support(dev, b) != "no": groups[BD.BANDS[b].get("group") or "Other"] = groups.get(BD.BANDS[b].get("group") or "Other", 0) + 1
        return f"{len(out)} bands: " + ", ".join(f"{g} ({n})" for g, n in sorted(groups.items(), key=lambda kv: BD.GROUP_ORDER.index(kv[0]) if kv[0] in BD.GROUP_ORDER else 99))
    return ", ".join(out) or "none of the configured bands (focus mode only)"


def hw_status(force=False):
    if not force and time.time() - _HW["t"] < 3: return _HW["v"]
    now = time.time(); c = db()
    try:
        m = dict(c.execute("SELECT key, value FROM meta"))
        try:
            ble_last = c.execute("SELECT ts, reports, devices FROM ble_stats ORDER BY ts DESC LIMIT 1").fetchone()
            ble_n = c.execute("SELECT count(*) FROM ble_dev WHERE last_seen > ?", (now - 300,)).fetchone()[0]
        except Exception: ble_last, ble_n = None, 0
        quiet = c.execute("SELECT max(end) FROM quiet").fetchone()[0] if c.execute("SELECT name FROM sqlite_master WHERE name='quiet'").fetchone() else None
    finally:
        c.close()
    inv = _load_rx(m)
    svc = _services("airscan-rx", "airscan-web", "airscan-tft", "airscan-ble")
    usb = _usb(); ago = lambda t: _ago(t, now)
    out = []
    assign = BD.read_assign(m)
    try: ids = json.loads(m.get("rx_ids") or "{}")
    except Exception: ids = {}
    try: job = json.loads(m.get("rx_job") or "null") or {}
    except Exception: job = {}
    if job.get("finished") and now - job["finished"] > 120: job = {}
    ignored = set(json.loads(m.get("rx_ignored") or "[]"))
    alive = supervisor_alive(m)
    claimed = set()

    def band_pills(dev):
        """Pill buttons for the bands this receiver can sweep; unsupported ones greyed out, and bands no plugged-in receiver
        can hear are left out entirely."""
        out_ = []
        for b in BD.BAND_ORDER:
            if not any(BD.support(d, b) != "no" for d in BD.RECEIVERS): continue
            sup = BD.support(dev, b); owner = assign.get(b); B = BD.BANDS[b]
            if sup == "no" and not B.get("auto", True): continue        # the catalogue only lists what this receiver hears
            out_.append(dict(id=b, label=B["short"], on=owner == dev, supported=sup, range=f"{B['f_lo']:g}–{B['f_hi']:g} MHz",
                             group=B.get("group") or "Other", region=B.get("region"), about=B.get("about", ""), title=B["label"],
                             every_s=B.get("every_s"),
                             note=BD.support_note(dev, b) or (f"now swept by the {BD.RECEIVERS[owner]['name']}" if owner and owner != dev else "")))
        gi = lambda g: BD.GROUP_ORDER.index(g) if g in BD.GROUP_ORDER else len(BD.GROUP_ORDER)
        out_.sort(key=lambda o: gi(o["group"]))                       # stable: band order within each group
        return dict(key="bands", label="Bands to scan", type="pills", value=[b for b in BD.BAND_ORDER if assign.get(b) == dev], options=out_,
                    help="Tap to give a band to this receiver (it moves from the other one). Greyed-out bands are outside what this receiver can hear. "
                         "Each band adds tunings to the receiver's cycle, so pick the ones you want to follow; the survey runs every 10 minutes.")

    def bands_line(dev):
        bs = [BD.BANDS[b]["short"] for b in BD.BAND_ORDER if assign.get(b) == dev]
        return ", ".join(bs) if bs else "none (idle)"

    def job_for(uid, rid):
        return dict(state={"running": job.get("action") if job.get("action") in ("identify", "flash") else "busy"}.get(job.get("state"), job.get("state")),
                    pct=job.get("pct"), msg=job.get("msg"), log=(job.get("log") or [])[-6:]) if job and job.get("uid") == uid else None

    # receivers: every id the supervisor has given out, plus the two originals
    devs = inv.get("devices", [])
    by_id = {d["id"]: d for d in devs if d.get("id")}
    rids = list(dict.fromkeys([*BD.BUILTIN_RX, *ids.values(), *by_id]))
    for rid in rids:
        d = by_id.get(rid); R = BD.RECEIVERS.get(rid, {})
        st = rx_status(m, rid); s = st.get("state")
        if d is None and rid in BD.BUILTIN_RX and not st and rid not in assign.values(): continue
        cand = (d or {}).get("cand") or {}
        uid = (d or {}).get("uid") or next((u for u, i in ids.items() if i == rid), None)
        if cand.get("usb"): claimed.add(cand["usb"])
        cfgv = json.loads(m.get(BD.meta_keys(rid)[1]) or "{}")
        schema = (d or {}).get("settings") or st.get("settings") or []
        present = d is not None
        if s == "disabled": state, summ = "off", "disabled · tap to turn on"
        elif not present: state, summ = ("bad" if assign and rid in assign.values() else "absent"), "unplugged / not connected"
        elif not alive: state, summ = "off", "receiver supervisor (airscan-rx) not running"
        else:
            state = {"ok": "ok", "error": "warn", "stalled": "bad", "disconnected": "bad", "idle": "off", "stopped": "off", "listening": "ok"}.get(s, "warn")
            summ = {"ok": "receiving · " + bands_line(rid), "error": "not answering", "stalled": "no new sweeps", "idle": "idle · no bands assigned",
                    "disconnected": "dropped off USB", "stopped": "worker stopped", "listening": (st.get("doing") or "listening") + " · sweeps paused"}.get(s, s or "starting")
        details = [x for x in (st.get("details") or cand.get("details") or []) if x[0] != "Receives"]   # replaced by the two rows below
        if R.get("rx"): details[:0] = [["Can scan", fmt_ranges(R["rx"])], ["Bands it can sweep", band_coverage(rid)]]
        details += [["Scanning", bands_line(rid)], ["Last sweep", ago(st.get("last_ok"))]]
        ls = {k.split(":", 1)[1]: v for k, v in (json.loads(m.get("listen_stats") or "{}")).items() if k.split(":", 1)[0] == rid}
        if ls:
            details.append(["Decoder listening", " · ".join(
                f"{BD.BANDS.get(b, {}).get('short', b)} {fmt_dur(v['secs'])}, {v['decodes']} decoded" + (f" (last {ago(v['last_decode'])})" if v.get("last_decode") else "")
                for b, v in sorted(ls.items())) + f" · counting since {ago(min(v['since'] for v in ls.values()))}"])
        if d: details.append(["Worker", (f"running (pid {d['pid']})" if d.get("running") else "not running") +
                              (f" · restarted {d['restarts']}×" if d.get("restarts") else "")])
        fw = (d or {}).get("firmware") or {}
        if fw.get("managed"): details.append(["Firmware image", fw.get("available") or "none for this chip"])
        if st.get("err") and s != "ok": details.append(["Last error", st["err"]])
        if not present: details = [["Status", "Not plugged in. Plug it in and it starts on its own."]] + details[:2 if R.get("rx") else 0] + [["Last sweep", ago(st.get("last_ok"))]]
        config = [dict(key="enabled", label="Receiver", type="toggle", value=s != "disabled",
                       help="Off: not used, no 'offline' warnings, and the scanner never power-cycles USB for it. Its bands stay assigned for when it's back."),
                  band_pills(rid),
                  dict(key="antenna", label="Antenna", type="select", value=antenna_of(m, rid), options=antennas.options(),
                       help="Which antenna is connected. The band dialog and the antenna dialog then show how well it suits each band "
                            "(and, for a telescopic dipole, how long to set the arms).")] if rid in BD.RECEIVERS else []
        for f in schema:
            v = cfgv.get(f["key"], f.get("default"))
            if f["key"] == "gain" and st.get("gain") is not None: v = st["gain"]
            fx = {k: f[k] for k in ("key", "label", "type", "min", "max", "step", "help", "options") if k in f}
            if f["key"] == "gain" and st.get("gain_max") is not None: fx["max"] = st["gain_max"]
            config.append(dict(fx, value=v))
        acts = [a for a in (d or {}).get("actions", [])]
        if present: acts.append(dict(id="restart", label="Restart its scanner"))
        if present and cand.get("driver") != "sim": acts.append(dict(id="recover", label="Power-cycle USB", confirm="Cut power to all the Pi's USB sockets for 3 s? Every USB device drops off briefly."))
        out.append(dict(id=rid, name=R.get("name") or cand.get("label") or rid, receiver=True,
                        title=f"{R.get('name') or cand.get('label') or rid} · " + (", ".join(f"{a:g}–{b:g}" for a, b in R.get("rx", [])) + " MHz" if R.get("rx") else "") +
                              (f" ({(d or {}).get('title')})" if d else ""),
                        ranges=[list(r) for r in R.get("rx", [])], range_label=fmt_ranges(R.get("rx"), short=True),
                        state=state, enabled=s != "disabled", summary=summ, details=details, config=config, actions=acts,
                        job=job_for(uid, rid) if uid else None, uid=uid))
    # devices the drivers found that aren't receivers (yet): new boards to identify or flash, dongles missing a library...
    for d in devs:
        if d.get("id"): continue
        cand = d["cand"]; uid = d["uid"]
        if cand.get("usb"): claimed.add(cand["usb"])
        st = {"ready": "ok", "busy": "warn", "unidentified": "warn", "needs_firmware": "warn", "error": "bad", "unsupported": "off"}.get(cand["state"], "warn")
        acts = list(d.get("actions") or [])
        acts.append(dict(id="ignore", label="Ignore this device") if uid not in ignored else dict(id="unignore", label="Stop ignoring"))
        jb = job_for(uid, None)
        out.append(dict(id=uid, name=cand["label"] if cand["state"] != "unidentified" else f"New {d['title']}?", candidate=True,
                        title=f"{cand['label']} on {cand['address']}", state="warn" if jb and jb.get("state") in ("identify", "flash") else st,
                        summary=(f"flashing {jb.get('pct') or 0}%" if jb.get("state") == "flash" else "identifying…") if jb and jb.get("state") in ("identify", "flash") else cand["summary"],
                        details=cand["details"], config=[], actions=[] if jb and jb.get("state") in ("identify", "flash") else acts, port=cand["address"],
                        prompt=cand["state"] in ("unidentified", "needs_firmware", "error") and uid not in ignored and not d.get("locked"),
                        job=jb))
    if not alive:
        out.insert(0, dict(id="rxd", name="Receivers", title="Receiver supervisor (airscan-rx)", state="bad", summary="not running · no receivers are scanning",
                           details=[["Service", svc.get("airscan-rx", "unknown")], ["Fix", "sudo systemctl restart airscan-rx; journalctl -u airscan-rx"]],
                           config=[], actions=[]))
    # Bluetooth
    rk = _rfkill("bluetooth"); hci = os.path.isdir("/sys/class/bluetooth/hci0"); bsvc = svc["airscan-ble"]
    fresh = ble_last and now - ble_last[0] < 180
    bst = "off" if (rk and rk["soft"]) else "absent" if not hci else "ok" if (bsvc == "active" and fresh) else "warn" if bsvc == "active" else "off"
    out.append(dict(id="ble", name="Bluetooth", title="Bluetooth · Pi built-in (passive scan)", state=bst,
        summary={"ok": f"{ble_n} devices heard (5 min)", "off": "radio off (quiet)" if rk and rk["soft"] else "scan stopped", "warn": "scan running, nothing heard yet", "absent": "no adapter"}[bst],
        details=[["Adapter", "hci0" if hci else "missing"], ["Radio", "blocked (quiet mode)" if rk and rk["soft"] else "on"], ["Scan service", bsvc],
                 ["Last report", ago(ble_last[0] if ble_last else None)], ["Devices heard (5 min)", str(ble_n)]],
        config=[dict(key="scan", label="Passive BLE scan", type="toggle", value=bsvc == "active",
                     help="Listen-only scan feeding 'Bluetooth devices nearby'. Never transmits.")],
        actions=[dict(id="restart", label="Restart scan")]))
    # Pi Wi-Fi
    pl = json.loads(m.get("pi_link_now") or "null") or {}; rkw = _rfkill("wlan"); qon = quiet and quiet > now
    wst = "off" if (qon or (rkw and rkw["soft"])) else "ok" if pl.get("state") == "connected" else "warn"
    out.append(dict(id="wifi", name="Pi Wi-Fi", title="Pi Wi-Fi · wlan0 (the scanner's own link)", state=wst,
        summary=("off until " + time.strftime("%H:%M", time.localtime(quiet))) if qon else (f"ch {pl.get('channel')} · {pl.get('ap') or pl.get('bssid') or ''}" if pl.get("state") == "connected" else pl.get("state", "unknown")),
        details=[["AP", ap_name(pl.get("bssid")) or pl.get("ap") or "–"], ["BSSID", pl.get("bssid") or "–"], ["Channel", f"{pl.get('channel')} ({pl.get('freq')} MHz)" if pl.get("channel") else "–"],
                 ["Signal", f"{pl['signal']:.0f} dBm" if pl.get("signal") is not None else "–"], ["Power save", "off (netplan)"],
                 ["Note", "Its own transmissions show on its channel. Use 'Quiet Pi radio' for clean captures."]],
        config=[], actions=[dict(id="quiet15", label="Quiet radio 15 min")] if not qon else [dict(id="radio_on", label="Radio on now")]))
    # Touchscreen
    import screenctl
    fb = screenctl.find_fb(); touch = "stmpe" in (_read("/proc/bus/input/devices", "") or "")
    lit = screenctl.screen_on(); bl_off = lit is False
    tst = "absent" if not fb else "ok" if svc["airscan-tft"] == "active" else "warn"
    if not os.path.exists(os.path.join(os.path.dirname(DB_PATH), "no-tft")) or fb: out.append(dict(id="tft", name="Touchscreen", title="PiTFT 3.5\" touchscreen", state=tst,
        summary={"ok": "screen off" if bl_off else "running", "warn": "app " + svc["airscan-tft"], "absent": "display not found"}[tst],
        details=[["Display", f"{fb['dev']} ({fb['name']}) {fb['size']}" if fb else "missing"], ["Touch", "stmpe-ts" if touch else "not found"],
                 ["Backlight", "off" if bl_off else "on" if lit else "–"], ["App service", svc["airscan-tft"]]],
        config=[], actions=[dict(id="restart", label="Restart app"), dict(id="backlight", label="Turn screen on" if bl_off else "Turn screen off")]))
    # Power
    P = throttled() or {}
    pst = "bad" if P.get("undervolt_now") else "warn" if P.get("undervolt_since_boot") else "ok" if P else "warn"
    out.append(dict(id="power", name="Power", title="Pi power supply", state=pst,
        summary="undervoltage now" if P.get("undervolt_now") else "undervoltage earlier" if P.get("undervolt_since_boot") else "ok",
        details=[["Undervoltage now", "yes" if P.get("undervolt_now") else "no"], ["Throttled now", "yes" if P.get("throttled_now") else "no"],
                 ["Since boot", "undervoltage seen" if P.get("undervolt_since_boot") else "clean"], ["Raw flags", P.get("raw", "?")],
                 ["Advice", "Use the official supply (5.1 V, 2.5 A for a Pi 3; 5 V, 5 A for a Pi 5) and a short, thick cable. Undervoltage can make USB devices drop off."]],
        config=[], actions=[]))
    # AirPcap + anything else on USB
    if any(u[0] == "cace:0102" for u in usb):
        out.append(dict(id="airpcap", name="AirPcap", title="AirPcap · 802.11b/g USB adapter", state="off", summary="plugged in · not used",
                        details=[["Chip", "ZD1211B + AL2230 (b/g only, no I/Q)"], ["Status", "Parked. Possible future use: beacon/SSID inventory per channel."]], config=[], actions=[]))
    other = [u for u in usb if u[0] not in USB_KNOWN and u[0][:4] not in ("303a", "1a86", "10c4", "0403") and u[0] not in claimed]
    if other:
        out.append(dict(id="usb", name=f"USB +{len(other)}", title="Other USB devices", state="off", summary=f"{len(other)} other device(s)",
                        details=[[u[0], u[1] or "unknown"] for u in other], config=[], actions=[]))
    res = dict(devices=out, now=now)
    _HW.update(t=time.time(), v=res)
    return res

def set_band(dev, band, on):
    """Give `band` to receiver `dev` (taking it from the other one), or stop `dev` sweeping it."""
    if band not in BD.BANDS: raise ValueError("unknown band")
    c = db_rw(change=True)
    try:
        m = dict(c.execute("SELECT key, value FROM meta"))
        _load_rx(m)
        if dev not in BD.RECEIVERS: raise ValueError("unknown receiver")
        sup = BD.support(dev, band)
        if on and sup == "no": raise ValueError(BD.support_note(dev, band))
        a = BD.read_assign(m)
        prev = a.get(band)
        if on: a[band] = dev
        elif prev == dev: a[band] = None
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("band_assign", json.dumps(a)))
        if a.get(band) != prev:
            who = BD.RECEIVERS[a[band]]["name"] if a.get(band) else "nothing (not scanned)"
            c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                      (time.time(), f"{BD.BANDS[band]['short']} now swept by {who}" + (" (levels not comparable across receivers)" if a.get(band) and prev else ""),
                       time.time(), "system"))
        c.commit()
    finally:
        c.close()
    _HW["t"] = 0
    note = {"partial": BD.support_note(dev, band) + "; the rest shows flat"}.get(sup, "")
    return dict(ok=True, assign=a, note=("started on the next sweep" + (" · " + note if note else "")) if on else "stopped")

def _schema(m, dev):
    inv = _load_rx(m)
    for d in inv.get("devices", []):
        if d.get("id") == dev: return {f["key"]: f for f in d.get("settings") or []}
    return {}

def hw_config(body):
    dev, key, val = body.get("device"), body.get("key"), body.get("value")
    m = dict(dbq("SELECT key, value FROM meta")); _load_rx(m)
    if dev in BD.RECEIVERS and key == "enabled":
        on = val in (True, "true", 1, "1", "on")
        c = db_rw(change=True)
        try:
            r = c.execute("SELECT value FROM meta WHERE key = 'rx_enabled'").fetchone()
            en = json.loads(r[0]) if r else {}
            if en.get(dev, True) != on:
                en[dev] = on
                c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("rx_enabled", json.dumps(en)))
                c.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)",
                          (time.time(), f"{BD.RECEIVERS[dev]['name']} {'enabled' if on else 'disabled'}", time.time(), "system"))
                c.commit()
        finally:
            c.close()
        _HW["t"] = 0
        return dict(ok=True, enabled=on, note="turning on…" if on else "off: no sweeps, no warnings")
    if dev in BD.RECEIVERS and key == "bands":
        if isinstance(val, dict): return set_band(dev, val.get("band"), bool(val.get("on")))
        want = set(val if isinstance(val, list) else str(val).split(","))
        res = None
        for b in BD.BAND_ORDER:
            cur = BD.read_assign(dict(dbq("SELECT key, value FROM meta WHERE key='band_assign'"))).get(b) == dev
            if (b in want) != cur: res = set_band(dev, b, b in want)
        return res or dict(ok=True)
    if dev in BD.RECEIVERS and key == "antenna":
        if val not in antennas.PRESETS: raise ValueError("unknown antenna")
        ck = BD.meta_keys(dev)[1]
        c = db_rw(change=True)
        try:
            r = c.execute("SELECT value FROM meta WHERE key = ?", (ck,)).fetchone()
            cfg = json.loads(r[0]) if r else {}
            if cfg.get("antenna") != val: cfg.pop("antenna_cm", None)       # a length belongs to the antenna it was set for
            cfg["antenna"] = val
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (ck, json.dumps(cfg))); c.commit()
        finally:
            c.close()
        _HW["t"] = 0; _OV.clear()
        return dict(ok=True, note=f"antenna: {antennas.PRESETS[val][0]}")
    if dev in BD.RECEIVERS and key == "antenna_cm":
        good = antennas.PRESETS[antenna_of(m, dev)][1]
        if not isinstance(good, tuple): raise ValueError("this antenna's length can't be set")
        cm = float(val) if val not in (None, "") else None
        if cm is not None and not good[1] <= cm <= good[2]: raise ValueError(f"length must be {good[1]:g}–{good[2]:g} cm")
        ck = BD.meta_keys(dev)[1]
        c = db_rw(change=True)
        try:
            r = c.execute("SELECT value FROM meta WHERE key = ?", (ck,)).fetchone()
            cfg = json.loads(r[0]) if r else {}
            cfg["antenna_cm"] = cm
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (ck, json.dumps(cfg))); c.commit()
        finally:
            c.close()
        _HW["t"] = 0; _OV.clear()
        return dict(ok=True, note=f"length: {cm:g} cm" if cm else "length: set for each band")
    if dev in BD.RECEIVERS:
        sch = _schema(m, dev).get(key)
        if not sch: raise ValueError("unknown setting")
        if sch.get("type") == "toggle":
            v = val in (True, "true", 1, "1", "on")
        elif sch.get("type") == "select":
            v = str(val)
            if v not in [o["value"] for o in sch.get("options") or []]: raise ValueError(f"{key}: one of " + ", ".join(o["value"] for o in sch.get("options") or []))
        else:
            v = float(val); lo, hi = sch.get("min", v), sch.get("max", v)
            if not lo <= v <= hi: raise ValueError(f"{key} must be {lo:g}–{hi:g}")
            if v.is_integer() and not sch.get("step"): v = int(v)
        ck = BD.meta_keys(dev)[1]
        c = db_rw(change=True)
        try:
            r = c.execute("SELECT value FROM meta WHERE key = ?", (ck,)).fetchone()
            cfg = json.loads(r[0]) if r else {}
            cfg[key] = v
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (ck, json.dumps(cfg))); c.commit()
        finally:
            c.close()
        _HW["t"] = 0
        return dict(ok=True, note="applied on the next sweep")
    if dev == "ble" and key == "scan":
        on = val in (True, "true", 1, "1", "on")
        _sh(["sudo", "-n", "systemctl", "enable" if on else "disable", "--now", "airscan-ble"], timeout=20)
        _HW["t"] = 0; return dict(ok=True)
    raise ValueError("unknown device or setting")

RX_ACTIONS = ("identify", "flash", "reset", "hard_reset", "restart", "ignore", "unignore")

def hw_action(body):
    dev, act = body.get("device") or "", body.get("action")
    _HW["t"] = 0
    if dev.startswith("esp:"): dev = "esp_sdr:" + dev[4:]          # older touchscreen builds
    m = dict(dbq("SELECT key, value FROM meta")); inv = _load_rx(m)
    known = {d["uid"] for d in inv.get("devices", [])} | set(BD.RECEIVERS)
    if dev in known:
        if act == "recover": return sdr_recover()
        if act == "flash" and str(body.get("confirm")) not in ("1", "true", "True"): raise ValueError("flashing needs confirmation")
        plugin_acts = {a["id"] for d in inv.get("devices", []) if dev in (d["uid"], d.get("id")) for a in d.get("actions", [])}
        if act not in RX_ACTIONS and act not in plugin_acts: raise ValueError("unknown action")
        cid = rx_cmd(dev, act, {k: v for k, v in body.items() if k not in ("device", "action")})
        if act in ("restart", "ignore", "unignore"):
            r = rx_cmd_wait(cid); return dict(ok=r["state"] in ("done", "queued"), **r)
        return dict(started=True, cmd=cid)
    if dev == "ble" and act == "restart":
        _sh(["sudo", "-n", "systemctl", "restart", "airscan-ble"], timeout=30); return dict(ok=True)
    if dev == "tft" and act == "restart":
        _sh(["sudo", "-n", "systemctl", "restart", "airscan-tft"], timeout=30); return dict(ok=True)
    if dev == "tft" and act == "backlight":
        import screenctl
        lit = screenctl.screen_on()
        if lit is None: raise ValueError("no backlight control")
        done = screenctl.set_screen(not lit)
        if not all(done.values()): raise ValueError("couldn't switch " + ", ".join(k for k, v in done.items() if not v))
        return dict(ok=True, screen="off" if lit else "on")
    if dev == "wifi" and act == "quiet15": return quiet_start(15)
    if dev == "wifi" and act == "radio_on": return quiet_end()
    raise ValueError("unknown device or action")

BUILTIN_BANDS = ("wifi", "wifi5", "dect", "n41")
UI_DIR = os.path.join(HERE, "ui")
UI_TYPES = {".css": "text/css; charset=utf-8", ".json": "application/json", ".js": "text/javascript; charset=utf-8"}

def ui_file(path):
    """A file of the web page (/ui/name.js or .css) -> (bytes, type), or None."""
    name = path[len("/ui/"):]
    ctype = UI_TYPES.get(os.path.splitext(name)[1])
    if not ctype or not re.fullmatch(r"[a-z0-9_-]+\.[a-z]+", name) or not os.path.isfile(os.path.join(UI_DIR, name)): return None
    with open(os.path.join(UI_DIR, name), "rb") as f: return f.read(), ctype

def page_html():
    with open(os.path.join(HERE, "index.html"), "rb") as f: return f.read()

def my_ap_blocks5():
    """Your APs' 5 GHz channel blocks [[first, last], ...] as their beacons announce them (for the touchscreen)."""
    try:
        bl = {tuple(n.get("block") or (n["channel"], n["channel"])) for n in net_map().values()
              if n.get("owner") == "mine" and n.get("band") == "5" and n.get("channel")}
        return sorted([list(b) for b in bl])
    except Exception:
        return []

_COUNTS = {}
def _row_count(c, table, ttl=120):
    """count(*) of a big table, recounted at most every `ttl` seconds (the page polls meta every few seconds)."""
    t, n = _COUNTS.get(table, (0, 0))
    if time.time() - t > ttl:
        n = c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]; _COUNTS[table] = (time.time(), n)
    return n

def meta(c):
    m = dict(c.execute("SELECT key, value FROM meta"))
    bands = dict(json.loads(m.get("bands", "{}")), **BD.bands_meta())   # live table: includes custom ranges
    scan = json.loads(m.get("scan_cfg", '{"mode":"full"}'))
    if scan.get("mode") == "focus" and m.get("focus_grid"):
        g = json.loads(m["focus_grid"])
        bands["focus"] = dict(label=f"Focus {g['lo']:g}–{g['hi']:g} MHz", f_lo=g["f_lo"], step=g["step"], n=g["n"],
                              regions={"900": ["Focus", g["lo"], g["hi"]]}, grid=g)
    for k in bands:
        if k != "wifi":
            r = c.execute("SELECT max(ts) FROM band_sweeps WHERE band = ?", (k,)).fetchone()
            bands[k]["last_ts"] = r[0]
    try:
        cal = dbm_cal()
        for k, v in cal.items():
            if k in bands and isinstance(v, dict): bands[k]["dbm_offset"] = v["offset"]; bands[k]["dbm_cal"] = v
    except Exception:
        pass
    # No per-poll count(*) or global max(ts) over band_sweeps (whole-table scans on a multi-GB database): the newest
    # sweep comes from the per-band maxima above (index lookups) and the counts are cached.
    last = [c.execute("SELECT max(ts) FROM sweeps").fetchone()[0], _row_count(c, "sweeps")]
    lts = [bands[k].get("last_ts") for k in bands if k != "wifi"] + [last[0]]
    last[0] = max([x for x in lts if x is not None], default=None)
    try: last[1] += _row_count(c, "band_sweeps")
    except sqlite3.OperationalError: pass
    first = c.execute("SELECT min(ts) FROM sweeps").fetchone()[0]
    _load_rx(m)
    W = BD.BANDS["wifi"]
    gi = lambda k: int(float(m[k])) if m.get(k) not in (None, "", "None") else None
    return dict(f_lo=float(m.get("f_lo", W["f_lo"])), step=float(m.get("step", W["step"])), n=int(m.get("n", len(W["freq"]))),
                gain=gi("gain"), gain5=gi("sdr5_gain"),
                units=m.get("units", "dB (relative, fixed gain)"), last_ts=last[0], first_ts=first, sweeps=last[1], now=time.time(), bands=bands, scan=scan,
                sdr=sdr_status(m, last[0]), sdr5=sdr_status(m, None, "sdr5"),
                rx={k: rx_status(m, k) for k in BD.RECEIVERS if k not in BD.BUILTIN_RX},
                my_ap5=my_ap_blocks5(),
                assign=BD.read_assign(m), receivers={k: dict(name=v["name"], chip=v["chip"], rx=v["rx"], driver=v.get("driver")) for k, v in BD.RECEIVERS.items()},
                channels={str(ch): 2407 + 5 * ch for ch in range(1, 14)})

def enc(a, lo=0.0, hi=127.5):
    """Quantise dB to uint8 at 0.5 dB steps for compact transfer."""
    a = np.asarray(a, dtype=np.float32)
    q = np.where(np.isnan(a), 255, np.clip(np.round((np.nan_to_num(a) - lo) * 2), 0, 254)).astype(np.uint8)   # 255: no data
    return base64.b64encode(q.tobytes()).decode()

def band_rows(c, band, col, t0=None, limit=None, t1=None):
    if band == "wifi":
        q, args = f"SELECT ts, {col} FROM sweeps WHERE 1", []
    else:
        q, args = f"SELECT ts, {col} FROM band_sweeps WHERE band = ?", [band]
    if t0 is not None: q += " AND ts >= ?"; args.append(t0)
    if t1 is not None: q += " AND ts <= ?"; args.append(t1)
    q += " ORDER BY ts" + (" DESC LIMIT %d" % limit if limit else "")
    return c.execute(q, args).fetchall()

def band_rows_thin(c, band, col, starts, chunk, per_chunk):
    """band_rows for the chunks starting at `starts`, at most `per_chunk` evenly spaced rows each. Timestamps come
    from the primary-key index first, so the big spectrum blobs are read only for the rows kept (a day's chunk of a
    fast band is thousands of sweeps, of which the classifier looks at 120)."""
    tbl, where, args0 = ("sweeps", "1", []) if band == "wifi" else ("band_sweeps", "band = ?", [band])
    keep = []
    for cs in starts:
        ts = [r[0] for r in c.execute(f"SELECT ts FROM {tbl} WHERE {where} AND ts >= ? AND ts < ? ORDER BY ts",
                                      args0 + [cs, cs + chunk])]
        if len(ts) > per_chunk: ts = [ts[i] for i in np.linspace(0, len(ts) - 1, per_chunk).astype(int)]
        keep += ts
    out = []
    for i in range(0, len(keep), 400):
        part = keep[i:i + 400]
        out += c.execute(f"SELECT ts, {col} FROM {tbl} WHERE {where} AND ts IN ({','.join('?' * len(part))}) ORDER BY ts",
                         args0 + part).fetchall()
    return out

def waterfall(c, t0, t1, rows, kind, band="wifi"):
    col = "max" if kind == "max" else "mean"
    if band in SURVEYS: return survey_waterfall(c, t0, t1, rows, kind, band)
    data = band_rows(c, band, col, t0, t1=t1)
    if not data:
        return dict(t0=t0, t1=t1, rows=[])
    ts = np.array([r[0] for r in data])
    S = np.stack([np.frombuffer(r[1], dtype=np.float16).astype(np.float32) for r in data])
    edges = np.linspace(t0, t1, rows + 1)
    idx = np.clip(np.searchsorted(edges, ts, side="right") - 1, 0, rows - 1)
    out = []
    for b in np.unique(idx):
        blk = S[idx == b]
        v = blk.max(0) if kind == "max" else 10 * np.log10((10 ** (blk / 10)).mean(0))
        out.append([float(edges[b]), float(edges[b + 1]), enc(v)])
    return dict(t0=t0, t1=t1, rows=out)

def wf_crop(res, band, q):
    """Fewer columns for a waterfall: only f0..f1 MHz, and at most `cols` of them (neighbours merged, keeping the
    strongest), so a wide band sends what a screen can show instead of tens of MB. Adds f_lo and step (MHz) of the
    columns sent. Does nothing unless cols, f0 or f1 is asked for."""
    if not any(k in q for k in ("cols", "f0", "f1")) or not res["rows"]: return res
    B = BD.BANDS.get(band)
    if B: lo, step = B["f_lo"], B["step"]
    else:
        g = json.loads(dict(dbq("SELECT key, value FROM meta WHERE key = 'focus_grid'")).get("focus_grid") or "{}")
        lo, step = g["f_lo"], g["step"]
    n = len(base64.b64decode(res["rows"][0][2]))
    a = max(0, min(n - 1, int(np.floor((float(q.get("f0", lo)) - lo) / step))))
    b = max(a + 1, min(n, int(np.ceil((float(q.get("f1", lo + step * n)) - lo) / step)) + 1))
    k = max(1, int(np.ceil((b - a) / min(max(int(q.get("cols", 4096)), 16), 4096))))
    m = -(-(b - a) // k)
    for r in res["rows"]:
        v = np.frombuffer(base64.b64decode(r[2]), np.uint8)[a:b]
        if k > 1:
            v = np.where(v == 255, -1, v.astype(np.int16))                 # 255: no data, must not win the maximum
            v = np.pad(v, (0, m * k - len(v)), constant_values=-1).reshape(m, k).max(1)
            v = np.where(v < 0, 255, v).astype(np.uint8)
        r[2] = base64.b64encode(v.tobytes()).decode()
    return dict(res, f_lo=lo + a * step + (k - 1) * step / 2, step=step * k)


def survey_waterfall(c, t0, t1, rows, kind, band):
    """The survey's own sweeps (every few minutes, whole range) with the bands being swept inside it filled in at their
    own times: a row where only those bands were swept shows them, and leaves the rest empty (255 = no data)."""
    col = "max" if kind == "max" else "mean"
    S = BD.BANDS[band]
    own = band_rows(c, band, col, t0, t1=t1)
    n = len(np.frombuffer(own[0][1], np.float16)) if own else int(round((S["f_hi"] - S["f_lo"]) / S["step"])) + 1
    m = dict(c.execute("SELECT key, value FROM meta"))
    parts = []
    for k, B in survey_parts(band, m):
        pr = band_rows(c, k, col, t0, t1=t1)
        if not pr: continue
        nb = len(np.frombuffer(pr[0][1], np.float16))
        f = B["f_lo"] + np.arange(nb) * B["step"]
        ix = np.round((f - S["f_lo"]) / S["step"]).astype(int); ok = (ix >= 0) & (ix < n)
        parts.append((np.array([r[0] for r in pr]), np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in pr]), ix, ok))
    if not own and not parts: return dict(t0=t0, t1=t1, rows=[])
    edges = np.linspace(t0, t1, rows + 1)
    acc = {}
    def put(ts, V, ix=None, ok=None):
        idx = np.clip(np.searchsorted(edges, ts, side="right") - 1, 0, rows - 1)
        for b in np.unique(idx):
            blk = V[idx == b]
            v = blk.max(0) if kind == "max" else 10 * np.log10((10 ** (blk / 10)).mean(0))
            row = acc.setdefault(int(b), np.full(n, np.nan, np.float32))
            if ix is None: np.fmax(row, v, out=row)
            else: np.fmax.at(row, ix[ok], v[ok])
    if own:
        V = np.stack([np.frombuffer(r[1], np.float16).astype(np.float32) for r in own])
        if V.shape[1] == n: put(np.array([r[0] for r in own]), V)
    for ts, V, ix, ok in parts: put(ts, V, ix, ok)
    return dict(t0=t0, t1=t1, rows=[[float(edges[b]), float(edges[b + 1]), enc(acc[b])] for b in sorted(acc)],
                parts=[k for k, _ in survey_parts(band, m)])


def latest(c, band="wifi"):
    n = 20 if band == "wifi" else 4
    r = band_rows(c, band, "mean, max", limit=n)
    r = [(x[0], x[1], x[2]) for x in r]
    if not r:
        return {}
    mean = np.stack([np.frombuffer(x[1], dtype=np.float16).astype(np.float32) for x in r])
    mx = np.stack([np.frombuffer(x[2], dtype=np.float16).astype(np.float32) for x in r])
    return dict(ts=r[0][0], mean=enc(mean[0]), max=enc(mx[0]),
                mean_avg=enc(10 * np.log10((10 ** (mean / 10)).mean(0))), max_hold=enc(mx.max(0)),
                window_s=r[0][0] - r[-1][0])

def spectrum_at(c, band, t0, t1):
    """Average and peak spectrum over [t0, t1]; if no sweep falls inside, the nearest one (within 2 min)."""
    r = band_rows(c, band, "mean, max", t0, t1=t1)
    if not r:
        mid = (t0 + t1) / 2
        r = band_rows(c, band, "mean, max", mid - 120, t1=mid + 120)
        r = sorted(r, key=lambda x: abs(x[0] - mid))[:1]
    if not r:
        return {}
    mean = np.stack([np.frombuffer(x[1], dtype=np.float16).astype(np.float32) for x in r])
    mx = np.stack([np.frombuffer(x[2], dtype=np.float16).astype(np.float32) for x in r])
    return dict(t0=float(min(x[0] for x in r)), t1=float(max(x[0] for x in r)), sweeps=len(r),
                mean_avg=enc(10 * np.log10((10 ** (mean / 10)).mean(0))), max_hold=enc(mx.max(0)))

def metrics(c, t0, t1, buckets, chans=None):
    seconds = t1 - t0
    width = max(seconds / buckets, 1)
    out = {}
    only = f" AND ch IN ({','.join('?' * len(chans))})" if chans else ""
    # one range scan on the (ts, ch) primary key; "SELECT DISTINCT ch" first would read the whole table every poll
    for ch, b, f, l, p in c.execute(f"""SELECT ch, CAST((ts - ?) / ? AS INT) AS b, avg(floor), avg(level), max(peak)
                                       FROM metrics WHERE ts >= ? AND ts <= ?{only} GROUP BY ch, b ORDER BY ch, b""",
                                    (t0, width, t0, t1, *(chans or []))):
        out.setdefault(str(ch), []).append([t0 + (b + 0.5) * width, round(f, 2), round(l, 2), round(p, 2)])
    return dict(t0=t0, t1=t1, series=out)

class BodyTooLarge(ValueError):
    pass


_PRIVATE_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".intranet", ".corp", ".private")


def host_allowed(name):
    """Is this Host-header name one a LAN device is reached by? (See H._host_ok.)"""
    import ipaddress
    n = (name or "").strip().lower().rstrip(".")
    if not n: return True                                  # HTTP/1.0 clients send no Host
    try: ipaddress.ip_address(n); return True
    except ValueError: pass
    extra = {h.strip().lower() for h in os.environ.get("AIRSCAN_HOSTS", "").split(",") if h.strip()}
    return n == "localhost" or "." not in n or n.endswith(_PRIVATE_SUFFIXES) or n in extra or any(n.endswith("." + h) for h in extra)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def audio_stream(self, sid):
        """Raw 16-bit mono PCM at audio.FS_AUDIO for as long as the browser listens (and the session lasts)."""
        import audio
        req, _ = _audio_meta()
        if not req or req.get("id") != sid: return self.send(404, "no such audio session", "text/plain")
        q_ = _queue.Queue(maxsize=64)
        with _LIS_LOCK: _LISTENERS.setdefault(sid, set()).add(q_)
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream"); self.send_header("Cache-Control", "no-store")
        self.send_header("X-Audio-Rate", str(int(audio.FS_AUDIO))); self.send_header("X-Audio-Format", "s16le mono")
        self.end_headers()
        t_ext = 0.0; idle = 0
        try:
            audio_extend(sid)
            while True:
                try: chunk = q_.get(timeout=1.0); idle = 0
                except _queue.Empty:
                    idle += 1; chunk = None
                    req, _ = _audio_meta()
                    if not req or req.get("id") != sid: break                    # stopped or replaced
                    if req.get("mode") in ("follow", "soundlink"): chunk = bytes(int(audio.FS_AUDIO) // 2 * 2)      # nobody talking, or the music is off: silence, which also finds out if the browser left
                    elif idle > 30: break                                        # the worker never came
                if chunk: self.wfile.write(chunk)
                if time.monotonic() - t_ext > 10:
                    t_ext = time.monotonic(); audio_extend(sid)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _LIS_LOCK:
                L = _LISTENERS.get(sid)
                if L: L.discard(q_)
                if L is not None and not L: _LISTENERS.pop(sid, None)

    def send(self, code, body, ctype):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def send_call(self, q):
        """A recorded walkie-talkie conversation (WAV). Safari plays sound only from a server that can send parts of a file."""
        name = q.get("file") or ""
        if not walkies.SAFE.match(name): return self.send(400, "bad file name", "text/plain")
        try:
            with open(os.path.join(CALL_DIR, name), "rb") as f: b = f.read()
        except OSError: return self.send(404, "not found", "text/plain")
        n = len(b); m = re.match(r"^bytes=(\d*)-(\d*)$", self.headers.get("Range") or ""); lo, hi = 0, n - 1
        if m and (m[1] or m[2]):
            lo, hi = (int(m[1]), min(int(m[2] or n - 1), n - 1)) if m[1] else (max(0, n - int(m[2])), n - 1)
            if lo > hi: self.send_response(416); self.send_header("Content-Range", f"bytes */{n}"); self.send_header("Content-Length", "0"); return self.end_headers()
            self.send_response(206); self.send_header("Content-Range", f"bytes {lo}-{hi}/{n}")
        else: self.send_response(200)
        self.send_header("Content-Type", "audio/wav"); self.send_header("Accept-Ranges", "bytes"); self.send_header("Content-Length", str(hi - lo + 1)); self.send_header("Cache-Control", "no-store")
        if q.get("download"): self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        try: self.wfile.write(b[lo:hi + 1])
        except (BrokenPipeError, ConnectionResetError): pass

    def send_data_file(self, path, q):
        """A picture (PNG) or a raw recording (streamed: they're hundreds of MB)."""
        name = q.get("file") or ""
        if not _SAFE_ID.match(name): return self.send(400, "bad file name", "text/plain")
        folder, ctype = (IMG_DIR, "image/png") if path == "/api/picture" else (BB_DIR, "application/octet-stream")
        if (path == "/api/picture") != name.endswith(".png"): return self.send(400, "bad file name", "text/plain")
        p = os.path.join(folder, name)
        if not os.path.isfile(p): return self.send(404, "not found", "text/plain")
        n = os.path.getsize(p)
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(n))
        self.send_header("Cache-Control", "no-store")
        if q.get("download"): self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.end_headers()
        try:
            with open(p, "rb") as f:
                while True:
                    b = f.read(1 << 20)
                    if not b: break
                    self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError): pass

    def do_GET(self):
        if not self._host_ok(): return self.send(421, "unknown host name (set AIRSCAN_HOSTS to allow it)", "text/plain")
        sync_custom()
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/audio/stream": return self.audio_stream(q.get("id", ""))
        if u.path == "/api/walkies/audio": return self.send_call(q)
        if u.path in ("/api/picture", "/api/baseband/file"): return self.send_data_file(u.path, q)
        if u.path == "/mcp":                       # no server-initiated stream: POST only
            self.send_response(405); self.send_header("Allow", "POST"); self.send_header("Content-Length", "0"); self.end_headers(); return
        try:
            if u.path in ("/", "/index.html"):
                return self.send(200, page_html(), "text/html; charset=utf-8")
            if u.path.startswith("/ui/"):
                f = ui_file(u.path)
                return self.send(200, *f) if f else self.send(404, "not found", "text/plain")
            c = db()
            try:
                if u.path == "/api/meta":
                    res = meta(c)
                elif u.path == "/api/waterfall":
                    band = q.get("band", "wifi")
                    if band not in BD.BANDS and band != "focus": return self.send(400, "bad band", "text/plain")
                    # a window given exactly is kept, even if it ends in the future: its rows are the page's time grid
                    t0, t1 = sorted((float(q["t0"]), float(q["t1"]))) if "t0" in q and "t1" in q else win_of(q, 3600)
                    res = waterfall(c, t0, t1, min(max(int(q.get("rows", 300)), 1), 2000), q.get("kind", "max"), band)
                    res = wf_crop(res, band, q)
                elif u.path == "/api/latest":
                    band = q.get("band", "wifi")
                    if band not in BD.BANDS and band != "focus": return self.send(400, "bad band", "text/plain")
                    res = latest(c, band)
                elif u.path == "/api/pilink":
                    res = pi_link(min(float(q.get("seconds", 86400)), 14 * 86400))
                elif u.path == "/api/classify":
                    band = q.get("band", "wifi")
                    if band not in BD.BANDS and band != "focus": return self.send(400, "bad band", "text/plain")
                    res = classify_band(band, min(max(float(q.get("seconds", 120)), 20), 1800))
                elif u.path == "/api/ble":
                    res = ble_summary(*win_of(q, 300, 30, 86400))
                elif u.path == "/api/classify_timeline":
                    band = q.get("band", "wifi")
                    if band not in BD.BANDS and band != "focus": return self.send(400, "bad band", "text/plain")
                    t0, t1 = win_of(q, 3600, 120)
                    res = classify_timeline(band, t0, t1)
                elif u.path == "/api/hw":
                    res = hw_status(q.get("force") == "1")
                elif u.path == "/api/events":
                    res = events_list(*win_of(q, 86400, 60, 30 * 86400))
                elif u.path == "/api/iq":
                    res = iq_list()
                elif u.path == "/api/iq/result":
                    res = iq_result(q.get("id", ""))
                elif u.path == "/api/unknowns":
                    res = unknown_list(q.get("state"), q.get("band"))
                elif u.path == "/api/unknowns/one":
                    res = unknown_get(q.get("id", 0))
                elif u.path == "/api/classifiers":
                    res = dict(classifiers=_unknown_db(unknowns.rules))
                elif u.path == "/api/iq/picture":
                    import iqdemod, imaging
                    rows, notes = iqdemod.picture(iqdemod.load(IQ_DIR, q.get("id", "")), **iq_selection(q))
                    b = imaging.png(rows)
                    if q.get("json") != "1": return self.send(200, b, "image/png")
                    res = dict(notes, png=base64.b64encode(b).decode())
                elif u.path in ("/api/iq/samples", "/api/iq/demod"):
                    import iqdemod
                    try:
                        S = iqdemod.load(IQ_DIR, q.get("id", ""))
                        sel = iq_selection(q)
                        res = iqdemod.samples(S, fmt=q.get("format", "pairs"), max_samples=q.get("max_samples") and int(q["max_samples"]),
                                              channelised=q.get("raw") != "1", **sel) if u.path == "/api/iq/samples" \
                            else iqdemod.demodulate(S, mode=q.get("mode", "auto"), **sel)
                    except iqdemod.DemodError as e:
                        return self.send(400, json.dumps(dict(error=str(e))), "application/json")
                elif u.path == "/api/iq/file":
                    i, ext = q.get("id", ""), q.get("ext", "")
                    if not i.replace("-", "").isdigit() or ext not in ("sigmf-data", "sigmf-meta"): return self.send(400, "bad file", "text/plain")
                    path = os.path.join(IQ_DIR, f"{i}.{ext}")
                    if not os.path.isfile(path): return self.send(404, "not found", "text/plain")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream" if ext == "sigmf-data" else "application/json")
                    self.send_header("Content-Disposition", f'attachment; filename="airscan-{i}.{ext}"')
                    self.send_header("Content-Length", str(os.path.getsize(path))); self.end_headers()
                    with open(path, "rb") as f:
                        while b := f.read(1 << 20): self.wfile.write(b)
                    return
                elif u.path == "/api/modem":
                    res = modem_summary(*win_of(q, 1800, 60, 14 * 86400))
                elif u.path == "/api/rawcap":
                    res = rawcap_summary(*win_of(q, 900, 60, 86400))
                elif u.path == "/api/decoded":
                    res = decoded_page(*win_of(q, 3600, 60, 14 * 86400), band=q.get("band"), kind=q.get("kind"), trail=q.get("trail") == "1")
                elif u.path == "/api/cars": res = cars_page()
                elif u.path == "/api/decoded/history":
                    res = decoded_history(q.get("kind"), q.get("id", ""), q.get("model"), *win_of(q, 86400, 60, 14 * 86400))
                elif u.path == "/api/scan":
                    res = scan_get()
                elif u.path == "/api/tokens":
                    res = token_list()
                elif u.path == "/api/time":
                    res = scan_time()
                elif u.path == "/api/bands":
                    res = bands_catalogue()
                elif u.path == "/api/audio":
                    res = audio_status()
                elif u.path == "/api/aircraft":
                    res = aircraft_status()
                elif u.path == "/api/media":
                    res = media_page()
                elif u.path == "/api/channels":
                    res = channels_page()
                elif u.path == "/api/channels/near":
                    try: res = channels_near()
                    except ValueError as e: return self.send(400, json.dumps(dict(error=str(e))), "application/json")
                elif u.path == "/api/walkies":
                    try: res = walkies_page(q.get("limit") or 100, float(q["mhz"]) if q.get("mhz") else None)
                    except ValueError: return self.send(400, json.dumps(dict(error="limit and mhz must be numbers")), "application/json")
                elif u.path == "/api/pictures":
                    res = pictures_page()
                elif u.path == "/api/recordings":
                    res = recordings_get()
                elif u.path == "/api/baseband":
                    res = basebands()
                elif u.path == "/api/audio/receivers":
                    res = dict(receivers=audio_receivers(float(q.get("mhz", 0))))
                elif u.path == "/api/overview":
                    res = band_overview(q.get("seconds", 900))
                elif u.path == "/api/quiet":
                    res = quiet_list(min(float(q.get("seconds", 86400)), 14 * 86400))
                elif u.path == "/api/metrics":
                    t0, t1 = win_of(q, 86400)
                    res = metrics(c, t0, t1, min(int(q.get("buckets", 300)), 2000), [int(x) for x in q.get("ch", "").split(",") if x][:200])
                elif u.path == "/api/spectrum_at":
                    band = q.get("band", "wifi")
                    if band not in BD.BANDS and band != "focus": return self.send(400, "bad band", "text/plain")
                    res = spectrum_at(c, band, float(q["t0"]), float(q["t1"]))
                else:
                    return self.send(404, "not found", "text/plain")
            finally:
                c.close()
            self.send(200, json.dumps(res), "application/json")
        except Exception as e:
            self.send(500, json.dumps(dict(error=str(e))), "application/json")

    def _host_ok(self):
        """DNS rebinding: a site can point its own name at this Pi and then read and drive the API from a visitor's
        browser. Its requests carry that public name in Host, so only answer to names a LAN device is reached by: IP
        addresses, localhost, bare hostnames, mDNS (.local) and private suffixes, plus any in AIRSCAN_HOSTS."""
        return host_allowed(self._host())

    def _host(self):
        """The Host header's name, without port or IPv6 brackets."""
        try: return urlparse("//" + (self.headers.get("Host") or "")).hostname or ""
        except ValueError: return ""

    def _origin_ok(self):
        """Refuse state changes that a web page on another site makes through someone's browser (CSRF). Requests with no
        Origin (curl, scripts, MCP clients) are allowed; browsers always send one on POST."""
        o = self.headers.get("Origin")
        if not o: return True
        host = urlparse(o).hostname or ""
        return host in ("localhost", "127.0.0.1", "::1") or host == self._host()

    def _body(self, limit=1 << 20):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > limit: raise BodyTooLarge(f"request body over {limit} bytes")
        return self.rfile.read(n) if n else b""

    def _json_body(self):
        b = self._body()
        return json.loads(b) if b else {}

    def do_POST(self):
        if not self._host_ok(): return self.send(421, "unknown host name (set AIRSCAN_HOSTS to allow it)", "text/plain")
        if not self._origin_ok(): return self.send(403, "origin not allowed", "text/plain")    # every POST changes something
        sync_custom()
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/mcp":                       # MCP (Streamable HTTP): AI assistants, see mcp_server.py / docs/mcp.md
            import mcp_server, apitokens
            try: body = self._body()
            except BodyTooLarge as e: return self.send(413, str(e), "text/plain")
            c = db_rw()
            try: ok, scope, why = apitokens.check(c, self.headers.get("Authorization"), self.client_address[0])
            finally: c.close()
            if not ok:
                b = json.dumps(dict(jsonrpc="2.0", id=None, error=dict(code=-32001, message=f"unauthorized: {why}. "
                                    "Send 'Authorization: Bearer <token>'; tokens are made on the web page (Hardware → AI assistants).")))
                self.send_response(401); self.send_header("WWW-Authenticate", 'Bearer realm="air-scanner"')
                self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers()
                self.wfile.write(b.encode()); return
            code, out = mcp_server.handle_http(body, scope, f"http://{self.headers['Host']}" if self.headers.get("Host") else None)
            if out is None:
                self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
            return self.send(code, json.dumps(out, default=str), "application/json")
        try:
            if u.path == "/api/quiet":
                return self.send(200, json.dumps(quiet_start(q.get("minutes", "15"))), "application/json")
            if u.path == "/api/quiet/end":
                return self.send(200, json.dumps(quiet_end()), "application/json")
            if u.path == "/api/scan":
                return self.send(200, json.dumps(scan_set(q)), "application/json")
            if u.path == "/api/audio/keep": audio_extend(str(self._json_body().get("id"))); return self.send(200, json.dumps(audio_status()), "application/json")
            if u.path == "/api/listen/now": return self.send(200, json.dumps(listen_now(self._json_body())), "application/json")
            if u.path == "/api/audio/skip": return self.send(200, json.dumps(audio_skip()), "application/json")
            if u.path == "/api/audio/channel": return self.send(200, json.dumps(audio_channel(self._json_body())), "application/json")
            if u.path in ("/api/audio/start", "/api/audio/stop"):
                body = self._json_body()
                res = audio_start(body) if u.path == "/api/audio/start" else audio_stop(body)
                return self.send(200, json.dumps(res), "application/json")
            if u.path in ("/api/recordings", "/api/recordings/delete", "/api/recordings/enable", "/api/station", "/api/pictures/delete"):
                body = self._json_body()
                fn = {"/api/recordings": recording_save, "/api/recordings/delete": recording_delete, "/api/recordings/enable": recording_enable,
                      "/api/station": station_set, "/api/pictures/delete": picture_delete}[u.path]
                return self.send(200, json.dumps(fn(body)), "application/json")
            if u.path in ("/api/walkies/set", "/api/walkies/delete"):
                return self.send(200, json.dumps(walkies_post(u.path.rsplit("/", 1)[1], self._json_body())), "application/json")
            if u.path in ("/api/channels/location", "/api/channels/data", "/api/channels/pick", "/api/channels/add", "/api/channels/import", "/api/channels/remove", "/api/channels/set"):
                return self.send(200, json.dumps(channels_post(u.path.rsplit("/", 1)[1], self._json_body())), "application/json")
            if u.path in ("/api/custom-range", "/api/custom-range/delete"):
                body = self._json_body()
                res = custom_add(body) if u.path == "/api/custom-range" else custom_delete(body)
                _OV.clear()
                return self.send(200, json.dumps(res), "application/json")
            if u.path in ("/api/tokens", "/api/tokens/revoke"):
                body = self._json_body()
                return self.send(200, json.dumps(token_create(body) if u.path == "/api/tokens" else token_revoke(body)), "application/json")
            if u.path == "/api/time": return self.send(200, json.dumps(scan_time_set(self._json_body())), "application/json")
            if u.path == "/api/cars": return self.send(200, json.dumps(cars_set(self._json_body())), "application/json")
            if u.path == "/api/netlabel":
                body = self._json_body()
                return self.send(200, json.dumps(netlabel_set(body)), "application/json")
            if u.path in ("/api/hw/config", "/api/hw/action"):
                body = self._json_body()
                body.update({k: v for k, v in q.items() if k not in body})
                res = hw_config(body) if u.path == "/api/hw/config" else hw_action(body)
                return self.send(200, json.dumps(res), "application/json")
            if u.path in ("/api/events", "/api/events/delete"):
                body = self._json_body()
                body.update({k: v for k, v in q.items() if k not in body})
                res = event_save(body) if u.path == "/api/events" else event_delete(body)
                return self.send(200, json.dumps(res), "application/json")
            if u.path == "/api/iq":
                return self.send(200, json.dumps(iq_request(q)), "application/json")
            if u.path == "/api/video/still": return self.send(200, json.dumps(video_still(self._json_body())), "application/json")
            if u.path in ("/api/unknowns/capture", "/api/unknowns/state"):
                body = self._json_body()
                res = unknown_capture(body) if u.path == "/api/unknowns/capture" else \
                    _case_brief(_unknown_db(unknowns.set_state, body.get("id"), body.get("state"), body.get("note")))
                return self.send(200, json.dumps(res), "application/json")
            if u.path in ("/api/classifiers", "/api/classifiers/test", "/api/classifiers/delete"):
                return self.send(200, json.dumps(classifiers_post(u.path.rsplit("/", 1)[1], self._json_body()), default=str), "application/json")
            if u.path == "/api/sdr/recover":
                return self.send(200, json.dumps(sdr_recover()), "application/json")
            self.send(404, "not found", "text/plain")
        except BodyTooLarge as e:
            self.send(413, json.dumps(dict(error=str(e))), "application/json")
        except Exception as e:
            self.send(400, json.dumps(dict(error=str(e))), "application/json")

def _warm_timelines():
    """Keep the detection timelines for the common ranges computed in the background (for the bands being swept), and
    note where sound and pictures have been heard (media_seen) from the last 15 minutes' detections."""
    import threading
    def trim():                                            # numpy temporaries leave glibc's heap fragmented: hand it back
        try:
            import ctypes; ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception: pass
    def run():
        try: os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 15)   # never compete with the receivers
        except Exception: pass
        time.sleep(5); n = 0
        while True:
            try:
                c = db()
                try: m = dict(c.execute("SELECT key, value FROM meta"))
                finally: c.close()
                _load_rx(m)                                # the receivers found so far, also when nobody has opened the page
                live = [b for b in BD.BAND_ORDER if BD.read_assign(m).get(b)] + (["focus"] if m.get("focus_grid") else [])
            except Exception:
                live = list(VALID_BANDS)
            # the 15-minute view every minute (it also feeds media_seen); longer views change slowly
            wins = [900] + ([3600] if n % 5 == 0 else []) + ([21600, 86400] if n % 15 == 0 else []); n += 1
            for secs in wins:
                for band in live:
                    try:
                        tl = classify_timeline(band, time.time() - secs, time.time())
                    except Exception: continue
                    if secs != 900: continue
                    for watch in ([media_record] if band != "focus" else []) + [unknown_watch]:
                        try: watch(band, tl.get("boxes") or [])
                        except Exception as e: print(f"{watch.__name__} {band}:", e, flush=True)
                    if n % 5 == 1:
                        try: screen_watch(band)
                        except Exception as e: print(f"screen_watch {band}:", e, flush=True)
            try: channels_watch()
            except Exception as e: print("channels:", e, flush=True)
            if n % 60 == 1:                              # old walkie-talkie recordings go even when no scan adds new ones
                try: walkies_expire()
                except Exception as e: print("walkies:", e, flush=True)
            trim()
            time.sleep(60)
    threading.Thread(target=run, daemon=True, name="warm").start()

if __name__ == "__main__":
    _warm_timelines()
    threading.Thread(target=_audio_rx_loop, daemon=True, name="audio").start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H); srv.daemon_threads = True
    srv.serve_forever()
