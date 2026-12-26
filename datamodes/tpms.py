"""Tire pressure sensors too weak for rtl_433, at 315 MHz: Pacific PMV-107J and PMV-C210 (Toyota, Lexus, Scion) and Ford's.

All are short packets of 2-FSK: a start pattern, then bits of two chips each. In Manchester coding a bit is a change of tone one way or
the other; in differential Manchester the tone always changes between two bits, and also within a 0. rtl_433 cuts a signal into pulses
first, over its whole bandwidth, so it needs one that stands well clear of the noise. Here the two tones' strengths are compared chip by
chip, the start is found by its pattern and the likeliest of all possible bit sequences is taken, which works some 6 dB further down.
The layouts are rtl_433's (tpms_pmv107j.c, tpms_toyota.c, tpms_ford.c); chip lengths and tones were measured on real sensors."""
from typing import Callable, NamedTuple
import numpy as np
from . import dsp

RANGES = [(314.9, 315.1)]
HOPS = 4                                  # the tones are measured this many times per window, which is about a chip long
STEP = 5e3                                # and this far apart, Hz
START, EVEN = 6.0, 0.6                    # least strength of the start (in sigma), and of the bits against the start
PIECE_S = 2.5                             # taken at once: more would only cost memory
TRIES = 3                                 # readings of one packet that are checked: each has a chance to pass by luck


def crc8(b, poly=0x13, c=0):
    for v in b:
        c ^= v
        for _ in range(8): c = (c << 1 ^ poly if c & 0x80 else c << 1) & 0xFF
    return c


def pmv107j(bits):
    """66 bits -> what the sensor said, or None if a check fails."""
    v = int("".join(map(str, bits)), 2); b = v.to_bytes(9, "big")
    if crc8(b[:8]) != b[8] or b[5] ^ b[6] != 0xFF: return None
    if b[4] & 4 or b[5] < 40 or b[7] > 165: return None                     # always 0; below an empty tire; above 125 °C
    kpa = round((b[5] - 40) * 2.48, 1); c = b[7] - 40
    return dict(model="PMV-107J", type="TPMS", id=f"{v >> 38:08x}", battery_ok=int(not b[4] & 32), counter=b[4] >> 3 & 3, rapid_change=b[4] >> 1 & 1,
                failed="FAIL" if b[4] & 1 else "OK", pressure_kPa=kpa, temperature_C=float(c), mic="CRC")


def toyota(bits):
    """72 bits of a PMV-C210."""
    b = np.packbits(bits).tobytes(); p = (b[4] & 127) << 1 | b[5] >> 7; t = (b[5] & 127) << 1 | b[6] >> 7
    if crc8(b[:8], 0x07, 0x80) != b[8] or p ^ b[7] != 0xFF or p < 28 or t > 165: return None                        # below an empty tire; above 125 °C
    return dict(model="Toyota", type="TPMS", id=b[:4].hex(), status=b[4] & 128 | b[6] & 127, pressure_PSI=p * 0.25 - 7, temperature_C=float(t - 40), mic="CRC")


def ford(bits):
    """64 bits of a Ford sensor. Its check is only a sum of 8 bits, so what else is known of its flags has to fit too."""
    b = np.packbits(bits).tobytes(); f = b[6]; p = ((f & 32) << 3 | b[4]) * 0.25; mode = {0x44: "moving", 4: "at rest", 8: "learn"}.get(f & 0x4C)
    if sum(b[:7]) & 255 != b[7] or f & 0x90 or f & 3 in (0, 3) or not mode or not 5 <= p <= 100: return None
    m = dict(model="Ford", type="TPMS", id=b[:4].hex(), pressure_PSI=p, moving=int(mode == "moving"), learn=int(mode == "learn"), code=b[4:7].hex(), mic="CHECKSUM")
    return m if b[5] & 128 else dict(m, temperature_C=float(b[5] - 56))


class Kind(NamedTuple):
    chip: float                           # s, as measured
    spread: float                         # how far off a sensor's clock may be
    window: float                         # s, what the tones are measured over
    lo: float                             # where the lower tone may be, MHz
    hi: float
    apart: tuple                          # between the two tones, Hz
    start: str                            # chips before the bits, 1 = the higher tone
    cells: int
    differential: bool
    least: float                          # strength of a chip on average, in sigma
    parse: Callable


