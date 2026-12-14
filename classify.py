#!/usr/bin/env python3
"""Spectral signal classifier for air-scanner.

Works on the stored sweeps (per-sweep average and peak-hold spectra on a fixed frequency grid) and
labels what is probably on the air, using the "fingerprints" of each technology:

  Wi-Fi OFDM (g/n/ac/ax)  ~17-18 MHz flat-topped block centred on 2407+5n MHz, sharp shoulders
  Wi-Fi DSSS (11b)        22 MHz, peaked in the middle
  BLE advertising         narrow (2 MHz) bursts at exactly 2402 / 2426 / 2480 MHz
  Bluetooth hopping       1-2 MHz bursts landing at many different frequencies over time
  Zigbee / Thread         2 MHz bursts fixed at 2405+5k MHz
  Continuous carrier      energy that never drops between packets (narrow = carrier, wide = video/jammer)
  Microwave oven          broad rise around 2440-2475 MHz for a few minutes, bursty
  ESP32 internal spur     narrow, perfectly steady line at n x 40 MHz
  DECT                    narrow carriers on the DECT channel grid
  Cellular (n41)          wide, continuous block (LTE/NR downlink)
  Wi-Fi 5 GHz             20 MHz channels on the 5000+5n grid, grouped into 40/80/160 MHz channels when neighbouring
                          20 MHz slices light up together in the same sweeps; matched against your APs' radios

Levels are relative dB, so every rule is relative to the measured noise floor or to neighbouring bins.
Results are labelled high / likely / possible. They are heuristics, not packet decodes.
"""
import numpy as np

BLE_ADV = {37: 2402.0, 38: 2426.0, 39: 2480.0}
WIFI_CH = {c: 2407.0 + 5 * c for c in range(1, 14)}
ZIGBEE_CH = {k: 2405.0 + 5 * (k - 11) for k in range(11, 27)}
SPURS = [n * 40.0 for n in range(45, 75)]           # ESP32 40 MHz crystal harmonics
SPURS48 = [n * 48.0 for n in range(45, 56)] + [n * 48.0 for n in range(106, 124)]   # ESP32-C5 48 MHz crystal harmonics
import os, json
CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
       149, 153, 157, 161, 165, 169, 173, 177]
FC5 = lambda c: 5000.0 + 5 * c
DFS5 = set(range(52, 65, 4)) | set(range(100, 145, 4))
BLOCKS5 = {160: [(36, 64), (100, 128), (149, 177)],
           80: [(36, 48), (52, 64), (100, 112), (116, 128), (132, 144), (149, 161), (165, 177)],
           40: [(a, a + 4) for a in (36, 44, 52, 60, 100, 108, 116, 124, 132, 140, 149, 157, 165, 173)]}
