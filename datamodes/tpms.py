"""Tire pressure sensors too weak for rtl_433: Pacific PMV-107J (Toyota, Lexus, Scion; 315 MHz).

A packet is 15 ms of 2-FSK, 146 chips of 0.1 ms: 6 on one tone, 6 on the other, 2 on the first, then 66 bits in differential
Manchester (the tone always changes between two bits, and also within a 0). rtl_433 cuts a signal into pulses first, so it needs one
that stands well clear of the noise. Here the two tones' strengths are compared chip by chip, the start is found by its pattern and the
likeliest of all possible bit sequences is taken, which works some 6 dB further down. The layout is rtl_433's (tpms_pmv107j.c)."""
import numpy as np
from . import dsp

RANGES = [(314.9, 315.1)]
MHZ, SPAN = 314.98, 50e3                  # where the middle of the two tones is, and how far off a sensor may be
CHIP, HOPS = 1e-4, 4                      # nominal chip; the tones are measured this many times per chip
PRE = np.array([1] * 6 + [-1] * 6 + [1] * 2, np.float32); CELLS = 66; CHIPS = len(PRE) + 2 * CELLS
PERIODS = np.arange(0.994, 1.0161, 0.003)  # the sensors' clocks are loose: real ones ran 0.9 % slow
START, WHOLE, EVEN = 6.0, 1.5, 0.6        # least strength of the start (in sigma), of a chip on average, and of the bits against the start
PIECE_S = 2.5                             # taken at once: more would only cost memory
TRIES = 3                                 # readings of one packet that are checked: each has a chance of 1 in 65536 to pass by luck


def crc8(b, poly=0x13):
    c = 0
    for v in b:
        c ^= v
        for _ in range(8): c = (c << 1 ^ poly if c & 0x80 else c << 1) & 0xFF
    return c


def parse(bits):
    """66 bits -> what the sensor said, or None if a check fails."""
    v = int("".join(map(str, bits)), 2); b = v.to_bytes(9, "big")
    if crc8(b[:8]) != b[8] or b[5] ^ b[6] != 0xFF: return None
    if b[4] & 4 or b[5] < 40 or b[7] > 165: return None                     # always 0; below an empty tire; above 125 °C
    kpa = round((b[5] - 40) * 2.48, 1); c = b[7] - 40
    return dict(model="PMV-107J", type="TPMS", id=f"{v >> 38:08x}", battery_ok=int(not b[4] & 32), counter=b[4] >> 3 & 3, rapid_change=b[4] >> 1 & 1,
                failed="FAIL" if b[4] & 1 else "OK", pressure_kPa=kpa, temperature_C=float(c), mic="CRC")


def _likeliest(d, first):
    """The best bit sequence for rows of chip values (positive = the higher tone), when the chip before them was `first` (+1, -1).
    -> (bits, strength summed over the chips)"""
    K = len(d); same = d[:, 0::2] + d[:, 1::2]; flip = d[:, 0::2] - d[:, 1::2]                     # a 1 keeps its tone, a 0 changes it
    up = np.where(first > 0, 0, -np.inf); dn = np.where(first > 0, -np.inf, 0); back = np.empty((K, CELLS, 2), np.uint8)
    for i in range(CELLS):                                                                         # up, dn: the last chip was the higher, lower tone
        u0, u1 = up - flip[:, i], dn + same[:, i]; d0, d1 = dn + flip[:, i], up - same[:, i]
        back[:, i, 0] = u1 > u0; back[:, i, 1] = d1 > d0; up, dn = np.maximum(u0, u1), np.maximum(d0, d1)
    s = (dn > up).astype(int); best = np.maximum(up, dn); bits = np.empty((K, CELLS), np.uint8); r = np.arange(K)
    for i in range(CELLS - 1, -1, -1): bits[:, i] = back[r, i, s]; s = s ^ bits[:, i]
    return bits, best


