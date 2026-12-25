#!/usr/bin/env python3
"""Analyse a dwell of raw I/Q captures on a user-chosen frequency range (ESP Air Scanner "Capture I/Q").

Given N short captures (the ESP-SDR burst engine delivers ~16 k samples per capture) centred on the selection, this:
  * finds bursts (power above the noise floor) inside the selected range,
  * measures each burst: duration, SNR, occupied bandwidth and centre, envelope (constant = FSK/MSK/GFSK family,
    varying = OFDM/QAM/noise-like), instantaneous-frequency levels (FSK deviation, 2/4-level), symbol rate, chirps,
    OFDM cyclic-prefix signatures (Wi-Fi 802.11a/g/n/ac, Wi-Fi 6, LTE/NR),
  * groups similar bursts and names the likely technology,
  * runs the protocol decoders that apply (802.11 OFDM / DSSS, BLE advertising, IEEE 802.15.4, DECT),
  * builds spectrogram / per-capture spectrum images for the page,
  * writes the samples as SigMF (ci8) so they open in inspectrum, URH, GNU Radio, SDR++, etc.
"""
import json, time, base64
import numpy as np

def _movavg(a, n):
    n = max(1, int(n)); c = np.cumsum(np.insert(a, 0, 0.0))
    out = (c[n:] - c[:-n]) / n
    return np.concatenate([out, np.full(n - 1, out[-1] if len(out) else 0.0)])

def _segments(on, min_len, bridge):
    """Runs of True, bridging gaps shorter than `bridge`, at least `min_len` long."""
    idx = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(np.int8), [0]])))
    segs = [[a, b] for a, b in zip(idx[0::2], idx[1::2])]
    out = []
    for s in segs:
        if out and s[0] - out[-1][1] < bridge: out[-1][1] = s[1]
        else: out.append(s)
    return [(a, b) for a, b in out if b - a >= min_len]

def _lowpass(x, fs, bw):
    X = np.fft.fft(x); f = np.fft.fftfreq(len(x), 1 / fs)
    X[np.abs(f) > bw / 2] = 0
    return np.fft.ifft(X)

def _kmeans1d(v, k, it=12):
    c = np.percentile(v, np.linspace(10, 90, k))
    for _ in range(it):
        lab = np.argmin(np.abs(v[:, None] - c[None, :]), 1)
        for j in range(k):
            if np.any(lab == j): c[j] = v[lab == j].mean()
    lab = np.argmin(np.abs(v[:, None] - c[None, :]), 1)
    resid = np.sqrt(np.mean((v - c[lab]) ** 2))
    return np.sort(c), resid

def _cp_metric(x, fs, tu, tcp):
    L = int(round(tu * fs)); C = max(4, int(round(tcp * fs)))
    if len(x) < L + C + 10: return 0.0
    p = x[:-L] * np.conj(x[L:])
    c = np.abs(_movavg(p, C)); e = np.sqrt(_movavg(np.abs(x[:-L]) ** 2, C) * _movavg(np.abs(x[L:]) ** 2, C)) + 1e-12
    return float(np.percentile(c / e, 99))

CP_SETS = [("Wi-Fi OFDM (802.11a/g/n/ac)", 3.2e-6, 0.8e-6, 20e6), ("Wi-Fi 6 (802.11ax HE)", 12.8e-6, 0.8e-6, 20e6),
           ("LTE / NR (15 kHz)", 66.67e-6, 4.69e-6, 1.4e6), ("NR (30 kHz)", 33.33e-6, 2.34e-6, 5e6)]