def _ap_radios():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ap_radios.json")) as f:
            return {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    except Exception:
        return {}
def _unii(c):
    return "UNII-1" if c <= 48 else "UNII-2A" if c <= 64 else "UNII-2C" if c <= 144 else "UNII-3" if c <= 165 else "UNII-4"
def _span(a, b):
    return [c for c in CH5 if a <= c <= b]
DECT_US = [1921.536 + 1.728 * n for n in range(5)]
DECT_EU = [1881.792 + 1.728 * n for n in range(10)]

COLORS = {"wifi": "#2563eb", "wifi_dsss": "#0891b2", "ble_adv": "#db2777", "bt_hop": "#9333ea",
          "zigbee": "#16a34a", "cw": "#dc2626", "wideband": "#ea580c", "microwave": "#b45309",
          "spur": "#64748b", "dect": "#7c3aed", "cell": "#0369a1", "unknown_burst": "#a16207",
          "halow": "#0ea5e9", "comb": "#b91c1c", "hop": "#65a30d", "meter": "#4d7c0f", "lora": "#84cc16", "known": "#475569"}


def lin(db):
    return 10.0 ** (np.asarray(db, float) / 10.0)


class Grid:
    def __init__(self, f_lo, step, n):
        self.f = f_lo + np.arange(n) * step
        self.step = step

    def idx(self, f):
        return int(round((f - self.f[0]) / self.step))

    def sl(self, lo, hi):
        a = max(0, self.idx(lo)); b = min(len(self.f), self.idx(hi) + 1)
        return slice(a, max(a, b))

    def has(self, lo, hi):
        return lo >= self.f[0] - 1e-6 and hi <= self.f[-1] + 1e-6


def _ring(g, arr, fc, inner, outer):
    """Median of arr over an annulus inner..outer MHz around fc (both sides)."""
    vals = []
    for a, b in ((fc - outer, fc - inner), (fc + inner, fc + outer)):
        s = g.sl(a, b)
        if s.stop > s.start:
            vals.append(arr[s])
    return float(np.median(np.concatenate(vals))) if vals else float("nan")


def _peak(g, arr, fc, tol):
    s = g.sl(fc - tol, fc + tol)
    if s.stop <= s.start:
        return float("nan"), fc
    i = s.start + int(np.argmax(arr[s]))
    return float(arr[i]), float(g.f[i])


def _width3db(g, arr, fpk, maxw=6.0):
    i = g.idx(fpk); top = arr[i]; lo = hi = i
    while lo > 0 and arr[lo - 1] > top - 3 and (i - lo) * g.step < maxw: lo -= 1
    while hi < len(arr) - 1 and arr[hi + 1] > top - 3 and (hi - i) * g.step < maxw: hi += 1
    return (hi - lo + 1) * g.step


def _det(kind, label, lo, hi, conf, evidence, **kw):
    d = dict(kind=kind, label=label, lo=round(float(lo), 3), hi=round(float(hi), 3),
             center=round((float(lo) + float(hi)) / 2, 3), confidence=conf, evidence=evidence,
             color=COLORS.get(kind, "#6b7280"))
    d.update({k: (round(v, 3) if isinstance(v, float) else v) for k, v in kw.items()})
    return d


def classify(mean, mx, f_lo, step, ts=None, band="wifi", aps=None):
    """mean, mx: arrays (sweeps x bins) of dB. Returns dict(floor, detections=[...])."""
    M = np.asarray(mean, float); X = np.asarray(mx, float)
    if M.ndim != 2 or M.shape[0] < 3:
        return dict(floor=None, detections=[], sweeps=int(M.shape[0]) if M.ndim == 2 else 0)
    g = Grid(f_lo, step, M.shape[1])
    floor = float(np.percentile(M, 10))
    m_med = np.median(M, 0); m_p5 = np.percentile(M, 5, 0); m_p90 = np.percentile(M, 90, 0)
    x_med = np.median(X, 0); x_p90 = np.percentile(X, 90, 0)
    burst = np.median(X - M, 0)                       # peak-to-average: high = packets, low = continuous
    dets, claimed = [], []
    # the built-in logic knows 2.4 GHz, 5 GHz, DECT and n41; anything else goes to generic_band()
    generic = band not in ("wifi", "wifi5", "dect", "n41", "focus") or (band == "focus" and not (1850 <= f_lo and g.f[-1] <= 2900) and not 5100 <= f_lo)
    if generic and band == "focus": band = "focus_generic"

    def claim(lo, hi): claimed.append((lo, hi))
    def is_claimed(lo, hi, frac=0.5):
        for a, b in claimed:
            ov = min(hi, b) - max(lo, a)
            if ov > frac * (hi - lo): return True
        return False

    # ---------- ESP32 self-spurs (steady narrow lines at n x 40 MHz) ----------
    for fs in (SPURS48 if band == "wifi5" else SPURS + SPURS48):
        if not g.has(fs - 2, fs + 2): continue
        pk, fpk = _peak(g, m_p5, fs, 0.5)
        ring = _ring(g, m_p5, fs, 1.5, 4.0)
        steady_line = float(np.median(burst[g.sl(fs - 0.4, fs + 0.4)])) <= 6
        if pk - ring >= 6 and steady_line and (band != "wifi" or abs(fs - BLE_ADV[39]) > 1):
            xt = 48 if fs in SPURS48 and (fs not in SPURS or band == "wifi5") else 40
            dets.append(_det("spur", "Receiver's own spur (ignore)", fs - 0.5, fs + 0.5, "high",
                             f"steady narrow line {pk - ring:.0f} dB above its surroundings at {fs:.0f} MHz "
                             f"({xt} MHz crystal harmonic of the {'ESP32-C5' if xt == 48 else 'ESP32'})"))
            claim(fs - 0.6, fs + 0.6)

    if band in ("wifi", "focus"):
        # ---------- BLE advertising channels ----------
        ble_hits = []
        for ch, fc in BLE_ADV.items():
            if not g.has(fc - 1, fc + 1): continue
            pk, fpk = _peak(g, m_med, fc, 0.7)
            ring = _ring(g, m_med, fc, 2.0, 5.0)
            exc = pk - ring
            if exc >= 4 and abs(fpk - fc) <= 0.7:
                w = _width3db(g, m_med, fpk)
                per = X[:, g.sl(fc - 0.7, fc + 0.7)].max(1) - np.array([_ring(g, X[i], fc, 2.0, 5.0) for i in range(X.shape[0])])
                seen = float((per >= 4).mean())
                if w <= 3.2:
                    ble_hits.append((ch, fc, exc, w, seen))
        for ch, fc, exc, w, seen in ble_hits:
            conf = "high" if len(ble_hits) >= 2 and exc >= 6 else "likely" if exc >= 5 else "possible"
            note = " (also a Zigbee ch 26 / ESP32 spur frequency)" if ch == 39 else ""
            dets.append(_det("ble_adv", f"BLE advertising ch {ch}", fc - 1, fc + 1, conf,
                             f"narrow {w:.1f} MHz burst stack {exc:.0f} dB above its neighbours, in {seen*100:.0f}% of sweeps; "
                             f"{len(ble_hits)} of the 3 advertising channels show it{note}", seen_pct=round(seen * 100)))
            claim(fc - 1.2, fc + 1.2)

        # ---------- Wi-Fi channels ----------
        # Greedy fit of standard 802.11 OFDM channel shapes (spectral-mask templates) to the typical
        # peak-hold spectrum, BLE bins masked. Overlapping channels are nearly interchangeable to a
        # receiver with this resolution, so these labels are conservative; the raw-I/Q OFDM test
        # (rawcap) confirms individual channels.
        f = g.f; keep = np.ones_like(f, bool)
        for b in BLE_ADV.values(): keep &= np.abs(f - b) > 1.6
        y = x_med; bl = lin(y)
        def tmpl(fc):
            a = np.abs(f - fc); return lin(np.interp(a, [0, 8.5, 9.5, 11, 20, 30, 60], [0, 0, -8, -20, -28, -40, -60]))
        def fit(cols):
            A = np.c_[np.array([tmpl(fc) for fc in cols]).T if cols else np.zeros((len(f), 0)), np.ones_like(f)]
            x, *_ = np.linalg.lstsq(A[keep], bl[keep], rcond=None)
            if (x < 0).any(): return 1e9, x
            r = 10 * np.log10(np.maximum(A[keep] @ x, 1e-12)) - y[keep]
            return float(np.sqrt(np.mean(r ** 2))), x
        sel, gains = [], []
        cur, _ = fit([])
        while len(sel) < 4:
            best = None
            for c, fc in WIFI_CH.items():
                if c in sel or not g.has(fc - 10, fc + 10): continue
                r, x = fit([WIFI_CH[k] for k in sel] + [fc])
                if best is None or r < best[0]: best = (r, c)
            if best is None or cur - best[0] < 0.2: break
            gains.append(cur - best[0]); sel.append(best[1]); cur = best[0]
        if sel:
            _, x = fit([WIFI_CH[k] for k in sel])
            for c, gain, amp in zip(sel, gains, x[:-1]):
                fc = WIFI_CH[c]; over = 10 * np.log10(1 + amp / x[-1])
                conf = "likely" if gain >= 0.5 and over >= 4 else "possible"
                dets.append(_det("wifi", f"Wi-Fi ch {c} (OFDM)", fc - 10, fc + 10, conf,
                                 f"a 20 MHz 802.11 channel shape centred on {fc:.0f} MHz explains the spectrum best "
                                 f"({over:.0f} dB over the floor). Overlapping channels are hard to tell apart at this "
                                 f"resolution — see the raw-capture OFDM check for confirmation", channel=c, level_db=round(over, 1)))
                claim(fc - 9, fc + 9)
        wide = float(np.median(burst[g.sl(2403, 2478)])) if g.has(2403, 2478) else 0
        busy = float(np.median(m_med[g.sl(2403, 2478)]) - floor) if g.has(2403, 2478) else 0
        if 10 <= wide <= 25 and busy >= 3:
            dets.append(_det("wifi", "Packet traffic across the band (Wi-Fi / Bluetooth)", 2402, 2482, "likely",
                             f"the band is bursty everywhere (peaks {wide:.0f} dB over the average) and {busy:.0f} dB over the "
                             f"quietest level — typical of many overlapping Wi-Fi networks"))

        # ---------- Zigbee / Thread (fixed 2 MHz bursts on the 802.15.4 grid) ----------
        for k, fc in ZIGBEE_CH.items():
            if not g.has(fc - 5, fc + 5) or any(abs(fc - b) < 1.5 for b in BLE_ADV.values()): continue
            pk, fpk = _peak(g, x_med, fc, 0.6)
            ring = _ring(g, x_med, fc, 2.0, 4.5)
            if pk - ring >= 6 and abs(fpk - fc) <= 0.6 and _width3db(g, x_med, fpk) <= 3.0:
                per = X[:, g.sl(fc - 0.6, fc + 0.6)].max(1) - np.array([_ring(g, X[i], fc, 2.0, 4.5) for i in range(X.shape[0])])
                seen = float((per >= 6).mean())
                if seen >= 0.2:
                    dets.append(_det("zigbee", f"Zigbee / Thread ch {k}?", fc - 1, fc + 1, "likely" if seen >= 0.4 else "possible",
                                     f"recurring 2 MHz burst {pk - ring:.0f} dB above neighbours at {fc:.0f} MHz (802.15.4 ch {k}) in {seen*100:.0f}% of sweeps",
                                     seen_pct=round(seen * 100)))
                    claim(fc - 1.2, fc + 1.2)

        # ---------- Bluetooth frequency hopping ----------
        slots = {}
        n_sw = X.shape[0]
        Xp = np.pad(X, ((0, 0), (10, 10)), mode="edge")
        BASE = np.median(np.lib.stride_tricks.sliding_window_view(Xp, 21, axis=1), axis=-1)
        for i in range(n_sw):
            row = X[i]
            ex = row - BASE[i]
            for j in np.where(ex >= 9)[0]:
                fj = g.f[j]
                if fj < 2401 or fj > 2481 or any(abs(fj - b) < 1.6 for b in BLE_ADV.values()): continue
                if j > 0 and ex[j - 1] >= 9: continue                     # count each peak once
                k = int(round(fj))
                slots[k] = slots.get(k, 0) + 1
        distinct = len(slots)
        rare = sum(1 for v in slots.values() if v <= max(2, 0.2 * n_sw))
        if distinct >= 15 and rare >= 0.6 * distinct:
            conf = "likely" if distinct >= 30 else "possible"
            dets.append(_det("bt_hop", "Bluetooth hopping (Classic or BLE connections)", 2402, 2480, conf,
                             f"short narrow bursts landed on {distinct} different 1 MHz slots across the band in {n_sw} sweeps, "
                             f"each only occasionally — the pattern of frequency hopping", slots=distinct))

        # ---------- microwave oven (broad, bursty rise around 2440-2475 for minutes) ----------
        if g.has(2440, 2475) and ts is not None and len(ts) >= 20:
            lvl = np.median(M[:, g.sl(2440, 2475)], 1)
            base = np.median(lvl)
            hot = lvl - base >= 6
            runs, start = [], None
            for i, h in enumerate(hot):
                if h and start is None: start = i
                if (not h or i == len(hot) - 1) and start is not None:
                    end = i if not h else i + 1
                    if end - start >= 5: runs.append((start, end))
                    start = None
            for a, b in runs:
                dur = ts[b - 1] - ts[a]
                if 10 <= dur <= 30 * 60:
                    dets.append(_det("microwave", "Possible microwave oven", 2440, 2475, "possible",
                                     f"the whole 2440–2475 MHz region rose {float(np.median(lvl[a:b]) - base):.0f} dB for {dur/60:.1f} min",
                                     t0=float(ts[a]), t1=float(ts[b - 1])))

    # ---------- Wi-Fi 5 GHz ----------
    if band == "wifi5":
        # Compare peak-hold with peak-hold: noise alone peaks ~8-10 dB above its own average, so the reference is the
        # peak-hold level of the quietest channels, not the average-level floor.
        occ = {}
        chx = {c: float(np.median(x_med[g.sl(FC5(c) - 8, FC5(c) + 8)])) for c in CH5 if g.has(FC5(c) - 9, FC5(c) + 9)}
        ref = float(np.percentile(list(chx.values()), 15)) if chx else floor
        quiet_ref = min(chx.values()) if chx else floor
        for c in CH5:
            fc = FC5(c)
            if c not in chx: continue
            sl = g.sl(fc - 8, fc + 8)
            exc = chx[c] - ref                                             # typical peak-hold level over the quiet channels
            per = X[:, sl].max(1) - ref                                    # per-sweep peak
            seen = float((per >= 6).mean())
            avg = float(10 * np.log10(np.mean(lin(m_med[sl]))) - floor)
            quiet = float(np.median(m_p5[sl]))                             # level in the quietest sweeps: beacons keep the primary up
            occ[c] = dict(exc=exc, seen=seen, avg=avg, per=per, peak=float(np.percentile(per, 90)), quiet=quiet)
        on = {c for c, o in occ.items() if o["exc"] >= 5 or (o["seen"] >= 0.6 and o["exc"] >= 4)}
        aps = aps or _ap_radios(); used = set()      # live AP channels from the radio survey when available
        def coherent(chs):
            """Do the 20 MHz slices light up together sweep by sweep (one wide transmitter), not independently?
            Uninformative when they are busy in almost every sweep, so that counts as coherent."""
            if len(chs) < 2 or min(occ[c]["seen"] for c in chs) >= 0.8: return 1.0
            P = np.array([occ[c]["per"] for c in chs])
            if P.std(1).min() < 0.5: return 1.0
            cc = np.corrcoef(P); return float(cc[np.triu_indices(len(chs), 1)].mean())
        for width in (160, 80, 40):
            for a, b in BLOCKS5[width]:
                chs = _span(a, b)
                if any(c not in occ for c in chs) or any(c in used for c in chs): continue
                if not all(c in on for c in chs): continue
                lv = sorted(occ[c]["exc"] for c in chs)
                coh = coherent(chs)
                # the primary carries the beacons and is usually much stronger; the other slices should look alike
                rest = lv[:-1] if len(lv) > 2 else lv
                if min(lv) < 5 or max(rest) - min(rest) > 12 or coh < 0.3: continue
                prim = max(chs, key=lambda c: occ[c]["quiet"])
                ap = [n for n, r in aps.items() if r.get("5g") and r["5g"][1] == width and a <= r["5g"][0] <= b]
                lvl = float(np.mean(lv)); seen = float(np.mean([occ[c]["seen"] for c in chs]))
                conf = "high" if ap and lvl >= 5 else "likely" if lvl >= 6 and seen >= 0.4 and coh >= 0.5 else "possible"
                dfs = any(c in DFS5 for c in chs)
                lab = f"Wi-Fi {width} MHz · ch {a}–{b}" + (f" ({', '.join(ap)})" if ap else "")
                ev = (f"{len(chs)} neighbouring 20 MHz channels ({', '.join(map(str, chs))}) are all busy, {min(lv):.0f}–{max(lv):.0f} dB over the "
                      f"quietest channels, in {seen*100:.0f}% of sweeps: one {width} MHz channel. "
                      f"Primary channel probably {prim} (it stays up even in the quietest sweeps: beacons only go out on the primary). {_unii(a)}"
                      + (", DFS: the AP must watch for radar and leave if it hears it" if dfs else "")
                      + (f". Matches the radio of your AP {', '.join(ap)} (ch {aps[ap[0]]['5g'][0]}, {width} MHz)" if ap else ""))
                dets.append(_det("wifi", lab, FC5(a) - 10, FC5(b) + 10, conf, ev, channel=prim, width=width,
                                 channels=chs, dfs=dfs, ap=ap or None, level_db=round(lvl, 1), seen_pct=round(seen * 100)))
                used |= set(chs); claim(FC5(a) - 10, FC5(b) + 10)
        def spill(c):
            """A weak channel right next to a much stronger one that moves with it: leakage, not a network."""
            for nb in (c - 4, c + 4):
                if nb in occ and nb in on and occ[nb]["exc"] - occ[c]["exc"] >= 12:
                    P = np.array([occ[nb]["per"], occ[c]["per"]])
                    if P.std(1).min() < 0.5 or np.corrcoef(P)[0, 1] >= 0.5: return nb
            return None
        for c in sorted(on - used):
            o = occ[c]
            nb = spill(c)
            if nb is not None:
                for d in dets:
                    if d["kind"] == "wifi" and d["lo"] <= FC5(nb) <= d["hi"]:
                        d["evidence"] += f". It's strong enough to leak into channel {c} ({occ[nb]['exc'] - o['exc']:.0f} dB weaker, moving with it)"
                        break
                continue
            ap = [n for n, r in aps.items() if r.get("5g") and r["5g"][0] == c and r["5g"][1] == 20]
            conf = "high" if ap else "likely" if o["exc"] >= 8 and o["seen"] >= 0.5 else "possible"
            dets.append(_det("wifi", f"Wi-Fi ch {c} · 20 MHz" + (f" ({', '.join(ap)})" if ap else ""), FC5(c) - 10, FC5(c) + 10, conf,
                             f"20 MHz channel {c} ({FC5(c):.0f} MHz, {_unii(c)}{', DFS' if c in DFS5 else ''}) is busy: "
                             f"{o['exc']:.0f} dB over the floor, packets in {o['seen']*100:.0f}% of sweeps. Its neighbours don't move with it, "
                             f"so it's a 20 MHz network (or the 20 MHz primary of a wider one that's mostly idle)",
                             channel=c, width=20, dfs=c in DFS5, level_db=round(o["exc"], 1), seen_pct=round(o["seen"] * 100)))
            claim(FC5(c) - 10, FC5(c) + 10)
        for n_, r in aps.items():                      # an AP we know about that the spectrum doesn't show
            if not r.get("5g"): continue
            c, w = r["5g"]
            if c in occ and not any(d.get("ap") and n_ in d["ap"] for d in dets):
                nm = n_ if n_.lower().endswith(" ap") else n_ + " AP"
                hit = next((d for d in dets if d["kind"] == "wifi" and d["lo"] <= FC5(c) <= d["hi"]), None)
                if hit:          # it's there, but the spectrum doesn't show its full width (idle sub-channels, or a neighbour on top)
                    hit["label"] += f" · {nm}?"; hit["ap"] = [n_]
                    hit["evidence"] += (f". Your AP {n_}'s 5 GHz radio is on channel {c} at {w} MHz: the rest of its width is "
                                        f"quiet most of the time (wide channels only use all of it for big transfers) or shared with a neighbour")
                elif occ[c]["exc"] < 5:
                    dets.append(_det("wifi", f"{nm} · ch {c} / {w} MHz not seen", FC5(c) - 10, FC5(c) + 10, "possible",
                                     f"Your AP {n_}'s 5 GHz radio is on channel {c} at {w} MHz, but that channel is only "
                                     f"{occ[c]['exc']:.0f} dB over the quietest channels here: the AP may be far away, behind walls, or idle"))
        if g.has(5600, 5650):
            sl = g.sl(5600, 5650)
            if float(np.median(burst[sl])) >= 12 and not is_claimed(5600, 5650, 0.3):
                dets.append(_det("unknown_burst", "Pulsed energy near 5.6 GHz (weather radar band?)", 5600, 5650, "possible",
                                 "short, strong peaks with a low average in 5600–5650 MHz, where TDWR weather radars operate"))

    # ---------- continuous energy (never drops between packets) ----------
    steady = (m_p5 - floor >= 10) & (burst <= 5) & (not generic)   # generic bands: generic_band() handles steady signals
    j = 0
    while j < len(steady):
        if steady[j]:
            k = j
            while k + 1 < len(steady) and steady[k + 1]: k += 1
            lo, hi = g.f[j] - step / 2, g.f[k] + step / 2
            if not is_claimed(lo, hi, 0.3):
                lvl = float(np.max(m_p5[j:k + 1]) - floor)
                if hi - lo <= 1.5:
                    dets.append(_det("cw", "Continuous narrowband carrier", lo, hi, "likely" if band == "wifi" else "possible",
                                     f"always on: {lvl:.0f} dB over the floor even in the quietest sweeps, and peaks barely exceed the average"
                                     + ("" if band == "wifi" else ". Steady lines outside Wi-Fi are often the ESP32's own spurs — a real "
                                        "transmitter changes strength when you move the scanner, a spur doesn't")))
                elif hi - lo >= 4 and band != "n41":
                    dets.append(_det("wideband", "Continuous wideband signal (wireless HDMI / video sender?)" if band == "wifi5"
                                     else "Continuous wideband signal (video sender, camera, jammer?)", lo, hi, "likely",
                                     f"{hi - lo:.0f} MHz wide and always on ({lvl:.0f} dB over the floor), unlike Wi-Fi which comes and goes"))
            j = k + 1
        else:
            j += 1

    # ---------- DECT ----------
    if band == "dect":
        for name, grid in (("US DECT 6.0", DECT_US), ("EU DECT", DECT_EU)):
            for i, fc in enumerate(grid):
                if not g.has(fc - 3, fc + 3) or is_claimed(fc - 0.5, fc + 0.5): continue
                pk, fpk = _peak(g, x_med, fc, 0.4)
                ring = _ring(g, x_med, fc, 1.2, 3.0)
                if pk - ring >= 6:
                    per = X[:, g.sl(fc - 0.4, fc + 0.4)].max(1) - np.array([_ring(g, X[r], fc, 1.2, 3.0) for r in range(X.shape[0])])
                    seen = float((per >= 6).mean())
                    if seen >= 0.3:
                        # EU channels are numbered down from 1897.344 MHz (ch 0) in 1.728 MHz steps; US DECT 6.0 has 5 carriers
                        lab = f"EU DECT ch {9 - i} · {fc:.3f} MHz" if name == "EU DECT" else f"US DECT 6.0 carrier {i + 1} of 5 · {fc:.3f} MHz"
                        dets.append(_det("dect", lab, fc - 0.85, fc + 0.85, "likely" if seen >= 0.6 else "possible",
                                         f"narrow burst {pk - ring:.0f} dB above neighbours on the {name} grid ({fc:.3f} MHz) in {seen*100:.0f}% of sweeps — a base station beacon",
                                         seen_pct=round(seen * 100)))

    # ---------- cellular carriers ----------
    if band == "n41":
        hi_lvl = (m_med - floor >= 6) & (burst <= 9)
        j = 0
        while j < len(hi_lvl):
            if hi_lvl[j]:
                k = j
                while k + 1 < len(hi_lvl) and hi_lvl[k + 1]: k += 1
                lo, hi = g.f[j], g.f[k]
                if hi - lo >= 8:
                    conf = "possible" if lo < 2546 else "likely"
                    w = hi - lo + g.step
                    snap = min((5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 100), key=lambda x: abs(x - w))
                    tech = "5G NR carrier" if snap > 20 else "LTE or 5G NR carrier"
                    dets.append(_det("cell", f"{tech} ≈{snap} MHz · {lo:.0f}–{hi:.0f} MHz", lo, hi, conf,
                                     f"wide block {float(np.median(m_med[j:k + 1]) - floor):.0f} dB over the floor that stays up between sweeps (TDD downlink); "
                                     f"measured {w:.0f} MHz, nearest standard width {snap} MHz" + (" — wider than any LTE carrier, so 5G NR" if snap > 20 else "")
                                     + ("; the lowest n41 segment also picks up Wi-Fi bleed, so treat with caution" if lo < 2546 else "")))
                j = k + 1
            else:
                j += 1

    # ---------- anything else bursty and strong that nothing above explains ----------
    if band in ("focus", "dect", "n41", "wifi5"):
        ex = x_med - np.array([np.median(x_med[max(0, j - 15):j + 16]) for j in range(len(x_med))])
        hot = np.where(ex >= 10)[0]
        runs = np.split(hot, np.where(np.diff(hot) > 2)[0] + 1) if len(hot) else []
        for r in runs:
            fa, fb = float(g.f[r[0]]) - step / 2, float(g.f[r[-1]]) + step / 2
            fpk = float(g.f[r[np.argmax(ex[r])]])
            if is_claimed(fa, fb) or any(abs(fpk - d["center"]) < 1 for d in dets): continue
            w = fb - fa
            dets.append(_det("unknown_burst", "Unidentified bursty signal" + (f" · {w:.1f} MHz wide" if w >= 1.5 else ""), fa, fb, "possible",
                             f"peaks {float(ex[r].max()):.0f} dB above its neighbours at {fpk:.2f} MHz" + (f", {w:.1f} MHz wide" if w >= 1.5 else "")))
            claim(fa - 0.5, fb + 0.5)

    # ---------- 902-928 MHz: hopping networks (meters, LoRa) and Wi-Fi HaLow, before the generic pass ----------
    if generic and g.f[0] < 928 and g.f[-1] > 902 and g.step < 0.1:
        for d in ism900(g, M, X):
            dets.append(d); claim(d["lo"], d["hi"]) if d.get("claim", True) else None
    # ---------- HF: evenly spaced combs from switch-mode supplies (house noise) ----------
    if generic and g.f[-1] <= 65 and g.f[-1] - g.f[0] >= 0.3:
        for d in hf_comb(g, M):
            for t in d.get("teeth", []): claim(t - 1.5 * g.step, t + 1.5 * g.step)     # one finding, not 40 "carriers"
            dets.append(d)
    # ---------- bands without a classifier of their own (sub-GHz ISM, ADS-B, a focus range away from 2.4 GHz) ----------
    if generic:
        dets += generic_band(g, M, X, band, is_claimed)
    # ---------- plugin classifiers (receivers.CLASSIFIERS) ----------
    try:
        import receivers
        for fn in receivers.CLASSIFIERS.get(band, []):
            for d in fn(M, X, g.f, ts) or []:
                dets.append(_det(d.get("kind", "plugin"), d["label"], d["lo"], d["hi"], d.get("confidence", "possible"), d.get("evidence", ""),
                                 **{k: v for k, v in d.items() if k not in ("kind", "label", "lo", "hi", "confidence", "evidence")}))
    except Exception as e:
        dets.append(_det("error", "A plugin classifier failed", g.f[0], g.f[-1], "possible", str(e)))

    order = {"high": 0, "likely": 1, "possible": 2}
    dets.sort(key=lambda d: (order.get(d["confidence"], 3), d["lo"]))
    import media
    media.tag(dets, band)
    return dict(floor=round(floor, 1), sweeps=int(M.shape[0]), detections=dets)


HALOW_W = (1.0, 2.0, 4.0, 8.0, 16.0)


def ism900(g, M, X, thr=12.0):
    """902-928 MHz: what a single sweep can't show. A frequency-hopping network lights a different narrow channel each
    time it transmits, so over many sweeps it appears as many slots, each lit now and then. Their grid and widths tell
    utility-meter broadcasts (Itron ERT: narrow, 910-920 MHz), LoRa/Meshtastic (125 kHz chirps on LoRaWAN's 200 kHz grid)
    and smart-meter mesh networks (hopping the whole band) apart. Wi-Fi HaLow (802.11ah) shows as bursty, flat-topped
    1/2/4/8/16 MHz OFDM blocks."""
    out = []
    sel = (g.f >= 902) & (g.f <= 928)
    if M.shape[0] < 5 or sel.sum() < 20: return out
    f = g.f[sel]; Xs = X[:, sel]; step = g.step
    base_r = np.median(Xs, 1, keepdims=True)                  # each sweep's own peak-hold noise level: peak-hold noise
    hot = Xs - base_r >= thr                                   # sits well above the average spectrum's (sweeps x bins).
    # 12 dB: on a real RTL-SDR, ~0.2% of noise bins reach 8 dB over the row median, enough to fake a hopping pattern
    duty = hot.mean(0)
    # --- wide flat bursty blocks: HaLow ---
    wide_runs = []
    for row in range(hot.shape[0]):
        h = np.where(hot[row])[0]
        if not len(h): continue
        for r in np.split(h, np.where(np.diff(h) > 1)[0] + 1):
            w = (r[-1] - r[0] + 1) * step
            if w >= 0.8:
                flat = float(np.std(Xs[row, r[len(r) // 8: len(r) - len(r) // 8 or None]]))
                wide_runs.append((f[r[0]] - step / 2, f[r[-1]] + step / 2, w, flat))
    if wide_runs:
        # group by centre (within 0.5 MHz) and width class
        groups = {}
        for a, b, w, flat in wide_runs:
            cls = min(HALOW_W, key=lambda c: abs(np.log2(w / c)))
            key = (round((a + b) / 2 / 0.5) * 0.5, cls)
            groups.setdefault(key, []).append((a, b, w, flat))
        for (c, cls), rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            n = len(rs); dty = n / M.shape[0]
            flat = float(np.median([r[3] for r in rs])); w = float(np.median([r[2] for r in rs]))
            if dty > 0.9 or n < 2: continue                  # always on: not packet Wi-Fi (handled by the generic pass)
            fits = abs(np.log2(w / cls)) < 0.35 and flat < 4
            out.append(_det("halow", f"Wi-Fi HaLow (802.11ah) · {cls:g} MHz channel" if fits else f"Wideband bursts · {w:.1f} MHz",
                            c - w / 2, c + w / 2, "likely" if fits and n >= 3 else "possible",
                            f"{n} bursts {w:.2f} MHz wide around {c:.1f} MHz in {dty * 100:.0f}% of sweeps, "
                            f"{'flat-topped like OFDM' if flat < 4 else 'uneven top'} (±{flat:.1f} dB)"
                            + ("; HaLow uses 1, 2, 4, 8 or 16 MHz channels in 902-928 MHz" if fits else ""),
                            duty=round(dty, 2)))
    # --- narrow intermittent slots: hopping ---
    narrow = []
    for row in range(hot.shape[0]):
        h = np.where(hot[row])[0]
        if not len(h): continue
        for r in np.split(h, np.where(np.diff(h) > 1)[0] + 1):
            w = (r[-1] - r[0] + 1) * step
            if w <= 0.4: narrow.append((float(f[r[0]] + f[r[-1]]) / 2, w))      # the burst's centre: flat chirps have no peak bin
    if len(narrow) < 8: return out
    cen = np.array([c for c, _ in narrow]); wid = np.array([w for _, w in narrow])
    q = max(step, 0.025)
    slots, counts = np.unique(np.round(cen / q) * q, return_counts=True)
    steady = {float(s_) for s_ in slots if duty[np.argmin(np.abs(f - s_))] > 0.6}      # always-on carriers aren't hops
    hop = np.array([s_ for s_ in slots if float(s_) not in steady])
    if len(hop) < 8 or hop.max() - hop.min() < 2.0: return out
    d = np.diff(np.sort(hop)); d = d[d > q * 0.5]
    spacing = float(np.median(d)) if len(d) else 0.0
    w_med = float(np.median(wid))
    lora_grid = np.mean(np.abs(((hop - 902.3) / 0.2) - np.round((hop - 902.3) / 0.2)) < 0.2)
    in_ert = np.mean((hop >= 909.8) & (hop <= 920.2))
    lo_, hi_ = float(hop.min()) - w_med, float(hop.max()) + w_med
    ev = (f"{len(hop)} different channels lit {len(cen)} times over {M.shape[0]} sweeps, {hop.min():.2f}-{hop.max():.2f} MHz, "
          f"each about {w_med * 1000:.0f} kHz wide, typical spacing {spacing * 1000:.0f} kHz")
    if lora_grid > 0.7 and 0.08 <= w_med <= 0.25:
        out.append(_det("lora", "LoRa / LoRaWAN / Meshtastic (hopping on the 200 kHz grid)", lo_, hi_, "likely",
                        ev + "; on LoRaWAN's US uplink grid (902.3 + 0.2 n MHz) with 125 kHz chirp widths"))
    elif in_ert > 0.8 and w_med <= 0.15:
        out.append(_det("meter", "Utility meters: ERT-style broadcasts (910-920 MHz)", lo_, hi_, "likely",
                        ev + "; narrow bursts hopping 910-920 MHz are what Itron ERT gas, water and electric meters send "
                        "(rtl_433 decodes them: SCM, SCM+, IDM)"))
    else:
        out.append(_det("hop", "Frequency-hopping network (likely a smart-meter mesh)", lo_, hi_, "likely" if len(hop) >= 15 else "possible",
                        ev + "; meter mesh networks (Itron, Landis+Gyr Gridstream, Aclara) hop across 902-928 MHz like "
                        "this. Capture one and use demodulate for its FSK rate and deviation"))
    return out


BROADCAST_HF = [(0.52, 1.71), (5.9, 6.2), (7.2, 7.45), (9.4, 9.9), (11.6, 12.1), (13.57, 13.87), (15.1, 15.8), (17.48, 17.9), (21.45, 21.85)]


def hf_comb(g, M, over=6.0, min_teeth=8):
    """Switch-mode power supplies (phone chargers, LED drivers, solar inverters, PC supplies) radiate harmonics of their
    switching frequency: peaks evenly spaced across HF, usually tens to hundreds of kHz apart. Find the spacing that puts
    the most average-spectrum peaks on one grid. Broadcast stations sit on 5/9/10 kHz grids too, so a comb that falls
    mostly inside the broadcast bands doesn't count."""
    avg = np.median(M, 0); n = len(avg)
    if n < 64: return []
    w = 31
    pad = np.pad(avg, w // 2, mode="edge")
    base = np.median(np.lib.stride_tricks.sliding_window_view(pad, w), 1)[:n]
    ex = avg - base
    pk = [i for i in range(2, n - 2) if ex[i] >= over and avg[i] == avg[i - 2:i + 3].max()]
    if len(pk) < min_teeth: return []
    f = g.f[np.array(pk)]
    # candidate spacings: averaged over 1..6 teeth (the bin grid rounds single gaps), then refined by a line fit
    cands = {round(float(np.median((f[m:] - f[:-m]) / m)), 5) for m in range(1, 7) if len(f) > m}
    cands |= set(np.round(np.diff(f), 4).tolist())
    best = None
    for sp in cands:
        if not 0.004 <= sp <= 1.0: continue
        for _ in range(3):
            tol = max(g.step * 0.75, sp * 0.03)
            nidx = np.round((f - f[0]) / sp); on = np.abs(f - f[0] - nidx * sp) <= tol
            if on.sum() < 3: break
            A = np.vstack([nidx[on], np.ones(on.sum())]).T
            sp_new, c0 = np.linalg.lstsq(A, f[on], rcond=None)[0]
            if not 0.004 <= sp_new <= 1.0: break
            sp = float(sp_new)
        tol = max(g.step * 0.75, sp * 0.03)
        nidx = np.round((f - f[0]) / sp); on = np.abs(f - f[0] - nidx * sp) <= tol
        k = int(on.sum())
        if k >= min_teeth and len(np.unique(nidx[on])) >= min_teeth and (best is None or k > best[1] or (k == best[1] and sp > best[0])):
            best = (float(sp), k, f[on])
    if not best: return []
    sp, k, teeth = best
    in_bc = np.mean([any(a <= x <= b for a, b in BROADCAST_HF) for x in teeth])
    if in_bc > 0.7 or teeth.max() - teeth.min() < 6 * sp: return []
    return [_det("comb", f"Switch-mode supply harmonics every {sp * 1000:.1f} kHz (house noise)", float(teeth.min()) - sp / 2,
                 float(teeth.max()) + sp / 2, "likely" if k >= 15 else "possible",
                 f"{k} peaks spaced {sp * 1000:.1f} kHz apart from {teeth.min():.3f} to {teeth.max():.3f} MHz: the harmonics of "
                 f"something switching at {sp * 1000:.1f} kHz (a charger, LED driver, inverter or PC supply). Unplug suspects "
                 "one at a time and watch it disappear; an active loop antenna can be turned to null it.", teeth=[round(float(t), 4) for t in teeth])]


def _fmt_w(w):
    return f"{w * 1000:.0f} kHz" if w < 1 else f"{w:.2f} MHz"


def _split_peaks(r, p, chan, step, dip=6.0):
    """Split a run of hot bins (indices r into profile p) into one run per signal: at the lowest point between two
    peaks, when it's `dip` dB below both. Peaks closer than a channel (chan MHz; 3 bins if 0) count as one. Busy bands
    (FM, NOAA weather, airband) have no quiet gaps between neighbouring signals, only dips."""
    if len(r) < 5: return [r]
    v = p[r]; sep = max(2, int(round((chan or 3 * step) / step)))
    w = max(1, sep // 3); sm = np.convolve(v, np.ones(w) / w, "same") if w > 1 else v
    pk = [i for i in range(len(sm)) if sm[i] == sm[max(0, i - sep // 2): i + sep // 2 + 1].max() and
          (i == 0 or sm[i] > sm[i - 1] or i == len(sm) - 1 or sm[i] > sm[i + 1])]
    kept = []                                          # one peak per channel: the stronger wins
    for i in pk:
        if kept and i - kept[-1] < sep:
            if sm[i] > sm[kept[-1]]: kept[-1] = i
        else: kept.append(i)
    cuts = []
    for a, b in zip(kept, kept[1:]):
        m = a + int(np.argmin(sm[a:b + 1]))
        if sm[m] < min(sm[a], sm[b]) - dip: cuts.append(m)
    if not cuts: return [r]
    parts = np.split(r, cuts)
    return [x for x in parts if len(x)]


def us_tv_channel(f):
    """US TV channel for a frequency in MHz (ATSC), or None."""
    for lo, first, last in ((54, 2, 4), (76, 5, 6), (174, 7, 13), (470, 14, 36)):
        n = first + int((f - lo) // 6)
        if first <= n <= last and lo <= f: return n
    return None


def _fill(label, fpk, fc):
    """known-signal label templates: {f} peak frequency (MHz), {tvch} US TV channel."""
    if "{" not in label: return label
    try: return label.format(f=fpk, khz=fpk * 1000, tvch=us_tv_channel(fc) or "?")
    except (KeyError, IndexError, ValueError): return label


def generic_band(g, M, X, band, is_claimed=lambda a, b: False):
    """Signals in any band, from the sweeps alone: strong peaks over the band's floor, with width, duty cycle and whether
    they're steady or bursty, labelled from the band's table of expected signals (bands.BANDS[band]["known"])."""
    import bands as BD
    known = (BD.BANDS.get(band) or {}).get("known") or []
    step = g.step
    # The floor is measured on the peak-hold spectrum, the one being thresholded: on a real RTL-SDR peak-hold noise sits
    # 10-14 dB above the average spectrum's floor, which made whole busy bands (FM, NOAA) look like one signal.
    base = float(np.percentile(np.median(X, 0), 20))
    x_p90 = np.percentile(X, 90, 0)
    # Sensors, remotes and meters send a few ms every 30-60 s, so a sweep catches them now and then (one in ten, or
    # fewer). A bin that's well over the floor in several sweeps is a signal too, even if not in 10% of them.
    n = X.shape[0]
    hits = (X - base >= 10).sum(0)
    bursty = hits >= max(2, int(np.ceil(0.03 * n)))
    x_hi = np.percentile(X, 100 - min(50.0, 100.0 * max(2, int(np.ceil(0.03 * n))) / n), 0)   # level reached in those sweeps
    prof = np.where(bursty, np.maximum(x_p90, x_hi), x_p90)
    hot = np.where((x_p90 - base >= 8) | bursty)[0]
    if not len(hot): return []
    noise_papr = float(np.median(X - M))
    runs = [s_ for r in np.split(hot, np.where(np.diff(hot) > 2)[0] + 1)
            for s_ in _split_peaks(r, prof, (BD.BANDS.get(band) or {}).get("chan") or 0, step)]
    out = []
    for r in runs:
        fa, fb = float(g.f[r[0]]) - step / 2, float(g.f[r[-1]]) + step / 2
        if is_claimed(fa, fb): continue
        k = r[np.argmax(prof[r])]; fpk = float(g.f[k]); pk = float(prof[k] - base)
        on = (X[:, r].max(1) - base >= 8).mean()                     # fraction of sweeps it shows up in
        if pk < 8: continue
        papr = float(np.median(X[:, r].max(1) - M[:, r].max(1)))    # peak-hold vs average: high = bursts
        steady = papr <= max(3.0, noise_papr + 0.5) and on > 0.9     # relative to noise: peak-hold noise sits 3-5 dB up
        w = fb - fa
        hit = next((kn for kn in known if kn[0] - step <= fpk <= kn[1] + step), None)
        if hit:
            label, conf = _fill(hit[2], fpk, (fa + fb) / 2), "likely" if on > 0.05 else "possible"
            ev = f"{hit[3]}; " if len(hit) > 3 and hit[3] else ""
        elif steady and w <= max(0.05, 4 * step):
            label, conf, ev = "Continuous narrowband carrier", "likely", ""
        else:
            label, conf, ev = "Unidentified signal" + (" (bursts)" if not steady else ""), "possible", ""
        ev += (f"{pk:.0f} dB over the band's floor at {fpk:.3f} MHz, {_fmt_w(w)} wide, "
               + ("steady" if steady else f"bursty (peaks {papr:.0f} dB above the average)") + f", in {on * 100:.0f}% of sweeps")
        out.append(_det("cw" if label.startswith("Continuous") else "known" if hit else "unknown_burst", label, fa, fb, conf, ev,
                        peak_db=round(pk, 1), duty=round(float(on), 2)))
    out.sort(key=lambda d: -d["peak_db"])
    return out[:12]


if __name__ == "__main__":
    import sys, json
    z = np.load(sys.argv[1])
    r = classify(z["mean"], z["max"], 2398.0, 0.3125, z["ts"])
    print(json.dumps(r, indent=1))
