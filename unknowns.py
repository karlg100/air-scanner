"""Unknown signals: capture them, try every decoder on them, and keep what's left for a person or an AI to work out.

The life of a case:
  waiting     the classifier can't name a signal (web.py's background pass opens a case). The scanner worker captures I/Q in the
              same cycle as the next sweep that shows the signal, so short transmissions are caught while they last
  identified  a decoder recognised the capture: a packet with a valid checksum, a device rtl_433 knows, or a cyclic prefix.
              Or its bursts come with the redraws of the Pi's own touchscreen, which is interference (screen_match)
  needs_ai    nothing did. The capture and everything measured from it are kept for the MCP tools (docs/unknown-signals.md)
  solved      a learned classifier names it
  dismissed   not worth it; the signal doesn't open a case again

A learned classifier is data, never code: a frequency range, what the capture has to look like, and optionally an rtl_433
decoder spec that reads the message. So an assistant can add one over the network without being able to run anything here.
"""
import json, math, os, re, subprocess, time
from collections import Counter
import numpy as np

EVERY_S = float(os.environ.get("AIRSCAN_UNKNOWN_EVERY_S", "180"))      # at most one automatic capture this often per receiver
HOP_HALF = 0.27                                                        # MHz: the tones of meter networks are 160-200 kHz apart
KEEP = int(os.environ.get("AIRSCAN_UNKNOWN_KEEP", "40"))              # automatic captures kept on disk (up to ~3 MB each)
SECONDS = (8, 12, 20)                                                  # sweeping pauses at most this long: 1st, 2nd, later tries
BACKOFF = (300, 3600, 6 * 3600, 24 * 3600)                             # after a try that caught nothing
MAX_OPEN = 100
HOPPING, HOP_OPEN = ((863.0, 870.0), (902.0, 928.0)), 6                # meters and LoRa hop over dozens of channels here: a few open cases do for all
MAX_SEGS = 8                                                           # capture segments demodulated per capture
READER = 3                                                             # raise it when iqdemod reads captures better: saved ones are read again
REREAD_S = 10.0                                                        # how long a dry run may spend on reading other cases' old captures again
STATES = ("waiting", "identified", "needs_ai", "solved", "dismissed")
OPEN = ("waiting", "needs_ai")


def ensure(c):
    c.execute("""CREATE TABLE IF NOT EXISTS unknown_signals (id INTEGER PRIMARY KEY AUTOINCREMENT, band TEXT, lo REAL, hi REAL, center REAL,
                 label TEXT, level REAL, steady INTEGER, first REAL, last REAL, seen INTEGER, state TEXT, tries INTEGER, next_try REAL,
                 result TEXT, rule_id INTEGER, note TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS unknown_caps (sid TEXT PRIMARY KEY, case_id INTEGER, ts REAL, device TEXT, features TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS learned_classifiers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, rule TEXT, case_id INTEGER,
                 created REAL)""")


COLS = ("id", "band", "lo", "hi", "center", "label", "level", "steady", "first", "last", "seen", "state", "tries", "next_try", "result", "rule_id", "note")


def _row(r):
    d = dict(zip(COLS, r)); d["steady"] = bool(d["steady"]); d["result"] = json.loads(d["result"]) if d["result"] else None
    return d


def cases(c, where="1", args=()):
    return [_row(r) for r in c.execute(f"SELECT {', '.join(COLS)} FROM unknown_signals WHERE {where} ORDER BY last DESC", args)]


def case(c, cid):
    r = cases(c, "id = ?", (int(cid),))
    if not r: raise ValueError(f"no unknown signal {cid} (see list_unknown_signals)")
    return r[0]


def _set(c, cid, **kw):
    c.execute(f"UPDATE unknown_signals SET {', '.join(k + ' = ?' for k in kw)} WHERE id = ?", (*kw.values(), cid))


# ---------------- noticing them ----------------
def is_unknown(d):
    """Does the classifier not know what this is? No name at all, or one guessed from the frequency alone: those end in "?",
    or say no more than "some remote or sensor" (guess)."""
    if d.get("decoded") or d.get("confidence") in ("decoded", "radio"): return False
    return bool(d.get("guess")) or d.get("confidence") == "possible" and \
        (d.get("kind") == "unknown_burst" or (d.get("kind") in ("known", "learned") and str(d.get("label", "")).endswith("?")))


def match_case(cs, lo, hi):
    """The case a detection at lo..hi belongs to: the nearest one whose centre is within their widths."""
    f = (lo + hi) / 2
    near = [k for k in cs if abs(k["center"] - f) <= max(0.6 * max(hi - lo, k["hi"] - k["lo"]), 0.012)]
    return min(near, key=lambda k: abs(k["center"] - f)) if near else None


