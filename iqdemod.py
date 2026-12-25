"""Look inside a saved I/Q capture: raw samples of one burst, and a demodulator that turns a burst into pulses, symbols
and bits. This is what lets someone (or an AI, through the MCP tools get_iq_samples and demodulate) work out a signal
the built-in decoders don't know.

A capture session (`Capture I/Q`) is a SigMF pair in data/iqdwell: ci8 samples, one SigMF capture segment per
receiver capture (they're separate bursts, not continuous), plus the analysis JSON. A burst is addressed either by the
analysis (group g, example e) or directly by capture segment, start sample and length.

demodulate():
  * channelises the burst: shifts its centre to 0 Hz, filters to its bandwidth, decimates to ~4-8 samples per Hz;
  * OOK/ASK: finds pulses and gaps, clusters their widths (like rtl_433 -A), guesses the line code (PWM, PPM,
    NRZ/Manchester) and slices bits per packet, counting repeats;
  * FSK: FM discriminator, 2 or 4 frequency levels, deviation, symbol rate from run lengths, bits by run expansion,
    preamble and the sync word after it;
  * DQPSK (wireless speakers and other two-bits-per-symbol links): symbol rate, carrier and bits of each burst (pskdemod.py);
  * hands an OOK/FSK burst narrower than ~500 kHz to rtl_433 (if installed) so its 200+ device decoders get a try;
  * always returns short envelope and frequency traces so the shape can be seen.
Bit conventions follow rtl_433: PWM short pulse = 1, PPM long gap = 1, NRZ high = 1.
"""
import base64, json, os, re, subprocess
import numpy as np

SID = re.compile(r"^\d{8}-\d{6}$")
MAX_PAIRS, MAX_B64 = 1024, 16384


class DemodError(ValueError):
    pass


# ---------------- loading ----------------
def load(iq_dir, sid):
    if not SID.match(str(sid or "")): raise DemodError("bad capture id (expected e.g. 20261213-101500)")
    base = os.path.join(iq_dir, sid)
    try: meta = json.load(open(base + ".sigmf-meta"))
    except OSError: raise DemodError(f"no capture {sid} (see list_iq_captures)")
    try: res = json.load(open(base + ".json"))
    except (OSError, ValueError): res = {}
    data = np.memmap(base + ".sigmf-data", np.int8, mode="r")
    total = len(data) // 2
    caps = meta.get("captures") or [{"core:sample_start": 0}]
    segs = []
    for i, c in enumerate(caps):
        s = int(c["core:sample_start"]); e = int(caps[i + 1]["core:sample_start"]) if i + 1 < len(caps) else total
        segs.append(dict(start=s, n=e - s, fc=float(c.get("core:frequency") or 0) / 1e6, time=c.get("core:datetime")))
    return dict(id=sid, fs=float(meta["global"]["core:sample_rate"]), segs=segs, data=data, res=res)


def segment(S, cap):
    if not 0 <= cap < len(S["segs"]): raise DemodError(f"capture segment {cap} doesn't exist (0-{len(S['segs']) - 1})")
    g = S["segs"][cap]; raw = np.asarray(S["data"][2 * g["start"]: 2 * (g["start"] + g["n"])], np.float32)
    x = (raw[0::2] + 1j * raw[1::2]).astype(np.complex64)
    return x - x.mean()                                     # the LO's DC spur