KINDS = (
    Kind(100.5e-6, 0.012, 100e-6, 314.89, 314.99, (70e3, 80e3, 90e3), "00000011111100", 66, True, 1.8, pmv107j),
    Kind(49.7e-6, 0.009, 50e-6, 314.92, 315.00, (45e3, 50e3), "01010101001111", 72, True, 1.7, toyota),
    Kind(52.0e-6, 0.009, 50e-6, 314.94, 315.08, (50e3, 60e3, 70e3), "01010101010101010110", 64, False, 2.0, ford),
)


def _differential(d, first):
    """The best bit sequence for rows of chip values (positive = the higher tone), when the chip before them was `first` (+1, -1).
    -> (bits, strength summed over the chips)"""
    K, cells = len(d), d.shape[1] // 2; same = d[:, 0::2] + d[:, 1::2]; flip = d[:, 0::2] - d[:, 1::2]                     # a 1 keeps its tone, a 0 changes it
    up = np.full(K, 0 if first > 0 else -np.inf); dn = np.full(K, -np.inf if first > 0 else 0); back = np.empty((K, cells, 2), np.uint8)
    for i in range(cells):                                                                         # up, dn: the last chip was the higher, lower tone
        u0, u1 = up - flip[:, i], dn + same[:, i]; d0, d1 = dn + flip[:, i], up - same[:, i]
        back[:, i, 0] = u1 > u0; back[:, i, 1] = d1 > d0; up, dn = np.maximum(u0, u1), np.maximum(d0, d1)
    s = (dn > up).astype(int); best = np.maximum(up, dn); bits = np.empty((K, cells), np.uint8); r = np.arange(K)
    for i in range(cells - 1, -1, -1): bits[:, i] = back[r, i, s]; s = s ^ bits[:, i]
    return bits, best


def _manchester(d):
    """The same for Manchester coding, where every bit stands alone: a 1 starts on the higher tone, a 0 ends on it."""
    c = d[:, 0::2] - d[:, 1::2]; return (c > 0).astype(np.uint8), np.abs(c).sum(axis=1)