def observe(c, band, boxes, now=None):
    """Open or refresh a case for every unknown signal among the last minutes' detections (classify_timeline boxes)."""
    now = now or time.time(); cs = cases(c); n_open = sum(k["state"] in OPEN for k in cs)
    # when the screen's noise was first recognised: signals on its frequencies that were captured before that get another look
    known = min(((k["result"] or {}).get("ts", now) for k in cs if k["state"] == "identified" and (k["result"] or {}).get("label") == SCREEN), default=0)
    for b in boxes:
        if b.get("src_band") or not (is_unknown(b) or b.get("case") or b.get("screen_line")) or b["t1"] < now - 300: continue
        k = match_case(cs, b["lo"], b["hi"]); lev = float(b.get("peak_db") or 10)
        if k:
            if b["t1"] <= k["last"]: continue
            kw = dict(last=b["t1"], seen=k["seen"] + 1)
            if k["state"] == "waiting" and lev > k["level"]:         # the strongest sighting measures it best
                kw.update(lo=b["lo"], hi=b["hi"], center=b["center"], level=lev, band=band, steady=int((b.get("duty") or 0) >= 0.95))
            if b.get("screen_line") and k["state"] == "needs_ai" and (k["result"] or {}).get("ts", now) < known: kw.update(state="waiting", next_try=0)
            _set(c, k["id"], **kw); k.update(kw); continue
        if n_open >= MAX_OPEN or (b.get("chunks", 1) < 2 and lev < 15 and not b.get("screen_line")): continue        # a faint one-off is as likely noise
        hop = next((h for h in HOPPING if h[0] <= b["center"] <= h[1]), None)
        if hop and (b.get("duty") or 0) < 0.5 and not b.get("screen_line") and \
           sum(k["state"] in OPEN and not k["steady"] and hop[0] <= k["center"] <= hop[1] for k in cs) >= HOP_OPEN: continue
        c.execute("INSERT INTO unknown_signals (band, lo, hi, center, label, level, steady, first, last, seen, state, tries, next_try) "
                  "VALUES (?,?,?,?,?,?,?,?,?,1,'waiting',0,0)",
                  (band, b["lo"], b["hi"], b["center"], b["label"], lev, int((b.get("duty") or 0) >= 0.95), b["t0"], b["t1"]))
        cs = cases(c); n_open += 1
    c.commit()


def annotate(dets, cs):
    """Tell detections what became of their case: its name once something identified it, else what the capture showed."""
    line = screen_lines(cs)
    for d in dets:
        if line and not d.get("decoded") and d.get("kind") in ("known", "unknown_burst", "learned") and line(d): d["screen_line"] = True
        if not is_unknown(d) and d.get("kind") != "learned" and not d.get("screen_line"): continue
        k = match_case(cs, d["lo"], d["hi"])
        if not k: continue
        d["case"] = k["id"]; R = k["result"] or {}
        if not is_unknown(d) and d.get("kind") != "learned":        # it has a name (pager, trunked radio...), but sits where the screen is heard
            if k["state"] == "waiting": d["evidence"] = f"{d.get('evidence', '')}. It may be this Pi's touchscreen: a capture is due to check"
            if R.get("label") != SCREEN: continue
        if k["state"] == "identified":
            d.update(label=R["label"], confidence="likely", guess=False)
            d["evidence"] = f"an I/Q capture at {k['center']:.3f} MHz identified it: {R['how']}. " + d.get("evidence", "")
        elif k["state"] == "needs_ai":
            d["evidence"] = f"{d.get('evidence', '')}. Captured, but no decoder knows it: {R.get('summary') or 'nothing measurable'} (unknown signal {k['id']})"
        elif k["state"] == "waiting":
            d["evidence"] = f"{d.get('evidence', '')}. Unknown signal {k['id']}: an I/Q capture is due the next time it shows"
    return dets


# ---------------- capturing them (in the scanner worker) ----------------
def due(c, band, f, x, now=None):
    """The case to capture right now: due a try, and visible in the sweep just made (x: its peak-hold, on the grid f)."""
    now = now or time.time()
    for k in sorted(cases(c, "state = 'waiting' AND band = ? AND next_try <= ?", (band, now)), key=lambda k: (k["tries"], -k["level"])):
        step = f[1] - f[0]; w = max(k["hi"] - k["lo"], step)
        on = np.abs(f - k["center"]) <= w / 2 + step / 2
        around = (np.abs(f - k["center"]) <= max(10 * w, 40 * step)) & ~(np.abs(f - k["center"]) <= w)
        if on.any() and around.any() and x[on].max() - np.median(x[around]) >= max(5.0, 0.5 * k["level"]): return k
    return None


def selection(k, bw_max):
    """The range to capture: the signal with room around it, no wider than one capture can be."""
    half = max(0.05, 0.75 * (k["hi"] - k["lo"]))
    if any(lo <= k["center"] <= hi for lo, hi in HOPPING): half = max(half, HOP_HALF)        # a sweep often shows one of the two tones only
    half = min(half, 0.4 * bw_max)
    return round(k["center"] - half, 4), round(k["center"] + half, 4)


def free_id(c, iq_dir, t):
    """A capture id nothing uses: not the page's request, an automatic one or a file. Call it with the write lock held
    (BEGIN IMMEDIATE) and keep that until the id is stored, because the page and every receiver's worker pick ids."""
    row = c.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone(); taken = (json.loads(row[0]) or {}).get("id") if row else None
    while True:
        sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
        if sid != taken and not c.execute("SELECT 1 FROM unknown_caps WHERE sid = ?", (sid,)).fetchone() and \
           not any(os.path.exists(os.path.join(iq_dir, sid + e)) for e in (".sigmf-data", ".json")): return sid
        t += 1