def pick(S, group=None, example=None, cap=None, start=None, n=None, center_mhz=None, bw_khz=None, burst_only=False):
    """Which samples: (cap, a, b, centre MHz, bandwidth kHz, label). Default: the whole capture segment holding the analysis'
    first group's first example burst, tuned to that group (an OOK packet is many short bursts, so the whole segment
    is what demodulates). burst_only=True keeps just that burst."""
    res = S["res"]; label = None
    if cap is None:
        G = res.get("groups") or []
        if group is None and G: group = 0
        if group is not None:
            if not 0 <= group < len(G): raise DemodError(f"group {group} doesn't exist (the analysis has {len(G)})")
            g = G[group]; exs = g.get("examples") or []
            if not exs: raise DemodError("that group has no example bursts")
            ex = exs[min(example or 0, len(exs) - 1)]
            cap = ex["cap"]; label = g.get("label")
            if burst_only: start, n = ex["start"], ex["n"]
            center_mhz = center_mhz if center_mhz is not None else g.get("center_mhz")
            bw_khz = bw_khz if bw_khz is not None else max(float(g.get("bw_khz") or 0) * 1.5, 50)
        else:
            busy = {p.get("i"): p.get("busy_pct", 0) for p in res.get("per_capture") or []}      # a long recording lists only some segments
            cap = max(range(len(S["segs"])), key=lambda i: busy.get(i, 0)) if S["segs"] else 0
    seg = S["segs"][cap] if 0 <= cap < len(S["segs"]) else None
    if seg is None: raise DemodError(f"capture segment {cap} doesn't exist (0-{len(S['segs']) - 1})")
    fs = S["fs"]
    if start is None: a, b = 0, seg["n"]
    else:
        pad = int(max(20e-6 * fs, 0.15 * (n or 0)))            # a little noise either side helps the thresholds
        a = max(0, int(start) - pad); b = min(seg["n"], int(start) + int(n or seg["n"] - int(start)) + pad)
    if center_mhz is None:
        lo, hi = res.get("lo"), res.get("hi")
        center_mhz = (lo + hi) / 2 if lo is not None and hi is not None else seg["fc"]
    if bw_khz is None:
        lo, hi = res.get("lo"), res.get("hi")
        bw_khz = (hi - lo) * 1e3 if lo is not None and hi is not None else fs / 1e3 * 0.8
    bw_khz = float(min(max(bw_khz, 5.0), fs / 1e3 * 0.95))
    return cap, a, b, float(center_mhz), bw_khz, label