def _tones(x, fs, fc_mhz):
    """Strength of every tone near the sensors' over time, in steps of 1/HOPS chip and 5 kHz, each tone's own background taken off
    and in units of its noise. -> (time x tone, seconds per row, MHz of the first tone)"""
    y, fo = dsp.Channeliser(x, fs).channel((MHZ - fc_mhz) * 1e6, 260e3, 320e3); w = int(round(CHIP * fo)); hop = w // HOPS; n = (len(y) - w) // hop + 1
    if n < CHIPS * HOPS: return None
    F = np.fft.fftfreq(2 * w, 1 / fo); pick = np.argsort(F); pick = pick[np.abs(F[pick]) <= SPAN + 50e3]; M = np.empty((n, len(pick)), np.float32)
    V = np.lib.stride_tricks.sliding_window_view(y, w)[::hop]
    for i in range(0, n, 20000): M[i:i + 20000] = np.abs(np.fft.fft(V[i:i + 20000], 2 * w, axis=1)[:, pick])
    q = M[::max(1, n // 20000)].copy(); mid = np.median(q, axis=0); M -= mid; M /= np.median(np.abs(q - mid), axis=0) * 1.4826 + 1e-9
    return M, hop / fo, MHZ + F[pick[0]] / 1e6, float(F[pick[1]] - F[pick[0]])


def _starts(M, step):
    """Where the 14 chips of a start stand out: [(strength, row, lower tone, higher tone, +1 or -1)], the best few of each packet's length."""
    k = np.arange(len(PRE)) * HOPS; n = len(M) - int(CHIPS * HOPS * PERIODS[-1]) - HOPS; found = []; gap = int(0.012 / step)
    if n <= 0: return found
    for sep in (14, 16, 18):                                                                       # the tones are 80 kHz apart
        D = M[:, sep:] - M[:, :-sep]
        P = sum(PRE[j] * D[k[j]:k[j] + n] for j in range(len(PRE))) / np.sqrt(2 * len(PRE))
        A = np.abs(P); lo = A.argmax(axis=1); r = np.arange(n); v = A[r, lo]; m = n // HOPS * HOPS
        r = r[:m:HOPS] + v[:m].reshape(-1, HOPS).argmax(axis=1); r = r[v[r] >= START]             # the best of each chip's length
        found += [(float(v[i]), int(i), int(lo[i]), int(lo[i]) + sep, 1 if P[i, lo[i]] > 0 else -1) for i in r]
    found.sort(reverse=True); out = []; used = np.zeros(n, np.uint8)
    for f in found:
        if used[f[1]] >= 6: continue
        used[max(0, f[1] - gap):f[1] + gap + 1] += 1; out.append(f)
        if len(out) >= 400: break
    return out


def covers(fs, fc_mhz): return abs(MHZ - fc_mhz) * 1e6 + 60e3 < fs / 2


def decode(x, fs, fc_mhz):
    if not covers(fs, fc_mhz) or len(x) < CHIPS * CHIP * fs: return []
    n = int(PIECE_S * fs); lap = int(0.02 * fs); out = []                    # a packet across the end of a piece is whole in the next
    for a in range(0, max(1, len(x) - lap), n):
        for m in _piece(x[a:a + n + lap], fs, fc_mhz):
            m["t"] += a / fs
            if not any(o["id"] == m["id"] and abs(o["t"] - m["t"]) < 0.01 for o in out): out.append(m)
    return out


def _piece(x, fs, fc_mhz):
    r = _tones(x, fs, fc_mhz)
    if r is None: return []
    M, step, f0, df = r; S = _starts(M, step)
    if not S: return []
    rows, info = [], []
    for s, i, lo, hi, sign in S:
        d = M[:, hi] - M[:, lo]
        for o in (-1, 0, 1):
            for p in PERIODS:
                at = i + o + np.arange(CHIPS) * HOPS * p
                if at[0] < 0 or at[-1] >= len(d) - 1: continue
                a = at.astype(int); u = at - a; rows.append(d[a] * (1 - u) + d[a + 1] * u); info.append((i + o, lo, hi, sign))
    if not rows: return []
    D = np.array(rows, np.float32) / np.sqrt(2); top = 2.5 * np.median(np.abs(D), axis=1, keepdims=True); D = np.clip(D, -top, top)      # a click counts little
    sign = np.array([v[3] for v in info]); head = (D[:, :len(PRE)] @ PRE) * sign / len(PRE)
    bits, whole = _likeliest(D[:, len(PRE):], sign); whole = whole / (2 * CELLS); out, tried = [], []
    for j in np.argsort(-(whole + head * len(PRE) / CHIPS)):
        if whole[j] < WHOLE or whole[j] < EVEN * head[j] or head[j] < EVEN * whole[j]: continue
        i, lo, hi, _ = info[j]; near = [e for e in tried if abs(e[0] - i) * step < 0.012]
        if any(e[1] for e in near) or len(near) >= TRIES: continue
        m = parse(bits[j]); tried.append((i, m is not None))
        if not m: continue
        psi = m["pressure_kPa"] / 6.894757
        snr = 20 * np.log10(0.886 + 0.463 * np.sqrt(2) * whole[j])                 # a tone against the noise's strength, from the noise's own mean and spread
        out.append(dict(m, snr=round(float(snr), 1), freq=round(float(f0 + (lo + hi) / 2 * df / 1e6), 3), t=float(i * step),
                        summary=f"tire {m['pressure_kPa']:.0f} kPa ({psi:.0f} psi), {m['temperature_C']:.0f} °C, battery {'ok' if m['battery_ok'] else 'LOW'}"))
    return sorted(out, key=lambda m: m["t"])