def request(c, k, bw_max, iq_dir, device):
    """An I/Q request like the page's (scanner.run_iq), marked as automatic. Its id is reserved in unknown_caps, and the case
    rests for 10 minutes: long enough for the analysis, and it comes round again if that never finishes."""
    now = time.time(); lo, hi = selection(k, bw_max)
    if not c.in_transaction: c.execute("BEGIN IMMEDIATE")
    sid = free_id(c, iq_dir, now)
    c.execute("INSERT INTO unknown_caps (sid, case_id, ts, device) VALUES (?,?,?,?)", (sid, k["id"], now, device))
    _set(c, k["id"], next_try=now + 600); c.commit()
    return dict(id=sid, ts=now, lo=lo, hi=hi, n=12, seconds=SECONDS[min(k["tries"], len(SECONDS) - 1)], device=device, state="queued", case=k["id"], auto=True,
                steady=k["steady"] or k["tries"] >= 2)


def release(c, q, retry=False):
    """An automatic capture came to nothing: free its id. retry: at the next sweep that shows the signal."""
    c.execute("DELETE FROM unknown_caps WHERE sid = ? AND features IS NULL", (q["id"],))
    if retry: _set(c, q["case"], next_try=0)
    c.commit()


def missed(c, cid, now=None):
    """The capture caught nothing: try again later."""
    k = case(c, cid)
    if k["state"] != "waiting": return
    _set(c, cid, tries=k["tries"] + 1, next_try=(now or time.time()) + BACKOFF[min(k["tries"], len(BACKOFF) - 1)]); c.commit()


# ---------------- working them out ----------------
FEATURES = ("mode", "snr_db", "center_mhz", "bandwidth_khz", "duration_us", "envelope_cv", "coding", "coding_note", "pulses", "pulse_widths_us",
            "gap_widths_us", "reset_gap_us", "symbol_rate_kbaud", "levels", "deviation_khz", "freqs_khz", "n_bits", "bits", "hex", "preamble",
            "sync_after_preamble", "packets", "note")


def _features(cap, d):
    f = {k: d[k] for k in FEATURES if d.get(k) is not None}; f["cap"] = cap; f["reader"] = READER
    if "bits" in f: f["bits"] = f["bits"][:512]; f["hex"] = f.get("hex", "")[:128]
    if "packets" in f: f["packets"] = [dict(p, bits=p["bits"][:512], hex=p["hex"][:128]) for p in f["packets"][:8]]
    return f


def tuning(res, lo, hi):
    """Centre and filter width to demodulate at: where most of the burst time inside the selection is."""
    G = [g for g in res.get("groups") or [] if g.get("inside", True) and lo <= g["center_mhz"] <= hi]
    if not G: return (lo + hi) / 2, (hi - lo) * 1e3
    g = max(G, key=lambda g: g["bursts"] * g["dur_us"][1] * 10 ** (g.get("snr_db", 0) / 10))          # the most energy: noise has many weak ones
    return g["center_mhz"], min(max(1.5 * g["bw_khz"], 50.0), (hi - lo) * 1e3)


def demodulate(iq_dir, sid, lo, hi, flex=()):
    """Demodulate the busiest segments of a capture. -> ([features], [rtl_433 decodes])"""
    import iqdemod
    S = iqdemod.load(iq_dir, sid); P = {p["i"]: p for p in S["res"].get("per_capture") or []}
    center, bw = tuning(S["res"], lo, hi); feats, decs = [], []
    for i in sorted(range(len(S["segs"])), key=lambda i: -(P.get(i) or {}).get("busy_pct", 0))[:MAX_SEGS]:
        try: d = iqdemod.demodulate(S, cap=i, center_mhz=center, bw_khz=bw, flex=flex)
        except iqdemod.DemodError: continue
        feats.append(_features(i, d))
        if isinstance(d.get("rtl_433"), list): decs += [dict(e, cap=i) for e in d["rtl_433"]]
    return feats, decs


def summarise(feats):
    """What the segments agree on: a line for people, and the packets seen most often."""
    good = [f for f in feats if f.get("mode") not in (None, "none")]
    if not good: return dict(summary="too weak to demodulate", segments=len(feats), usable=0, packets=[])
    mode = Counter(f["mode"] for f in good).most_common(1)[0][0]; same = [f for f in good if f["mode"] == mode]
    med = lambda k: round(float(np.median([f[k] for f in same if f.get(k)])), 2) if any(f.get(k) for f in same) else None
    seen = Counter()
    for f in same:
        for p in f.get("packets") or []:
            if p["n_bits"] >= 8: seen[(p["bits"], p["hex"], p["n_bits"])] += p.get("repeats", 1)
    out = dict(mode=mode, segments=len(feats), usable=len(good), packets=[dict(bits=b, hex=h, n_bits=nb, times=n) for (b, h, nb), n in seen.most_common(8)])
    if mode == "ook":
        import iqdemod
        coding = Counter(f["coding"] for f in same if f.get("coding")).most_common(1)
        widths = [w["us"] for f in same for w in f.get("pulse_widths_us") or [] if w["n"] >= 2]
        out.update(coding=coding[0][0] if coding else None, pulse_us=[round(m) for m, n in sorted(iqdemod._clusters(widths), key=lambda mn: -mn[1])[:4]],
                   symbol_rate_kbaud=med("symbol_rate_kbaud"))
        out["summary"] = f"on-off keyed, pulses of {' / '.join(map(str, sorted(out['pulse_us']))) or '?'} µs" + \
                         (f", {out['coding']}" if out["coding"] not in (None, "unknown") else ", no line code recognised")
    elif mode == "dqpsk":
        out.update(symbol_rate_kbaud=med("symbol_rate_kbaud"))
        out["summary"] = f"DQPSK, {out['symbol_rate_kbaud']:g} kbaud" if out["symbol_rate_kbaud"] else "DQPSK"
    elif mode == "fsk" and med("symbol_rate_kbaud"):
        out.update(levels=Counter(f.get("levels") for f in same).most_common(1)[0][0], symbol_rate_kbaud=med("symbol_rate_kbaud"), deviation_khz=med("deviation_khz"),
                   sync=[s for s, _ in Counter(f["sync_after_preamble"] for f in same if f.get("sync_after_preamble")).most_common(3)])
        out["summary"] = f"{out['levels']}-FSK, {out['symbol_rate_kbaud']:g} kbaud, ±{out['deviation_khz']:g} kHz"
    else: out["summary"] = "a steady tone or carrier, no data on it" if mode == "fsk" else "varying amplitude (OFDM, QAM or analogue), not on-off keyed"
    return out