def _tones(y, fo, mid, window, lo, hi):
    """Strength of every tone from lo to hi (MHz) over time, HOPS times per window, each tone's own background taken off and in
    units of its noise. -> (tone x time, seconds per step)"""
    w = int(round(window * fo)); hop = w // HOPS; n = (len(y) - w) // hop + 1
    if n < 1: return None
    f = (lo - mid) * 1e6 + STEP * np.arange(int(round((hi - lo) * 1e6 / STEP)) + 1); E = np.exp(-2j * np.pi * np.outer(np.arange(w), f) / fo).astype(np.complex64)
    M = np.empty((len(f), n), np.float32); V = np.lib.stride_tricks.sliding_window_view(y, w)[::hop]
    for i in range(0, n, 20000): M[:, i:i + 20000] = np.abs(np.ascontiguousarray(V[i:i + 20000]) @ E).T
    q = M[:, ::max(1, n // 20000)].copy(); med = np.median(q, axis=1, keepdims=True); M -= med; M /= np.median(np.abs(q - med), axis=1, keepdims=True) * 1.4826 + 1e-9
    return M, hop / fo


def _starts(M, step, k):
    """Where the chips of a start stand out: [(strength, time step, lower tone, higher tone)], the best few of each packet's length."""
    pre = np.array([1 if c == "1" else -1 for c in k.start], np.float32); at = np.round(np.arange(len(pre)) * k.chip / step).astype(int); long = (len(pre) + 2 * k.cells) * k.chip
    n = M.shape[1] - int(long * (1 + k.spread) / step) - HOPS; found = []; gap = int(0.8 * long / step)
    if n < HOPS: return found
    for apart in k.apart:
        sep = int(round(apart / STEP)); m = n // HOPS * HOPS; best = np.full(m, -np.inf, np.float32); lo = np.zeros(m, np.uint8)
        for a in range(len(M) - sep):                                                             # tone by tone, which keeps it in the processor's cache
            d = M[a + sep] - M[a]; P = np.zeros(m, np.float32)
            for c, i in zip(pre, at): (np.add if c > 0 else np.subtract)(P, d[i:i + m], out=P)
            lo[P > best] = a; np.maximum(best, P, out=best)
        best /= np.sqrt(2 * len(pre)); r = np.arange(0, m, HOPS) + best.reshape(-1, HOPS).argmax(axis=1); r = r[best[r] >= START]             # the best of each chip's length
        found += [(float(best[i]), int(i), int(lo[i]), int(lo[i]) + sep) for i in r]
    found.sort(reverse=True); out = []; used = np.zeros(n, np.uint8)
    for f in found:
        if used[f[1]] >= 6: continue
        used[max(0, f[1] - gap):f[1] + gap + 1] += 1; out.append(f)
        if len(out) >= 400: break
    return out


def _read(M, step, k):
    """The packets of one kind of sensor: [(time step, lower tone, higher tone, sigma of a chip, message)]"""
    S = _starts(M, step, k); rows, info = [], []; pre = np.array([1 if c == "1" else -1 for c in k.start], np.float32); L = len(pre); chips = L + 2 * k.cells
    for _, i, lo, hi in S:
        d = M[hi] - M[lo]
        for o in (-1, 0, 1):
            for p in np.arange(-k.spread, k.spread + 1e-6, 0.003):
                at = i + o + np.arange(chips) * k.chip * (1 + p) / step
                if at[0] < 0 or at[-1] >= len(d) - 1: continue
                a = at.astype(int); u = at - a; rows.append(d[a] * (1 - u) + d[a + 1] * u); info.append((i + o, lo, hi))
    if not rows: return []
    D = np.array(rows, np.float32) / np.sqrt(2); top = 2.5 * np.median(np.abs(D), axis=1, keepdims=True); D = np.clip(D, -top, top)      # a click counts little
    head = (D[:, :L] @ pre) / L
    bits, whole = _differential(D[:, L:], int(pre[-1])) if k.differential else _manchester(D[:, L:]); whole = whole / (2 * k.cells); out, tried = [], []
    for j in np.argsort(-(whole + head * L / chips)):
        if whole[j] < k.least or whole[j] < EVEN * head[j] or head[j] < EVEN * whole[j]: continue
        i, lo, hi = info[j]; near = [e for e in tried if abs(e[0] - i) * step < 0.8 * chips * k.chip]
        if any(e[1] for e in near) or len(near) >= TRIES: continue
        m = k.parse(bits[j]); tried.append((i, m is not None))
        if m: out.append((i, lo, hi, whole[j], m))
    return out


def _line(m):
    kpa = m["pressure_kPa"] if "pressure_kPa" in m else m["pressure_PSI"] * 6.894757; out = [f"tire {kpa:.0f} kPa ({kpa / 6.894757:.0f} psi)"]
    if "temperature_C" in m: out.append(f"{m['temperature_C']:.0f} °C")
    if "battery_ok" in m: out.append("battery " + ("ok" if m["battery_ok"] else "LOW"))
    return ", ".join(out + ["moving"] * bool(m.get("moving")))


def _fits(k, fs, fc_mhz): return k.lo - 0.01 > fc_mhz - fs / 2e6 and k.hi + k.apart[-1] / 1e6 + 0.01 < fc_mhz + fs / 2e6


def covers(fs, fc_mhz): return any(_fits(k, fs, fc_mhz) for k in KINDS)


def decode(x, fs, fc_mhz):
    ks = [k for k in KINDS if _fits(k, fs, fc_mhz)]
    if not ks or len(x) < 0.02 * fs: return []
    n = int(PIECE_S * fs); lap = int(0.02 * fs); out = []                    # a packet across the end of a piece is whole in the next
    for a in range(0, max(1, len(x) - lap), n):
        for m in _piece(x[a:a + n + lap], fs, fc_mhz, ks):
            m["t"] += a / fs
            if not any(o["id"] == m["id"] and abs(o["t"] - m["t"]) < 0.005 for o in out): out.append(m)
    return sorted(out, key=lambda m: m["t"])


def _piece(x, fs, fc_mhz, ks):
    mid = 315.0; y, fo = dsp.Channeliser(x, fs).channel((mid - fc_mhz) * 1e6, 300e3, 320e3); out = []
    for window in sorted({k.window for k in ks}):
        same = [k for k in ks if k.window == window]; lo = min(k.lo for k in same); r = _tones(y, fo, mid, window, lo, max(k.hi + k.apart[-1] / 1e6 for k in same))
        if r is None: continue
        M, step = r
        for k in same:
            c = int(round((k.lo - lo) * 1e6 / STEP)); f0 = lo + c * STEP / 1e6
            for i, a, b, whole, m in _read(M[c:c + int(round(((k.hi - k.lo) * 1e6 + k.apart[-1]) / STEP)) + 1], step, k):
                snr = 20 * np.log10(0.886 + 0.463 * np.sqrt(2) * whole)                    # a tone against the noise's strength, from the noise's own mean and spread
                out.append(dict(m, snr=round(float(snr), 1), freq=round(float(f0 + (a + b) / 2 * STEP / 1e6), 3), t=float(i * step), summary=_line(m)))
    return out