def burst_features(y, fs, a, b, noise):
    """Features of one burst y[a:b] (already channelised to the selection, 0 Hz = selection centre)."""
    z = y[a:b]; n = len(z)
    f = dict(start=int(a), n=int(n), dur_us=round(n / fs * 1e6, 2), fs=fs)
    pw = np.mean(np.abs(z) ** 2); f["snr_db"] = round(float(10 * np.log10(pw / max(noise, 1e-12))), 1)
    # occupied bandwidth (99 % power) and centre
    N = 1 << int(np.ceil(np.log2(max(256, n))))
    S = np.fft.fftshift(np.abs(np.fft.fft(z * np.hanning(n), N)) ** 2); fr = np.fft.fftshift(np.fft.fftfreq(N, 1 / fs))
    S = S - np.median(S) * 0.5; S[S < 0] = 0
    cs = np.cumsum(S) / max(S.sum(), 1e-12)
    lo = fr[np.searchsorted(cs, 0.005)]; hi = fr[min(np.searchsorted(cs, 0.995), N - 1)]
    f["bw_khz"] = round(float(hi - lo) / 1e3, 1); f["center_off_khz"] = round(float(np.sum(fr * S) / max(S.sum(), 1e-12)) / 1e3, 1)
    core = z[n // 10: n - n // 10] if n > 40 else z
    env = np.abs(core)
    f["env_cv"] = round(float(np.std(env) / max(np.mean(env), 1e-9)), 3)
    f["papr_db"] = round(float(10 * np.log10(np.max(env ** 2) / max(np.mean(env ** 2), 1e-12))), 1)
    # instantaneous frequency (FM discriminator), relative to the burst centre
    if len(core) > 16:
        sm = max(1, int(fs / 8e6))
        ifr = np.angle(core[1:] * np.conj(core[:-1])) * fs / (2 * np.pi)
        ifr = _movavg(ifr, sm)[: len(ifr) - sm + 1] if len(ifr) > sm else ifr
        ifr = ifr - np.median(ifr)
        # chirp? straight-line fit of frequency against time
        t = np.arange(len(ifr)) / fs
        A = np.vstack([t, np.ones_like(t)]).T
        (slope, icp), res, *_ = np.linalg.lstsq(A, ifr, rcond=None)
        r2 = 1 - (res[0] / len(ifr)) / max(np.var(ifr), 1e-9) if len(res) else 0
        sweep = abs(slope) * t[-1] if len(t) else 0
        if r2 > 0.6 and sweep > 0.3 * max(f["bw_khz"] * 1e3, 1):
            f["chirp"] = dict(sweep_khz=round(sweep / 1e3, 1), rate_mhz_per_ms=round(slope / 1e9, 3), r2=round(float(r2), 2))
        if f["env_cv"] < 0.25:                                   # constant envelope: FSK family
            c2, r2_ = _kmeans1d(ifr, 2); c4, r4 = _kmeans1d(ifr, 4)
            k = 4 if r4 < 0.6 * r2_ and (c4[1] - c4[0]) > 0.2 * (c4[3] - c4[0]) else 2
            cc = c4 if k == 4 else c2
            f["fsk"] = dict(levels=k, dev_khz=round(float((cc[-1] - cc[0]) / 2) / 1e3, 1))
            # symbol rate: shortest typical run between sign changes of the frequency
            sgn = np.sign(ifr); ch = np.flatnonzero(np.diff(sgn) != 0)
            runs = np.diff(ch)
            if len(runs) >= 6:
                base = np.percentile(runs, 20)
                if base >= 1:
                    m = runs / base; mult = np.maximum(1, np.round(m))
                    base = float(np.sum(runs) / np.sum(mult))
                    if fs / base < max(f["bw_khz"] * 1e3, 1) * 1.5: f["fsk"]["baud_k"] = round(fs / base / 1e3, 1)
    # OFDM cyclic prefix signatures
    best = None
    if f["env_cv"] > 0.3:                                        # OFDM has a noise-like (Rayleigh) envelope
        for name, tu, tcp, minbw in CP_SETS:
            if n < (tu + tcp) * fs * 3 or fs < minbw * 0.9: continue
            m = _cp_metric(z, fs, tu, tcp)
            ref = max(_cp_metric(z, fs, tu * 0.71, tcp), _cp_metric(z, fs, tu * 1.37, tcp))   # same test at lags with no prefix
            if m > 0.5 and m - ref > 0.25 and (best is None or m > best[1]): best = (name, m)
    if best: f["ofdm"] = dict(kind=best[0], cp_metric=round(best[1], 2))
    return f

def wide_extent(x, fs, a, b):
    """Occupied bandwidth (99 %) and centre offset (Hz from the LO) of x[a:b] over the whole capture bandwidth."""
    z = x[a:b]; n = len(z); N = 1 << int(np.ceil(np.log2(max(256, n))))
    S = np.fft.fftshift(np.abs(np.fft.fft(z * np.hanning(n), N)) ** 2); fr = np.fft.fftshift(np.fft.fftfreq(N, 1 / fs))
    S = S - np.median(S) * 2; S[S < 0] = 0
    if S.sum() <= 0: return 0.0, 0.0
    cs = np.cumsum(S) / S.sum()
    lo = fr[np.searchsorted(cs, 0.01)]; hi = fr[min(np.searchsorted(cs, 0.99), N - 1)]
    return float(hi - lo), float((hi + lo) / 2)

def wifi_channel_near(f_mhz, bw_mhz):
    if not 14 <= bw_mhz <= 24: return None
    best = None
    for c, fc in [(k, 2407 + 5 * k) for k in range(1, 14)] + [(k, 5000 + 5 * k) for k in range(36, 178, 4)]:
        if abs(fc - f_mhz) <= 3 and (best is None or abs(fc - f_mhz) < abs(best[1] - f_mhz)): best = (c, fc)
    return best[0] if best else None

def guess(f):
    """Name the likely technology for one burst's features. Returns (label, confidence, why)."""
    bw = f["bw_khz"]; fsk = f.get("fsk") or {}; baud = fsk.get("baud_k"); dev = fsk.get("dev_khz")
    if f.get("ofdm"):
        return f["ofdm"]["kind"], "likely", f"OFDM cyclic prefix found (metric {f['ofdm']['cp_metric']})"
    if f.get("chirp"):
        c = f["chirp"]
        return "chirp (LoRa 2.4 GHz / radar-like)", "possible", f"frequency sweeps {c['sweep_khz']} kHz linearly (R² {c['r2']})"
    if bw < 60 and f["dur_us"] > 200:
        return "narrow carrier (CW, spur or unmodulated)", "likely", f"only {bw} kHz wide"
    if fsk:
        if baud and 1700 <= baud <= 2400 and 1500 <= bw <= 3500 and 350 <= (dev or 0) <= 700:
            return "IEEE 802.15.4 O-QPSK (Zigbee / Thread)", "likely", f"MSK-like: ±{dev} kHz, ~{baud} kchip/s, {bw:.0f} kHz wide"
        if baud and 800 <= baud <= 1200 and bw <= 2600 and 140 <= (dev or 0) <= 400:
            return "Bluetooth (GFSK 1 Mbit/s: BLE 1M or Classic BR)", "likely", f"GFSK ±{dev} kHz at ~{baud} kbaud"
        if baud and 1700 <= baud <= 2300 and bw <= 3500 and 300 <= (dev or 0) <= 700:
            return "Bluetooth LE 2M (GFSK 2 Mbit/s)", "possible", f"GFSK ±{dev} kHz at ~{baud} kbaud"
        if fsk.get("levels") == 4 and baud and 800 <= baud <= 1200:
            return "Bluetooth Classic EDR? / 4-level FSK", "possible", f"4 frequency levels, ±{dev} kHz, ~{baud} kbaud"
        if baud and 1000 <= baud <= 1300 and bw >= 900 and f["dur_us"] > 300:
            return "DECT-like GFSK (1.152 Mbit/s)", "possible", f"GFSK ±{dev} kHz at ~{baud} kbaud"
        return f"{fsk.get('levels', 2)}-FSK / GFSK", "possible", (f"constant envelope, ±{dev} kHz deviation" + (f", ~{baud} kbaud" if baud else "")
                                                                  + f", {bw:.0f} kHz wide")
    if f.get("wider") and f["wider"]["bw_mhz"] * 1e6 > 0.8 * f.get("fs", 1e18) and f["dur_us"] < 15:
        return "short wideband pulse (wider than the capture: an impulse, a strong nearby transmitter's edge, or interference)", "possible", f"{f['wider']['bw_mhz']} MHz, {f['dur_us']} µs"
    if bw > 10000 and f["env_cv"] > 0.4:
        return "wideband, non-OFDM (802.11b DSSS, noise-like or a microwave oven)", "possible", f"{bw/1e3:.1f} MHz wide, varying envelope, no OFDM cyclic prefix"
    return "unknown modulation", "possible", f"{bw:.0f} kHz wide, envelope variation {f['env_cv']}"

def _img(a, lo=None, hi=None):
    a = np.asarray(a, np.float32)
    lo = float(np.percentile(a, 5)) if lo is None else lo; hi = float(np.percentile(a, 99.7)) if hi is None else hi
    q = np.clip((a - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    return dict(rows=a.shape[0], cols=a.shape[1], lo=round(lo, 1), hi=round(hi, 1), b64=base64.b64encode(q.tobytes()).decode())

def spectrogram(x, fs, nfft=128, max_cols=480):
    hop = nfft // 2; n = (len(x) - nfft) // hop + 1
    if n < 2: return None
    W = np.hanning(nfft)
    frames = np.stack([x[i * hop: i * hop + nfft] * W for i in range(n)])
    S = 10 * np.log10(np.abs(np.fft.fftshift(np.fft.fft(frames, axis=1), axes=1)) ** 2 + 1e-3)
    if n > max_cols:
        k = int(np.ceil(n / max_cols)); m = n // k * k
        S = S[:m].reshape(-1, k, nfft).max(1)
    return S.T[::-1]          # rows = frequency (top = highest), cols = time

def wifi_offsets(fc_mhz, fs):
    half = fs / 2e6 - 9
    chans = [2412 + 5 * k for k in range(13)] + [5000 + 5 * c for c in range(36, 178, 4)]
    return [(c - fc_mhz) * 1e6 for c in chans if abs(c - fc_mhz) <= half]

def run_decoders(x, fs, fc):
    out = {}
    try:
        import phy80211
        offs = wifi_offsets(fc, fs)
        if offs and fs >= 20e6:
            pk = phy80211.decode_ofdm_capture(x, fs, tuple(offs), max_bursts=12)
            if 2400 < fc < 2500:
                d = phy80211.decode_dsss_capture(x, fs, offs[len(offs) // 2])
                for q in d: q.setdefault("f_off_mhz", offs[len(offs) // 2] / 1e6)
                pk += d
            for q in pk: q["freq_mhz"] = round(fc + q.get("f_off_mhz", 0.0), 1)
            if pk: out["wifi"] = pk[:12]
    except Exception as e: out["wifi_error"] = str(e)[:120]
    try:
        import phy154
        if 2400 < fc < 2490 and fs >= 4e6:
            z = [q for q in phy154.decode(x, fs, fc) if q.get("fcs_ok")]
            if z: out["ieee154"] = z[:12]
    except Exception as e: out["ieee154_error"] = str(e)[:120]
    try:
        import rawiq
        for ch, f in ((37, 2402), (38, 2426), (39, 2480)):
            if abs(f - fc) * 1e6 < fs / 2 - 1e6:
                p = rawiq.ble_decode(x, fs, (f - fc) * 1e6, ch)
                p = p.get("packets", []) if isinstance(p, dict) else p
                for q in p: q["freq_mhz"] = f; q["channel"] = ch
                if p: out.setdefault("ble", []).extend(p[:8])
    except Exception as e: out["ble_error"] = str(e)[:120]
    try:
        import phydect
        if 1875 < fc < 1935:
            dd = phydect.decode(x, fs, fc)
            if dd: out["dect"] = dd[:8]
    except Exception as e: out["dect_error"] = str(e)[:120]
    return out

BURST_X = 10 ** (8 / 10)          # a burst is this many times stronger than the noise

def select(x, fs, fc, lo, hi):
    """The selection lo..hi (MHz) of samples tuned to fc: (moved to 0 Hz and filtered, its smoothed power, the smoothing's length)."""
    bw = min(fs * 0.95, max((hi - lo) * 1e6, 50e3)); off = ((lo + hi) / 2 - fc) * 1e6
    y = x * np.exp(-2j * np.pi * off * np.arange(len(x)) / fs).astype(np.complex64) if off else x
    y = _lowpass(y, fs, bw) if bw < fs * 0.9 else y
    w = max(4, int(fs * 1e-6), int(4 * fs / bw))           # ~4 independent samples: a filtered selection is smooth
    return y, _movavg(np.abs(y) ** 2, w), w

def analyse(caps, fs, fc, lo, hi, meta=None):
    """caps: list of dict(x=complex array, ts=unix time), tuned to fc (MHz) at fs. One that is nearly all signal also gives
    `noise` (as select() measures it) and `dc`. The selection lo..hi (MHz) is shifted to
    0 Hz and filtered before burst detection. Returns the result dict for the page."""
    t_start = time.time()
    span = (hi - lo) * 1e6
    allb, per_cap, rows = [], [], []
    noise_all = []
    for i, c in enumerate(caps):
        x0 = np.asarray(c["x"], np.complex64)
        x = x0 - (c["dc"] if "dc" in c else x0.mean())   # drop the LO's DC spur (a constant: it would mimic any periodicity)
        y, ps, w = select(x, fs, fc, lo, hi)
        noise = c.get("noise") or float(np.percentile(ps, 20)); noise_all.append(noise)
        thr = noise * BURST_X
        segs = _segments(ps > thr, max(8, int(fs * 2e-6)), int(fs * 4e-6))
        clipped = float(np.mean((np.abs(x.real) >= 127) | (np.abs(x.imag) >= 127)))
        per_cap.append(dict(i=i, ts=c.get("ts"), bursts=len(segs), busy_pct=round(100 * sum(b - a for a, b in segs) / len(x), 1),
                            clipped_pct=round(100 * clipped, 2)))
        for a, b in segs[:12]:
            ff = burst_features(y, fs, a, b, noise); ff["cap"] = i
            ff["center_mhz"] = round((lo + hi) / 2 + ff["center_off_khz"] / 1e3, 4)
            # Is this burst only the part of a wider signal that falls inside the selection? Measure it whole.
            wbw, woff = wide_extent(x, fs, a, b)
            if wbw > max(1.3 * span, 1e6) and wbw > 1.3 * ff["bw_khz"] * 1e3:
                wb = min(wbw * 1.1, fs * 0.95)
                yw = _lowpass(x * np.exp(-2j * np.pi * woff * np.arange(len(x)) / fs).astype(np.complex64), fs, wb)
                fw = burst_features(yw, fs, a, b, float(np.percentile(_movavg(np.abs(yw) ** 2, w), 20)))
                fw.update(cap=i, center_mhz=round(fc + (woff + fw["center_off_khz"] * 1e3) / 1e6, 3))
                fw["wider"] = dict(bw_mhz=round(wbw / 1e6, 2), center_mhz=round(fc + woff / 1e6, 2),
                                   note=f"the burst is {wbw / 1e6:.1f} MHz wide, wider than the {span / 1e6:.2f} MHz selection")
                ch = wifi_channel_near(fc + woff / 1e6, wbw / 1e6)
                if ch: fw["wider"]["wifi_channel"] = ch
                ff = fw
            g = guess(ff); ff["guess"], ff["conf"], ff["why"] = g
            if ff.get("wider"):
                W = ff["wider"]
                if W.get("wifi_channel") and "Wi-Fi" not in ff["guess"] and ff["env_cv"] > 0.3:
                    ff["guess"], ff["conf"] = f"Wi-Fi ch {W['wifi_channel']} (spilling into the selection)", "possible"
                elif W.get("wifi_channel") and "Wi-Fi" in ff["guess"]:
                    ff["guess"] += f" · ch {W['wifi_channel']}"
                ff["why"] = W["note"] + f", centred on {W['center_mhz']} MHz; " + ff["why"]
            allb.append(ff)
        xx = x0[: len(x0) // 256 * 256].reshape(-1, 256)
        X = np.fft.fftshift(np.abs(np.fft.fft(xx * np.hanning(256), axis=1)) ** 2, axes=1).mean(0)
        rows.append(10 * np.log10(X + 1e-3))
    # group bursts by their guess and size
    groups = {}
    for b in allb:
        q = 0.5 if fs >= 8e6 else 0.005           # group by 0.5 MHz for Wi-Fi-scale captures, 5 kHz for narrow (kHz-wide) ones
        key = (b["guess"], round(round(b["center_mhz"] / q) * q, 4))
        g = groups.setdefault(key, dict(label=b["guess"], conf=b["conf"], center_mhz=key[1], bursts=0, caps=set(), dur=[], bw=[], snr=[], why=b["why"], ex=[]))
        g["bursts"] += 1; g["caps"].add(b["cap"]); g["dur"].append(b["dur_us"]); g["bw"].append(b["bw_khz"]); g["snr"].append(b["snr_db"])
        if len(g["ex"]) < 3: g["ex"].append({k: b[k] for k in ("cap", "start", "n", "dur_us", "bw_khz", "snr_db", "env_cv", "fsk", "chirp", "ofdm") if k in b})
    G = []
    for g in groups.values():
        G.append(dict(label=g["label"], conf=g["conf"], center_mhz=g["center_mhz"], bursts=g["bursts"], in_captures=len(g["caps"]),
                      dur_us=[round(float(np.percentile(g["dur"], q)), 1) for q in (10, 50, 90)], bw_khz=round(float(np.median(g["bw"])), 0),
                      snr_db=round(float(np.median(g["snr"])), 1), why=g["why"], examples=g["ex"]))
    for g in G: g["inside"] = lo - 0.25 <= g["center_mhz"] <= hi + 0.25 and not g["label"].startswith(("Wi-Fi ch", "short wideband"))
    G.sort(key=lambda g: (not g["inside"], -g["bursts"]))           # what sits in the selection first, spill-ins after
    # hopping: same kind of burst at several different centres within the selection
    hops = {}
    for g in G: hops.setdefault(g["label"], set()).add(g["center_mhz"])
    for g in G:
        if len(hops[g["label"]]) >= 4 and not g["label"].startswith(("unknown", "short wideband", "wideband", "Wi-Fi", "narrow")):
            g["hopping"] = sorted(hops[g["label"]])
    # protocol decoders on the busiest captures
    order = sorted(range(len(caps)), key=lambda i: -per_cap[i]["busy_pct"])[:12]
    dec = {}
    for i in order:
        xi = np.asarray(caps[i]["x"], np.complex64); r = run_decoders(xi - xi.mean(), fs, fc)
        for k, v in r.items():
            if k.endswith("_error"): dec[k] = v; continue
            for p in v: p["cap"] = i
            dec.setdefault(k, []).extend(v)
    # keep decodes from inside the selection (a Wi-Fi channel or BLE channel only has to overlap it); report the rest apart
    elsewhere = {}
    for k in ("wifi", "ieee154", "ble", "dect"):
        if k not in dec: continue
        half = {"wifi": 10, "ieee154": 1, "ble": 1, "dect": 0.8}[k]
        inside = [q for q in dec[k] if q.get("freq_mhz") is None or (q["freq_mhz"] + half > lo and q["freq_mhz"] - half < hi)]
        out_ = [q for q in dec[k] if q not in inside]
        if out_: elsewhere[k] = len(out_)
        if inside: dec[k] = inside
        else: del dec[k]
    # verdict
    verdict = None
    gin = [g for g in G if g["inside"]]
    if dec.get("ieee154"): verdict = ("IEEE 802.15.4 (Zigbee / Thread)", "decoded", f"{len(dec['ieee154'])} frame(s) with a valid checksum")
    elif dec.get("ble"): verdict = ("Bluetooth LE advertising", "decoded", f"{len(dec['ble'])} advertising packet(s) with a valid CRC")
    elif dec.get("dect"): verdict = ("DECT", "decoded", f"{len(dec['dect'])} DECT burst(s) decoded")
    elif gin and gin[0]["conf"] == "likely": verdict = (gin[0]["label"], "likely", gin[0]["why"])
    elif dec.get("wifi"): verdict = ("Wi-Fi", "decoded", f"{len(dec['wifi'])} 802.11 packet header(s) decoded")
    elif gin: verdict = (gin[0]["label"], gin[0]["conf"], gin[0]["why"])
    elif G: verdict = (G[0]["label"], G[0]["conf"], G[0]["why"])
    # images: per-capture average spectrum (rows = captures) and a spectrogram of the busiest capture
    img_caps = _img(np.stack(rows)) if rows else None
    sg = None
    if caps:
        k = order[0] if order else 0
        S = spectrogram(np.asarray(caps[k]["x"], np.complex64), fs, 128 if fs <= 20e6 else 256)
        if S is not None: sg = _img(S); sg.update(cap=k, dur_us=round(len(caps[k]["x"]) / fs * 1e6, 1))
    active = sum(1 for p in per_cap if p["bursts"])
    return dict(lo=lo, hi=hi, fc=fc, fs=fs, captures=len(caps), active_captures=active,
                cap_us=round(len(caps[0]["x"]) / fs * 1e6, 1) if caps else 0,
                noise_db=round(float(10 * np.log10(np.median(noise_all) + 1e-12)), 1) if noise_all else None,
                verdict=dict(label=verdict[0], conf=verdict[1], why=verdict[2]) if verdict else None,
                groups=G[:10], decoded={k: (v[:15] if isinstance(v, list) else v) for k, v in dec.items()}, decoded_elsewhere=elsewhere,
                per_capture=per_cap, img_captures=img_caps, img_spectrogram=sg, analyse_s=round(time.time() - t_start, 1),
                bursts_measured=len(allb), meta=meta or {})

def write_sigmf(path_base, caps, fs, fc, meta, annotations=()):
    """Samples as SigMF ci8 (interleaved int8 I/Q), one SigMF capture segment per ESP-SDR capture."""
    data = bytearray(); segs = []; pos = 0
    for c in caps:
        x = np.asarray(c["x"])
        iq = np.empty(2 * len(x), np.int8); iq[0::2] = np.clip(np.round(x.real), -128, 127); iq[1::2] = np.clip(np.round(x.imag), -128, 127)
        data += iq.tobytes()
        segs.append({"core:sample_start": pos, "core:frequency": fc * 1e6,
                     "core:datetime": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(c.get("ts", time.time()))) + "Z"})
        pos += len(x)
    with open(path_base + ".sigmf-data", "wb") as f: f.write(data)
    m = {"global": {"core:datatype": "ci8", "core:sample_rate": fs, "core:version": "1.0.0",
                    "core:hw": meta.get("hw", "ESP-SDR"), "core:recorder": "ESP Air Scanner",
                    "core:description": f"{meta.get('lo')}-{meta.get('hi')} MHz dwell, {len(caps)} separate burst captures (not continuous: "
                                        "each SigMF capture segment is its own ~16k-sample burst capture)",
                    "airscan:gain": meta.get("gain"), "airscan:analog_bw_mhz": meta.get("bw")},
         "captures": segs, "annotations": list(annotations)}
    with open(path_base + ".sigmf-meta", "w") as f: json.dump(m, f, indent=1)
    return pos