def solid(d):
    """An rtl_433 decode that carries its own proof. Without a checksum a stray pattern can pass for some device."""
    return str(d.get("mic") or "").upper() in ("CRC", "CHECKSUM", "DIGEST")


def data_verdict(data):
    """What the scanner's own data decoders (datamodes/) read; they only report messages whose checksum is right."""
    if not data: return None
    m, n = Counter(d["model"] for d in data).most_common(1)[0]; d = next(d for d in data if d["model"] == m)
    return m, f"decoded {n} message(s) with a valid checksum: {d['summary']}"[:300]


def verdict(res, lo, hi, decs, slugs=()):
    """(label, how) if a decoder recognised the capture, else None. A resemblance (a guess from the shape) isn't enough."""
    own = [d for d in decs if solid(d) and d.get("model") not in slugs]
    if own:
        m, n = Counter(str(d["model"]) for d in own).most_common(1)[0]
        return m, f"rtl_433 decoded {n} message(s) with a valid checksum"
    v = res.get("verdict") or {}; f = (lo + hi) / 2; ism24 = 2400 <= f <= 2484
    if v.get("conf") == "decoded" and "Wi-Fi" not in v["label"]: return v["label"], v["why"]
    if v.get("conf") == "decoded" and (ism24 or f > 5000): return v["label"], v["why"]
    if v.get("conf") == "likely" and (v["label"].startswith(("LTE", "NR")) or (ism24 and v["label"].startswith(("IEEE 802.15.4", "Bluetooth", "Wi-Fi"))) or
                                      (f > 5000 and v["label"].startswith("Wi-Fi"))): return v["label"], v["why"]
    return None


SCREEN = "This Pi's touchscreen (interference)"
SENDING = (0.035, 0.130)                 # s after the logged start of a redraw: the picture is on its way to the display (measured: 0.033-0.040 to 0.13)
PIXEL_MHZ = 25 / 16                      # the display's pixel clock on a Pi 5 (25 MHz SPI, 16 bits each): its noise sits on the multiples


def levels(y, fs, t0):
    """One look at the band as screen_match takes it: (start, block length in s, mean power of each block)."""
    n = max(1, int(fs * 0.005)); m = len(y) // n
    if not m: n, m = len(y), 1
    return t0, n / fs, (np.abs(y[:n * m]) ** 2).reshape(m, n).mean(1).tolist()


def screen_match(looks, redraws):
    """Is it the Pi's own touchscreen? Each redraw sends the whole picture to the display, and a receiver beside it hears
    that. looks: levels() of every moment the receiver looked. The level while the picture is being sent is compared with the
    level at all other times, so it doesn't matter that brief pulses of something else come and go, or that the screen is weak.
    -> what was compared, with ok when it's louder in the redraws and hardly ever otherwise, far more often than chance would
    have it. That takes irregular redraws (screenctl.irregular): something that transmits every 1.5 s could keep in step with
    regular ones."""
    if not looks or not redraws: return None
    t = np.concatenate([a + d * (np.arange(len(p)) + 0.5) for a, d, p in looks]); p = np.concatenate([p for _, _, p in looks])
    w = np.concatenate([np.full(len(q), d) for _, d, q in looks]); o = np.argsort(t); t, p, w = t[o], p[o], w[o]
    r = np.sort(np.asarray(redraws, float)); r = r[(r >= t[0] - 0.5) & (r <= t[-1] + 0.5)]
    if not len(r): return None
    short = float(np.median([d * len(q) for _, d, q in looks])); need = 0.03 if short >= 0.005 else short / 2
    away = t - r[np.clip(np.searchsorted(r, t, "right") - 1, 0, None)]                      # since the last redraw began
    inside, clear = (away >= SENDING[0]) & (away <= SENDING[1]), (away < 0) | (away > 0.18)
    def means(which, group):
        """Mean level (dB) of each group of blocks that adds up to 30 ms or more (an ESP-SDR's looks are only 1 ms each: one is enough)."""
        k, i = np.unique(group[which], return_inverse=True); time_ = np.bincount(i, w[which]) if len(k) else np.zeros(0)
        return 10 * np.log10(np.maximum(np.bincount(i, (p * w)[which]) / np.maximum(time_, 1e-9), 1e-12))[time_ >= need] if len(k) else time_
    on, off = means(inside, np.searchsorted(r, t, "right")), means(clear, np.floor(t / 0.05).astype(int))
    if not len(on) or len(off) < 5: return dict(redraws=len(on), redraws_heard=0, other_moments=len(off), ok=False)
    rise = float(np.median(on) - np.median(off)); loud = float(np.median(off)) + max(1.5, 0.4 * rise)
    n, hit, other = len(on), int((on > loud).sum()), int((off > loud).sum())
    q = min(1.0, 1.5 * (other + 1) / (len(off) + 1))                                       # a redraw lasts longer than the 50 ms it's compared with
    chance = sum(math.comb(n, i) * q ** i * (1 - q) ** (n - i) for i in range(hit, n + 1)); i = np.arange(len(r))
    uneven = len(r) >= 4 and float(np.std(r - np.polyval(np.polyfit(i, r, 1), i))) > 0.1
    return dict(redraws=n, redraws_heard=hit, other_moments=len(off), loud_at_other_moments=other, rise_db=round(rise, 1), chance=float(f"{chance:.2g}"),
                ok=uneven and hit >= 3 and hit >= 0.7 * n and q < 0.2 and chance < 0.005)