def channelise(x, fs, fc, center_mhz, bw_khz):
    """Shift center_mhz to 0 Hz, keep +-bw/2, decimate to >= 4x the bandwidth. -> (y, fs_out, decimation)."""
    off = (center_mhz - fc) * 1e6
    if abs(off) > fs / 2: raise DemodError(f"{center_mhz} MHz is outside this capture ({fc - fs / 2e6:.3f}-{fc + fs / 2e6:.3f} MHz)")
    y = x * np.exp(-2j * np.pi * off * np.arange(len(x)) / fs).astype(np.complex64) if off else x
    bw = bw_khz * 1e3
    if bw < fs * 0.9:
        N = len(y); Y = np.fft.fft(y); f = np.fft.fftfreq(N, 1 / fs)
        edge = np.clip((bw / 2 * 1.15 - np.abs(f)) / (bw * 0.15), 0, 1)     # flat to bw/2, short taper
        y = np.fft.ifft(Y * edge).astype(np.complex64)
    D = max(1, int(fs // (4 * bw)))
    return y[::D], fs / D, D


# ---------------- raw samples ----------------
def samples(S, fmt="pairs", max_samples=None, channelised=True, **sel):
    cap, a, b, cmhz, bw, label = pick(S, **sel)
    fs = S["fs"]; seg = S["segs"][cap]
    x = segment(S, cap)[a:b]
    if channelised: y, fs_o, D = channelise(x, fs, seg["fc"], cmhz, bw)
    else: y, fs_o, D, cmhz = x, fs, 1, seg["fc"]
    lim = MAX_PAIRS if fmt == "pairs" else MAX_B64
    k = min(len(y), int(max_samples or lim), lim)
    trunc = len(y) > k; y = y[:k]
    peak = float(np.max(np.abs(np.concatenate([y.real, y.imag])))) if k else 0.0
    scale = 127 / peak if peak > 0 else 1.0
    q = np.round(np.stack([y.real, y.imag], 1) * scale).clip(-127, 127).astype(np.int8)
    out = dict(id=S["id"], cap=cap, label=label, segment_time=seg["time"], start_sample=a, samples=k, truncated=trunc,
               t_start_us=round(a / fs * 1e6, 2), fs_hz=fs_o, center_mhz=round(cmhz, 6), bandwidth_khz=round(bw, 1) if channelised else None,
               decimation=D, scale=round(scale, 4),
               units="I/Q as int8 (multiply by 1/scale for the receiver's own 8-bit units); 0 Hz = center_mhz")
    if fmt == "pairs": out["iq"] = q.tolist()
    else: out.update(format="int8 interleaved I,Q (SigMF ci8), base64", data=base64.b64encode(q.tobytes()).decode())
    return out


# ---------------- demodulation ----------------
def _movavg(a, n):
    if n <= 1 or len(a) < n: return a
    c = np.cumsum(np.insert(a, 0, 0.0)); m = (c[n:] - c[:-n]) / n
    return np.concatenate([np.full(n // 2, m[0]), m, np.full(len(a) - len(m) - n // 2, m[-1])])


def _runs(on):
    """Boolean array -> list of (value, start, length)."""
    if not len(on): return []
    ch = np.flatnonzero(np.diff(on.astype(np.int8))) + 1
    st = np.concatenate([[0], ch]); en = np.concatenate([ch, [len(on)]])
    return [(bool(on[s]), int(s), int(e - s)) for s, e in zip(st, en)]


def _clusters(v, tol=0.2):
    """1-D clustering of widths: sorted values grouped while within tol of the running mean. -> [(mean, count)]"""
    out = []
    for x in sorted(v):
        if out and abs(x - out[-1][0]) <= tol * out[-1][0]:
            m, c = out[-1]; out[-1] = ((m * c + x) / (c + 1), c + 1)
        else: out.append((float(x), 1))
    return out


def _nearest(x, cl):
    return int(np.argmin([abs(x - m) for m, _ in cl]))


def _kmeans1d(v, k, it=15):
    c = np.percentile(v, np.linspace(10, 90, k))
    for _ in range(it):
        lab = np.argmin(np.abs(v[:, None] - c[None, :]), 1)
        c = np.array([v[lab == j].mean() if np.any(lab == j) else c[j] for j in range(k)])
    lab = np.argmin(np.abs(v[:, None] - c[None, :]), 1)
    return np.sort(c), float(np.mean(np.abs(v - c[lab])))


def _bits_out(bits):
    s = "".join(bits)
    h = "".join(f"{int(s[i:i + 8].ljust(8, '0'), 2):02x}" for i in range(0, len(s), 8))
    return dict(n_bits=len(s), bits=s[:2048], hex=h[:512])


def _trace(v, n=160):
    if not len(v): return []
    idx = np.linspace(0, len(v), min(n, len(v)) + 1).astype(int)
    return [float(np.mean(v[a:max(b, a + 1)])) for a, b in zip(idx[:-1], idx[1:])]


def _ook(env, fs, thr, sm=1):
    on = _movavg(env, sm) > thr
    R = _runs(on)
    while R and not R[0][0]: R = R[1:]
    while R and not R[-1][0]: R = R[:-1]
    us = lambda L: L / fs * 1e6
    if len(R) < 3: return None
    med = float(np.median([L for _, _, L in R]))
    min_len = max(2, int(fs * 1e-6), int(0.2 * med))      # glitches from filtering and noise: merge into neighbours
    R2 = []
    for v, s, L in R:
        if not R2 and L < min_len: continue
        if R2 and (L < min_len or R2[-1][0] == v): R2[-1] = (R2[-1][0], R2[-1][1], R2[-1][2] + L)
        else: R2.append((v, s, L))
    while R2 and not R2[0][0]: R2 = R2[1:]
    pulses = [us(L) for v, s, L in R2 if v]; gaps = [us(L) for v, s, L in R2 if not v]
    if len(pulses) < 2: return None
    pc = _clusters(pulses)
    # packet separators: the first gap width that jumps 4x past the gap widths below it
    gs = sorted(gaps); reset = float("inf")
    for i in range(1, len(gs)):
        if gs[i] > 4 * gs[i - 1] and gs[i] > 4 * max(m for m, _ in pc): reset = (gs[i] + gs[i - 1]) / 2; break
    gaps_in = [g for g in gaps if g < reset]
    gc = _clusters(gaps_in) if gaps_in else []
    packets, cur = [], []
    for v, s, L in R2:
        if not v and us(L) >= reset:
            if cur: packets.append(cur); cur = []
        else: cur.append((v, us(L)))
    if cur: packets.append(cur)
    out = dict(pulses=len(pulses), pulse_widths_us=[dict(us=round(m, 1), n=c) for m, c in pc],
               gap_widths_us=[dict(us=round(m, 1), n=c) for m, c in gc], reset_gap_us=round(reset, 1) if reset < float("inf") else None,
               packets_seen=len(packets),
               first_pulses_us=[[round(p, 1), round(g, 1) if g is not None else None] for p, g in zip(pulses[:40], (gaps + [None])[:40])])
    # line code. Filtering makes pulses a little long and gaps a little short, so units come from both.
    # PWM: the two commonest pulse widths carry the bits, at a steady pulse+gap period; any other pulse width (Acurite's
    # 600/600 us sync pulses, say) is a sync symbol and is left out of the bits
    main = sorted(sorted(range(len(pc)), key=lambda i: -pc[i][1])[:2])
    in_main = lambda w: len(pc) >= 2 and _nearest(w, pc) in main
    periods = [pk[i][1] + pk[i + 1][1] for pk in packets for i in range(len(pk) - 1) if pk[i][0] and not pk[i + 1][0] and in_main(pk[i][1])]
    steady = len(periods) >= 4 and np.std(periods) < 0.1 * np.mean(periods)
    n_sync = sum(1 for w in pulses if len(pc) >= 2 and not in_main(w))
    unit = (pc[0][0] + gc[0][0]) / 2 if gc else pc[0][0]
    multiples = all(abs(m / unit - round(m / unit)) < 0.22 for m, _ in pc + gc)
    if len(pc) >= 2 and steady:
        code = "PWM"; s1, s0 = pc[main[0]][0], pc[main[1]][0]
        sym = lambda pk: ["1" if _nearest(w, pc) == main[0] else "0" for v, w in pk if v and in_main(w)]
        out["coding_note"] = f"PWM: short pulse ({s1:.0f} us) = 1, long ({s0:.0f} us) = 0; bit period {np.mean(periods):.0f} us" + \
                             (f"; {n_sync} sync pulse(s) of other widths left out of the bits" if n_sync else "")
        out["symbol_rate_kbaud"] = round(1e3 / float(np.mean(periods)), 3)
    elif len(pc) == 1 and len(gc) == 2:
        code = "PPM"
        sym = lambda pk: ["1" if _nearest(w, gc) == 1 else "0" for v, w in pk if not v]
        out["coding_note"] = f"PPM: pulses {pc[0][0]:.0f} us; short gap ({gc[0][0]:.0f} us) = 0, long ({gc[1][0]:.0f} us) = 1"
    elif multiples:
        code = "NRZ"
        sym = lambda pk: [("1" if v else "0") * max(1, int(round(w / unit))) for v, w in pk]
        ks = sorted({int(round(m / unit)) for m, _ in pc + gc})
        out["coding_note"] = f"NRZ: {unit:.1f} us per bit ({1e3 / unit:.2f} kbit/s)" + \
                             ("; only 1- and 2-unit runs, so probably Manchester (see manchester)" if ks == [1, 2] else "")
        out["symbol_rate_kbaud"] = round(1e3 / unit, 3)
    else:
        code = "unknown"; sym = None
        out["coding_note"] = "pulse/gap widths don't fit PWM, PPM or a common bit unit; look at first_pulses_us"
    out["coding"] = code
    if code == "PWM" and n_sync:                           # sync pulses separate rows, as rtl_433 shows them
        rows_ = []
        for pk in packets:
            cur = []
            for v, w in pk:
                if v and not in_main(w):
                    if any(vv for vv, _ in cur): rows_.append(cur)
                    cur = []
                else: cur.append((v, w))
            if any(vv for vv, _ in cur): rows_.append(cur)
        packets = rows_
    if sym:
        rows = []
        for pk in packets[:64]:
            b = _bits_out(sym(pk))
            if code == "NRZ" and "probably Manchester" in out.get("coding_note", ""):
                best = None                                        # IEEE 802.3: 01 = 1, 10 = 0
                for s in (b["bits"], "0" + b["bits"], b["bits"] + "0"):   # a half-bit of silence at either end is invisible
                    for ph in (0, 1):
                        pairs = [s[i:i + 2] for i in range(ph, len(s) - 1, 2)]
                        if pairs and all(p in ("01", "10") for p in pairs) and (best is None or len(pairs) > len(best)): best = pairs
                if best: b["manchester"] = _bits_out(["1" if p == "01" else "0" for p in best])
            if rows and rows[-1]["bits"] == b["bits"]: rows[-1]["repeats"] += 1
            else: rows.append(dict(b, repeats=1))
        out["packets"] = rows[:32]
    return out


def _fsk(z, fs, bw, smooth=None):
    if len(z) < 16: return None
    ifr0 = np.angle(z[1:] * np.conj(z[:-1])) * fs / (2 * np.pi)
    ifr = _movavg(ifr0, smooth or max(1, int(fs / (2 * bw))))
    c2, r2 = _kmeans1d(ifr, 2); c4, r4 = _kmeans1d(ifr, 4)
    gaps = np.diff(c4); lab4 = np.argmin(np.abs(ifr[:, None] - c4[None, :]), 1)
    share = [float(np.mean(lab4 == j)) for j in range(4)]
    # 4-FSK has four evenly spaced, well-used levels; a 2-FSK split four ways gives two tight pairs and a big gap
    four = r4 < 0.45 * r2 and gaps.max() < 1.6 * max(gaps.min(), 1e-9) and min(share) > 0.12
    if four:                                                 # 4-FSK piles samples up at the middle levels; Gaussian 2-FSK (BLE,
        h, e = np.histogram(ifr, bins=40, range=(c4[0] - gaps.min() / 2, c4[3] + gaps.min() / 2))   # many sensors) is flat there
        dens = lambda f: h[min(len(h) - 1, max(0, int(np.searchsorted(e, f) - 1)))]
        for j in (1, 2):
            valley = max(dens((c4[j - 1] + c4[j]) / 2), dens((c4[j] + c4[j + 1]) / 2))
            if dens(c4[j]) < 1.8 * max(valley, 1): four = False
    if four:                                                 # Gaussian-filtered 2-FSK (BLE, many sensors) only passes through
        ch4 = np.flatnonzero(np.diff(lab4)) + 1              # the middle frequencies; real 4-FSK holds them for whole symbols
        st4 = np.concatenate([[0], ch4]); ln4 = np.diff(np.concatenate([st4, [len(lab4)]]))
        inner = [L for s_, L in zip(st4[1:-1], ln4[1:-1]) if lab4[s_] in (1, 2)]
        outer = [L for s_, L in zip(st4[1:-1], ln4[1:-1]) if lab4[s_] in (0, 3)]
        if outer:                                            # count only visits lasting half a typical outer run or more
            mo = float(np.median(outer))
            long_in = sum(L >= 0.5 * mo for L in inner); long_out = sum(L >= 0.5 * mo for L in outer)
            if long_in < 0.3 * long_out: four = False
    if (c2[1] - c2[0]) < 4 * r2 and not four: return dict(levels=1, note="no clear frequency levels: not FSK", spread_khz=round(float(np.std(ifr)) / 1e3, 2))
    cc = c4 if four else c2
    lab = np.argmin(np.abs(ifr[:, None] - cc[None, :]), 1)
    ch = np.flatnonzero(np.diff(lab)) + 1
    st = np.concatenate([[0], ch]); ln = np.diff(np.concatenate([st, [len(lab)]]))
    runs = ln[1:-1] if len(ln) > 2 else ln
    runs = runs[runs >= 0.3 * np.median(runs)] if len(runs) else runs      # brief visits while passing between levels
    out = dict(levels=4 if four else 2, freqs_khz=[round(float(c) / 1e3, 2) for c in cc], deviation_khz=round(float((cc[-1] - cc[0]) / 2) / 1e3, 2))
    if len(runs) < 4: out["note"] = "too few transitions to find the symbol rate"; return out
    base = float(np.percentile(runs, 15))
    for _ in range(3):                                       # refine: total length / total symbols
        mult = np.maximum(1, np.round(runs / max(base, 1)))
        base = float(np.sum(runs) / np.sum(mult))
    if smooth is None and base >= 6:                         # second pass: average over ~half a symbol, then slice again
        again = _fsk(z, fs, bw, smooth=max(1, int(base * 0.5)))
        if again and again.get("symbol_rate_kbaud"): return again
    out["symbol_rate_kbaud"] = round(fs / base / 1e3, 3)
    syms = []
    for s, L in zip(st, ln):
        k = int(round(L / base))
        if k: syms.append(str(int(lab[s])) * k)
    mid = [int(round(L / base)) for L in ln[1:-1]]
    if sum(mid) >= 4:                                         # rate over the whole middle, transitions included
        out["symbol_rate_kbaud"] = round(fs * sum(mid) / float(np.sum(ln[1:-1])) / 1e3, 3)
    s = "".join(syms)
    if out["levels"] == 2:
        b = _bits_out(list(s)); m = re.search(r"(?:10){6,}1?|(?:01){6,}0?", s)
        if m:
            b["preamble"] = dict(at_bit=m.start(), length=m.end() - m.start())
            b["sync_after_preamble"] = s[m.end():m.end() + 32]
        out.update(b)
        out["coding_note"] = "2-FSK: higher frequency = 1. If the bits look random, try Manchester or inverting."
    else:
        out["symbols"] = s[:2048]; out["coding_note"] = "4-FSK: symbols 0-3 from lowest to highest frequency"
    return out


def _rtl433(y, fs, fc_mhz, flex=()):
    from receivers import rtl433
    b = rtl433.binary()
    if not b: return None
    D = max(1, int(fs // 250e3)); z = y[::D]; fs2 = fs / D
    if fs2 < 100e3: return None
    pk = float(np.max(np.abs(z))) or 1.0; z = z / pk * 100
    pad = np.zeros(int(fs2 * 0.05), np.complex64); z = np.concatenate([pad, z, pad])
    a = np.empty(2 * len(z), np.float32); a[0::2] = z.real; a[1::2] = z.imag
    raw = np.clip(np.round(a + 127.5), 0, 255).astype(np.uint8).tobytes()
    try:
        p = subprocess.run([b, "-r", "cu8:-", "-s", str(int(fs2)), "-f", str(int(fc_mhz * 1e6)), "-F", "json", "-M", "level",
                            *(a for s in [*rtl433.FIXED, *flex] for a in ("-X", s))], input=raw, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = []
    for line in p.stdout.decode(errors="replace").splitlines():
        try: out.append(json.loads(line))
        except ValueError: pass
    return rtl433.plain(out)


def _dqpsk(y, fs, bw, center_mhz, t0_us):
    """The DQPSK bursts in these samples, as demodulate() reports them, or None."""
    import pskdemod
    B = pskdemod.read(y, fs, bw)
    if not B: return None
    rows, full = [], []                                    # full: the uncut bits, since those reported stop at 2048
    for b in B:
        r = dict(_bits_out([b["bits"]]), repeats=1, center_mhz=round(center_mhz + b["offset_hz"] / 1e6, 4), start_us=round(t0_us + b["start"] / fs * 1e6, 1),
                 duration_us=round(b["n"] / fs * 1e6, 1))
        if b["cut"]: r["cut"] = True
        same = next((q for q, bits in zip(rows, full) if bits == b["bits"] and abs(q["center_mhz"] - r["center_mhz"]) < 0.01 and q.get("cut") == r.get("cut")), None)
        if same: same["repeats"] += 1
        else: rows.append(r); full.append(b["bits"])
    pi4 = sum(b["pi4"] for b in B) * 2 >= len(B); rate = float(np.median([b["rate"] for b in B])) / 1e3
    return dict(symbol_rate_kbaud=round(rate, 3), phase_spread_deg=round(float(np.median([b["spread"] for b in B])), 1), packets=rows[:32],
                coding_note=f"{'pi/4-' if pi4 else ''}DQPSK, {rate:.4g} kbaud ({2 * rate:.4g} kbit/s): bits from the phase steps, smallest first, as 00, 01, 11, 10")


def demodulate(S, mode="auto", flex=(), **sel):
    """flex: extra rtl_433 decoder specs (-X) to try as well."""
    cap, a, b, cmhz, bw, label = pick(S, **sel)
    fs = S["fs"]; seg = S["segs"][cap]
    x = segment(S, cap)[a:b]
    y, fs_o, D = channelise(x, fs, seg["fc"], cmhz, bw)
    env = np.abs(y)
    # Noise from the whole capture's spectrum (most of it is empty even when the burst fills the time): the 25th
    # percentile of |FFT|^2/N bins is 0.29x the per-bin noise power, scaled to the filter bandwidth.
    xs = segment(S, cap); P = np.abs(np.fft.fft(xs)) ** 2 / max(len(xs), 1)
    n2 = float(np.percentile(P, 25)) / 0.2877 * min(1.0, bw * 1e3 / fs)
    # a 2 ms packet is a few percent of a 65 ms capture: measure the level where something is on, not over all of it
    w = max(100e-6, 20 / (bw * 1e3)); busy = _movavg(env ** 2, max(1, int(fs_o * w))) > 5 * n2
    act = env[busy] if np.count_nonzero(busy) > fs_o * w else env
    noise = float(np.sqrt(max(n2, 1e-12))); top = float(np.percentile(act, 98))
    snr = 10 * np.log10(float(np.percentile(act ** 2, 95)) / max(n2, 1e-12))
    out = dict(id=S["id"], cap=cap, label=label, center_mhz=round(cmhz, 6), bandwidth_khz=round(bw, 1), fs_hz=fs_o, decimation=D,
               t_start_us=round(a / fs * 1e6, 2), duration_us=round(len(y) / fs_o * 1e6, 1), snr_db=round(float(snr), 1))
    if snr < 10:                                           # pure noise reads ~5 dB here
        out.update(mode="none", note="nothing clearly above the noise here: check the burst, centre and bandwidth (get_iq_capture groups)")
        return out
    thr = min(max(np.sqrt(noise * top), 3 * noise), 0.7 * top)        # well clear of the noise, below the signal
    sm = max(1, int(fs_o * 2e-6), int(2 * fs_o / (bw * 1e3)))
    on = _movavg(env, sm) > thr
    occupied = float(np.mean(on))
    R = [r for r in _runs(on) if r[0]]
    if R:                                                   # OOK has real off-time between its pulses; FSK only dropouts
        span = on[R[0][1]: R[-1][1] + R[-1][2]]
        long_gaps = [L for v, _, L in _runs(span) if not v and L > fs_o * 20e-6]
        off_frac = sum(long_gaps) / max(len(span), 1)
    else: off_frac = 0.0
    zon = y[on] if np.any(on) else y
    ecv = float(np.std(np.abs(zon)) / max(np.mean(np.abs(zon)), 1e-9))
    psk = _dqpsk(y, fs_o, bw * 1e3, cmhz, a / fs * 1e6) if mode in ("auto", "dqpsk") else None
    if psk: mode = "dqpsk"                                 # its test is strict: nothing else falls into four tight groups of phase steps
    if mode == "auto":
        ook = len([r for r in R if r[2] > fs_o * 1e-6]) >= 3 and occupied < 0.85 and off_frac > 0.15
        mode = "ook" if ook else "fsk" if ecv < 0.3 else "am"
    out["mode"] = mode
    out["envelope_cv"] = round(ecv, 3)
    if mode == "dqpsk": out.update(psk or dict(note="no DQPSK burst found here"))
    elif mode in ("ook", "ask"):
        # a low threshold catches the filter's slopes as well and reads short pulses 20-30 us too long: with signal to spare,
        # measure at half height
        r = _ook(env, fs_o, max(thr, 0.5 * top) if snr >= 20 else thr, sm)
        out.update(r or dict(note="fewer than two pulses: not on-off keyed, or the burst is cut off"))
    elif mode in ("fsk", "fm"):
        M = []                                              # join on-runs split by brief dropouts, keep the longest
        for _, st_, L in R:
            if M and st_ - (M[-1][0] + M[-1][1]) < fs_o * 50e-6: M[-1] = (M[-1][0], st_ + L - M[-1][0])
            else: M.append((st_, L))
        big = (True,) + max(M, key=lambda m: m[1]) if M else (True, 0, len(y))   # the packet body
        z = y[big[1]: big[1] + big[2]]
        r = _fsk(z, fs_o, bw * 1e3)
        out.update(r or dict(note="burst too short to demodulate"))
        if mode == "fm" or (r and r.get("levels") == 1):
            ifr = _movavg(np.angle(z[1:] * np.conj(z[:-1])) * fs_o / (2 * np.pi), max(1, int(fs_o / (2 * bw * 1e3))))
            out["freq_trace_khz"] = [round(v / 1e3, 2) for v in _trace(ifr)]
    else:
        out["note"] = "amplitude-modulated or noise-like (OFDM, QAM, analogue AM...): see the envelope trace and get_iq_capture's analysis"
    out["envelope_trace"] = [round(100 * v / max(top, 1e-9), 1) for v in _trace(env)]
    if mode in ("ook", "ask", "fsk") and bw <= 500:
        dec = _rtl433(y, fs_o, cmhz, flex)
        if dec is not None: out["rtl_433"] = dec[:20] or "rtl_433 ran on this burst and recognised no device"
    return out


# ---------------- a picture ----------------
def picture(S, **sel):
    """The selected samples as a grey picture (uint8 rows): spectrogram, then signal strength, then frequency over time.
    -> (rows, notes for reading it)"""
    import iqanalyse
    cap, a, b, cmhz, bw, label = pick(S, **sel); fs = S["fs"]
    y, fs_o, _ = channelise(segment(S, cap)[a:b], fs, S["segs"][cap]["fc"], cmhz, bw)
    if len(y) < 512: raise DemodError("too few samples for a picture; choose a longer stretch or a wider bandwidth")
    W, H = 1000, 160
    nfft = 256 if len(y) > 60000 else 128 if len(y) > 4000 else 64
    sg = iqanalyse.spectrogram(y, fs_o, nfft, max_cols=W)
    lo, hi = np.percentile(sg, 10), sg.max()
    top = np.clip((sg - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    top = np.repeat(top[:, np.linspace(0, top.shape[1] - 1, W).astype(int)], 2 if nfft == 256 else 4 if nfft == 128 else 8, axis=0)
    edges = np.linspace(0, len(y) - 1, W + 1).astype(int)

    def plot(v, vlo, vhi):
        """Each column shows the range the trace covers there, so narrow pulses aren't lost."""
        g = np.zeros((H, W), np.uint8); r = np.clip((vhi - v) / max(vhi - vlo, 1e-9) * (H - 1), 0, H - 1).astype(int)
        for i, (p, q) in enumerate(zip(edges[:-1], edges[1:])):
            s = r[p:max(q, p + 1)]
            if len(s): g[s.min():s.max() + 1, i] = 255
        return g
    env = np.abs(y); ifr = np.append(np.angle(y[1:] * np.conj(y[:-1])) * fs_o / 2e3 / np.pi, 0.0)
    ifr[env < 0.3 * np.percentile(env, 98)] = -bw / 2                     # no signal, no frequency: on the bottom line
    bar = np.full((6, W), 90, np.uint8)
    rows = np.vstack([top, bar, plot(env, 0.0, float(env.max())), bar, plot(ifr, -bw / 2, bw / 2)])
    return rows, dict(cap=cap, label=label, center_mhz=round(cmhz, 6), t_start_us=round(a / fs * 1e6, 1), width_us=round(len(y) / fs_o * 1e6, 1),
                      top=f"spectrogram, {cmhz + fs_o / 2e6:.4f} MHz at the top to {cmhz - fs_o / 2e6:.4f} MHz at the bottom",
                      middle="signal strength from 0 to its peak", bottom=f"frequency, +{bw / 2:g} kHz at the top to -{bw / 2:g} kHz; on the bottom line where there's no signal")