def screen_lines(cs):
    """Once a capture has shown the screen's noise at one frequency: a test for the others it is heard on, or None. The noise
    sits on multiples of the pixel clock, as this receiver's crystal reads them. Being on one proves nothing; it's worth a capture."""
    off = []
    for k in cs:
        if k["state"] == "identified" and (k["result"] or {}).get("label") == SCREEN:
            off.append(k["center"] / (max(1, round(k["center"] / PIXEL_MHZ)) * PIXEL_MHZ) - 1)
    off = [o for o in off if abs(o) < 1e-4]
    if not off: return None
    step = PIXEL_MHZ * (1 + float(np.median(off)))
    return lambda d: d.get("duty", 1) < 0.5 and abs(d["center"] - round(d["center"] / step) * step) <= min(max(0.004, (d["hi"] - d["lo"]) / 2), 0.015)


def screen_undecided(looks, redraws):
    """Could it be the screen, with too few redraws so far to be sure?"""
    m = screen_match(looks, redraws)
    return bool(m) and not m["ok"] and m["redraws"] < 8 and m["redraws_heard"] >= 0.5 * m["redraws"]


def finish(c, q, res, iq_dir):
    """A case's capture has been analysed (decoder process): try everything on it and settle the case's state."""
    k = case(c, q["case"]); R = rules(c); lo, hi = q["lo"], q["hi"]; flexed = [r for r in R if r["rule"].get("flex")]
    feats, decs = demodulate(iq_dir, q["id"], lo, hi, [flex_spec(r["rule"]) for r in flexed])
    c.execute("INSERT OR REPLACE INTO unknown_caps VALUES (?,?,?,?,?)", (q["id"], k["id"], q["ts"], q.get("device"), json.dumps(feats)))
    S = summarise(feats); slugs = {slug(r["rule"]["name"]) for r in flexed}
    out = dict(S, sid=q["id"], ts=q["ts"], shape=(res.get("verdict") or {}).get("label"),
               rtl_433_unproven=sorted({str(d.get("model")) for d in decs if not solid(d) and d.get("model") not in slugs}) or None)
    hit = next((r for r in R if covers(r["rule"], k["center"]) and (r["rule"].get("iq") or r["rule"].get("flex")) and judge(r["rule"], feats, decs)["ok"]), None)
    v = data_verdict(q.get("data")) or verdict(res, lo, hi, decs, slugs); kw = dict(tries=k["tries"] + 1)
    scr = screen_match(q["looks"], q["redraws"]) if q.get("looks") else None
    if scr: out["screen"] = scr
    if scr and scr["ok"] and not v: v = SCREEN, f"{scr['redraws_heard']} of {scr['redraws']} redraws of the screen were heard, {scr['rise_db']:g} dB up, and only {scr['loud_at_other_moments']} of {scr['other_moments']} other moments were as loud"
    if v: out.update(label=v[0], how=v[1])
    durs = [g["dur_us"][1] for g in res.get("groups") or [] if g["center_mhz"] == tuning(res, lo, hi)[0]]
    if out["summary"].startswith("a steady tone") and durs and durs[0] < 0.5 * (res.get("cap_us") or 0):
        out["summary"] = f"bursts of about {durs[0]:.0f} µs, too short or too wide to read any data"
    if k["state"] not in ("solved", "dismissed"):                 # a person or an assistant has settled those
        if v: kw["state"] = "identified"
        elif hit: kw.update(state="solved", rule_id=hit["id"])
        elif not S["usable"]: kw["next_try"] = time.time() + BACKOFF[min(k["tries"], len(BACKOFF) - 1)]
        else: kw["state"] = "needs_ai"
    if not S["usable"] and not v and not hit:
        old = k["result"] or {}
        if old.get("usable") or old.get("label"): out = old                          # an earlier capture showed more
        elif k["state"] == "needs_ai": kw["state"] = "waiting"
    _set(c, k["id"], result=json.dumps(out, default=str), **kw); c.commit()
    if decs:                                                       # known devices show up as decoded, like the listener's finds
        from receivers import rtl433
        import cars
        L = [dict(d, ts=q["ts"], freq_mhz=k["center"]) for d in decs if solid(d) or d.get("model") in slugs]
        cars.heard(c, k["band"], L, 0)                             # first, as in scanner.listen_store; a capture isn't time spent listening
        rtl433.store(c, q.get("device"), k["band"], L, source="rtl_433")
    evict(c, iq_dir)


# ---------------- learned classifiers ----------------
IQ_KEYS = {"modulation", "coding", "pulse_us", "gap_us", "symbol_rate_kbaud", "deviation_khz", "bits_contain", "min_bits", "max_bits", "tolerance"}
SWEEP_KEYS = {"lo", "hi", "min_width_khz", "max_width_khz", "min_duty", "max_duty"}


def slug(name):
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:60]


def _num(d, k, lo, hi):
    try: v = float(d[k])
    except (TypeError, ValueError): raise ValueError(f"{k}: a number")
    if not lo <= v <= hi: raise ValueError(f"{k} must be {lo:g}-{hi:g}")
    return v


def check_rule(r):
    """A classifier as given (JSON) -> cleaned, or ValueError saying what's wrong."""
    if not isinstance(r, dict): raise ValueError("rule: an object with name and sweep, and iq and/or flex")
    if set(r) - {"name", "about", "sweep", "iq", "flex"}: raise ValueError("unknown key in rule: " + ", ".join(sorted(set(r) - {"name", "about", "sweep", "iq", "flex"})))
    name = re.sub(r"[<>&\"\x00-\x1f]", "", str(r.get("name") or "")).strip()[:60]
    if not slug(name): raise ValueError("name: what the signal is, up to 60 characters")
    out = dict(name=name, about=re.sub(r"[<>\x00-\x08]", "", str(r.get("about") or ""))[:1000])
    s = r.get("sweep")
    if not isinstance(s, dict) or "lo" not in s or "hi" not in s: raise ValueError("sweep: an object with lo and hi, the MHz range this signal is found in")
    if set(s) - SWEEP_KEYS: raise ValueError("sweep takes " + ", ".join(sorted(SWEEP_KEYS)))
    lim = dict(lo=(0, 1e4), hi=(0, 1e4), min_width_khz=(0, 1e6), max_width_khz=(0, 1e6), min_duty=(0, 1), max_duty=(0, 1))
    out["sweep"] = {k: _num(s, k, *lim[k]) for k in s if s[k] is not None}
    if not out["sweep"]["lo"] < out["sweep"]["hi"]: raise ValueError("sweep: lo must be below hi")
    if r.get("iq"):
        q = r["iq"]
        if not isinstance(q, dict) or set(q) - IQ_KEYS: raise ValueError("iq takes " + ", ".join(sorted(IQ_KEYS)))
        o = {}
        if q.get("modulation") not in ("ook", "fsk", "dqpsk"): raise ValueError("iq.modulation: ook, fsk or dqpsk")
        o["modulation"] = q["modulation"]
        if q.get("coding"):
            if q["coding"] not in ("PWM", "PPM", "NRZ"): raise ValueError("iq.coding: PWM, PPM or NRZ")
            o["coding"] = q["coding"]
        for k in ("pulse_us", "gap_us"):
            if q.get(k):
                if not isinstance(q[k], list) or len(q[k]) > 8: raise ValueError(f"iq.{k}: a list of up to 8 widths")
                o[k] = [_num({k: v}, k, 0.1, 1e6) for v in q[k]]
        for k, a, b in (("symbol_rate_kbaud", 0.001, 1e5), ("deviation_khz", 0.01, 1e5), ("min_bits", 0, 4096), ("max_bits", 0, 4096), ("tolerance", 0.01, 0.5)):
            if q.get(k) is not None: o[k] = _num(q, k, a, b)
        if q.get("bits_contain"):
            if not re.fullmatch(r"[01]{4,256}", str(q["bits_contain"])): raise ValueError("iq.bits_contain: 4-256 characters of 0 and 1")
            o["bits_contain"] = str(q["bits_contain"])
        if not set(o) - {"modulation", "tolerance"}: raise ValueError("iq: the modulation alone fits far too much; add pulse_us, symbol_rate_kbaud, bits_contain...")
        out["iq"] = o
    if r.get("flex"):
        x = str(r["flex"]).strip()
        if len(x) > 500 or not re.fullmatch(r"[A-Za-z0-9_=,.:<>@{}|~+ \-]+", x): raise ValueError("flex: an rtl_433 -X spec, e.g. m=OOK_PWM,s=225,l=415,r=4000,bits>=40,get=@0:{8}:id")
        out["flex"] = ",".join(p for p in x.split(",") if not re.match(r"\s*(n|name)\s*=", p))          # it's named after the classifier
        _try_flex(flex_spec(out))
    return out


def flex_spec(rule):
    return f"n={slug(rule['name'])},{rule['flex']}"


def _try_flex(spec):
    """Have rtl_433 parse the spec: a bad one would stop every other decoder too."""
    from receivers import rtl433
    if not rtl433.available(): raise ValueError("flex needs rtl_433, which isn't installed here")
    p = subprocess.run([rtl433.binary(), "-r", "cu8:-", "-s", "250000", "-F", "json", "-X", spec], input=b"\x80" * 65536, capture_output=True, timeout=20)
    if p.returncode:
        why = [ln for ln in p.stderr.decode(errors="replace").splitlines() if "flex" in ln.lower()]
        raise ValueError("rtl_433 refuses the flex spec: " + (why[0] if why else p.stderr.decode(errors="replace")[-200:]))


def covers(rule, f):
    return rule["sweep"]["lo"] <= f <= rule["sweep"]["hi"]


def rules(c):
    """[{id, name, rule, case_id, created, confirmed: [MHz where a capture matched it]}]"""
    ok = {}
    for rid, f in c.execute("SELECT rule_id, center FROM unknown_signals WHERE state = 'solved' AND rule_id IS NOT NULL"): ok.setdefault(rid, []).append(f)
    return [dict(id=i, name=n, rule=json.loads(r), case_id=k, created=t, confirmed=ok.get(i, []))
            for i, n, r, k, t in c.execute("SELECT id, name, rule, case_id, created FROM learned_classifiers ORDER BY id")]


WIDTHS_SHARE = 0.6                       # a rule's widths must account for most of a burst: noise has a few pulses of every width


def segment_misfit(q, f):
    """Why one demodulated segment doesn't fit a rule's iq part, or None if it does."""
    tol = q.get("tolerance", 0.15); near = lambda a, b: abs(a - b) <= tol * b
    if f.get("mode") != q["modulation"]: return f"it demodulates as {f.get('mode')}"
    if q.get("coding") and f.get("coding") != q["coding"]: return f"line code {f.get('coding')}"
    for k, have in (("pulse_us", "pulse_widths_us"), ("gap_us", "gap_widths_us")):
        for w in q.get(k) or []:
            if not any(near(h["us"], w) for h in f.get(have) or []): return f"no {w:g} us {k[:-3]} (it has {', '.join(str(h['us']) for h in f.get(have) or []) or 'none'})"
        if q.get(k):
            n = sum(h["n"] for h in f[have]); fit = sum(h["n"] for h in f[have] if any(near(h["us"], w) for w in q[k]))
            if fit < WIDTHS_SHARE * n: return f"only {100 * fit // n}% of its {k[:-3]}s have the widths listed"
    for k in ("symbol_rate_kbaud", "deviation_khz"):
        if q.get(k) and not (f.get(k) and near(f[k], q[k])): return f"{k} {f.get(k)}"
    bits = [(p["bits"], p["n_bits"]) for p in (f.get("packets") or []) + ([f] if f.get("bits") else [])]      # bits is cut short, n_bits isn't
    if any(q.get(k) is not None for k in ("bits_contain", "min_bits", "max_bits")) and \
       not any(q.get("bits_contain", "") in b and q.get("min_bits", 0) <= n <= q.get("max_bits", 1e9) for b, n in bits): return "no packet with those bits"
    return None


def judge(rule, feats, decs):
    """Does a capture fit a classifier? Two segments have to (or the only usable one): one alone can be chance. Not when it
    has the 20 or more fixed bits the rule asks for: then one is enough, and the others may be something else on the air."""
    usable = [f for f in feats if f.get("mode") not in (None, "none")]; why = {}; need = 1 if len((rule.get("iq") or {}).get("bits_contain") or "") >= 20 else 2
    fit = {f["cap"] for f in usable}
    if rule.get("iq"):
        why = {f["cap"]: segment_misfit(rule["iq"], f) for f in usable}; fit = {i for i, w in why.items() if w is None}
    read = [d for d in decs if d.get("model") == slug(rule["name"])]
    if rule.get("flex"): fit &= {d["cap"] for d in read}
    return dict(ok=bool(fit) and len(fit) >= min(need, len(usable)), segments_usable=len(usable), segments_matched=len(fit),
                misfits=dict(Counter(w for w in why.values() if w).most_common(4)) or None,
                decoded=[{a: b for a, b in d.items() if a not in ("time", "mod", "freq", "rssi", "snr", "noise")} for d in read[:8]] or None)


def captures(c, iq_dir, cid):
    return [dict(sid=s, ts=t, device=d, features=json.loads(f), samples_kept=os.path.exists(os.path.join(iq_dir, s + ".sigmf-data")))
            for s, t, d, f in c.execute("SELECT sid, ts, device, features FROM unknown_caps WHERE case_id = ? AND features IS NOT NULL ORDER BY ts DESC", (cid,))]


def reread(c, iq_dir, p):
    """A capture's features as today's demodulator reads them, if an older one did and the samples are still there."""
    if not p["samples_kept"] or all(f.get("reader") == READER for f in p["features"] or [{}]): return p["features"]
    try:
        with open(os.path.join(iq_dir, p["sid"] + ".json")) as f: j = json.load(f)
        feats = demodulate(iq_dir, p["sid"], j["lo"], j["hi"])[0] or p["features"]
    except (OSError, ValueError, KeyError): return p["features"]
    c.execute("UPDATE unknown_caps SET features = ? WHERE sid = ?", (json.dumps([dict(f, reader=READER) for f in feats]), p["sid"])); c.commit()
    return feats


def try_rule(c, iq_dir, rule, k, until=None):
    """Run a (checked) classifier against a case's captures: {ok, captures: [judge()...]}. until: no captures are read again after this time."""
    out = []
    for p in captures(c, iq_dir, k["id"])[:3]:
        feats, decs = reread(c, iq_dir, p) if rule.get("iq") and not rule.get("flex") and (until is None or time.time() < until) else p["features"], []
        if rule.get("flex"):
            if not p["samples_kept"]: continue
            with open(os.path.join(iq_dir, p["sid"] + ".json")) as f: j = json.load(f)
            feats, decs = demodulate(iq_dir, p["sid"], j["lo"], j["hi"], [flex_spec(rule)])
        out.append(dict(capture=p["sid"], **judge(rule, feats, decs)))
    return dict(ok=any(o["ok"] for o in out), captures=out)


def test_rule(c, iq_dir, rule, cid=None):
    """Dry run: against its own case, and against every other case, which it should leave alone unless they're the same thing."""
    rule = check_rule(rule); out = dict(rule=rule)
    checks = bool(rule.get("iq") or rule.get("flex"))
    if cid is not None:
        k = case(c, cid)
        out["case"] = dict(id=k["id"], in_range=covers(rule, k["center"]), **(try_rule(c, iq_dir, rule, k) if checks else dict(ok=True, captures=[])))
        out["fits"] = out["case"]["in_range"] and out["case"]["ok"]
    if checks:
        others = [k for k in cases(c) if k["id"] != cid and covers(rule, k["center"])][:40]
        until = time.time() + REREAD_S
        out["other_cases_matched"] = [dict(id=k["id"], center=k["center"], state=k["state"]) for k in others if try_rule(c, iq_dir, rule, k, until)["ok"]]
        out["other_cases_checked"] = len(others)
    else: out["note"] = "no iq or flex part: it can only go by frequency and shape, so its finds stay \"possible\" with a question mark"
    return out


def save_rule(c, iq_dir, rule, cid=None):
    """Add a classifier. It has to fit the case it was made for; other open cases that fit are solved with it."""
    t = test_rule(c, iq_dir, rule, cid); rule = t["rule"]
    if cid is not None and not t["fits"]:
        raise ValueError("it doesn't fit that signal's captures, so it wasn't saved: " + json.dumps(t["case"], default=str)[:600])
    if any(slug(r["name"]) == slug(rule["name"]) for r in rules(c)): raise ValueError(f"there is already a classifier called {rule['name']} (delete_classifier first to replace it)")
    rid = c.execute("INSERT INTO learned_classifiers (name, rule, case_id, created) VALUES (?,?,?,?)", (rule["name"], json.dumps(rule), cid, time.time())).lastrowid
    solved = [cid] if cid is not None else []
    solved += [o["id"] for o in t.get("other_cases_matched", []) if o["state"] in OPEN]
    for i in solved: _set(c, i, state="solved", rule_id=rid)
    c.commit()
    return dict(id=rid, name=rule["name"], solved_cases=solved, rule=rule)


def delete_rule(c, rid):
    n = c.execute("DELETE FROM learned_classifiers WHERE id = ?", (int(rid),)).rowcount
    if not n: raise ValueError(f"no learned classifier {rid}")
    c.execute("UPDATE unknown_signals SET state = CASE WHEN result IS NULL THEN 'waiting' ELSE 'needs_ai' END, rule_id = NULL WHERE rule_id = ?", (int(rid),))
    c.commit()
    return dict(ok=True)


def set_state(c, cid, state, note=None):
    """A person's or an assistant's word on a case: dismiss it, or put it back in the queue for a new capture."""
    if state not in ("dismissed", "waiting"): raise ValueError("state: dismissed, or waiting to have it captured again")
    k = case(c, cid)
    _set(c, k["id"], state=state, rule_id=None, note=str(note)[:500] if note else k["note"], **(dict(tries=0, next_try=0) if state == "waiting" else {})); c.commit()
    return case(c, cid)


# ---------------- housekeeping ----------------
def _remove(iq_dir, sid):
    for ext in (".json", ".sigmf-meta", ".sigmf-data"):
        try: os.remove(os.path.join(iq_dir, sid + ext))
        except OSError: pass


def evict(c, iq_dir, keep=None):
    """Keep the samples of the newest `keep` case captures; those nobody still has to look at go first. Measurements stay."""
    keep = KEEP if keep is None else keep
    rows = [r for r in c.execute("SELECT u.sid, s.state FROM unknown_caps u LEFT JOIN unknown_signals s ON s.id = u.case_id ORDER BY u.ts DESC")
            if os.path.exists(os.path.join(iq_dir, r[0] + ".sigmf-data"))]
    rows.sort(key=lambda r: r[1] not in ("needs_ai", "solved"))                         # stable: newest first within each
    for sid, _ in rows[keep:]: _remove(iq_dir, sid)


def prune(c, iq_dir, cut):
    """Forget cases not heard since `cut`, with their captures. Solved and dismissed ones stay: they're decisions."""
    for (cid,) in c.execute("SELECT id FROM unknown_signals WHERE last < ? AND state NOT IN ('solved', 'dismissed')", (cut,)).fetchall():
        for (sid,) in c.execute("SELECT sid FROM unknown_caps WHERE case_id = ?", (cid,)).fetchall(): _remove(iq_dir, sid)
        c.execute("DELETE FROM unknown_caps WHERE case_id = ?", (cid,)); c.execute("DELETE FROM unknown_signals WHERE id = ?", (cid,))
    c.commit()
