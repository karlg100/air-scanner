"""The parts the data decoders share.

Bits are recovered without a tracking loop: every capture is sliced at several fixed timing phases and each decoder keeps
what passes its checksum. The packets are short and both ends run on crystals, so one phase stays right for a whole
packet, and a burst needs no time to lock."""
import numpy as np


def good_len(n, k=1):
    """The next length >= n that is a multiple of k and quick to transform (no prime factor above 5 beyond k's)."""
    m = -(-int(n) // k); best = None; a = 1
    while a < 2 * m:
        b = a
        while b < 2 * m:
            c = b
            while c < m: c *= 2
            if best is None or c < best: best = c
            b *= 3
        a *= 5
    return best * k


class Channeliser:
    """One capture, transformed once; channel() then takes any narrow channel out of it at any sample rate."""
    def __init__(self, x, fs):
        self.fs = float(fs); self.dur = len(x) / fs
        self.k = max(1, int(round(fs / 250)))                      # so that rates in steps of 250 Hz come out exact
        self.n = good_len(len(x), self.k)
        self.X = np.fft.fft(np.asarray(x, np.complex64), self.n)

    def channel(self, df, bw, fs_out):
        """The channel at `df` Hz from the centre, `bw` Hz wide, at about fs_out (Hz). -> (complex samples, rate)"""
        m = int(round(self.n * fs_out / self.fs)); m = min(max(m, 16), self.n)
        f = np.fft.fftfreq(m, 1 / m)                               # bin offsets
        c = int(round(df / self.fs * self.n)); w = bw / 2 / self.fs * self.n
        H = np.clip((1.25 * w - np.abs(f)) / (0.25 * w), 0, 1)     # flat over the channel, a quarter of it to fall off
        y = np.fft.ifft(self.X[(c + f.astype(int)) % self.n] * H.astype(np.float32)) * (m / self.n)
        fo = self.fs * m / self.n
        return y[: int(self.dur * fo)].astype(np.complex64), fo


def discriminate(y, fs):
    """Instantaneous frequency in Hz."""
    if len(y) < 2: return np.zeros(len(y), np.float32)
    d = np.angle(y[1:] * np.conj(y[:-1])) * (fs / (2 * np.pi))
    return np.concatenate([d[:1], d]).astype(np.float32)


def movavg(x, n):
    n = max(1, int(round(n)))
    if n == 1 or len(x) < n: return x
    c = np.cumsum(np.concatenate([np.zeros(1, x.dtype), x]), dtype=np.complex128 if np.iscomplexobj(x) else np.float64)
    r = (c[n:] - c[:-n]) / n
    return np.concatenate([np.full((n - 1) // 2, r[0]), r, np.full(n // 2, r[-1])])


def bursts(y, fs, min_s, join_s=0.003, over_db=6.0):
    """Stretches where the channel carries a signal: [(start, end)] in samples. A signal that never pauses is one stretch."""
    p = movavg(np.abs(y) ** 2, fs * min(1e-3, min_s / 4)); step = max(1, int(fs * 2e-4)); q = p[::step]
    if not len(q): return []
    floor = np.percentile(q, 20); on = q > floor * 10 ** (over_db / 10)
    if np.median(q) > 0 and np.percentile(q, 5) > 0 and np.percentile(q, 95) / np.percentile(q, 5) < 4: return [(0, len(y))]
    e = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(np.int8), [0]]))); R = []
    for a, b in zip(e[::2], e[1::2]):
        if R and (a - R[-1][1]) * step < join_s * fs: R[-1][1] = b
        else: R.append([a, b])
    return [(a * step, min(b * step, len(y))) for a, b in R if (b - a) * step >= min_s * fs]


def fsk_soft(y, fs, baud, a=0, b=None):
    """Matched-filtered FSK for samples a..b with the tuning error taken out: positive = the higher frequency."""
    d = discriminate(y[a:b], fs)
    s = movavg(d, fs / baud)
    lo, hi = np.percentile(s, [10, 90])
    return s - (lo + hi) / 2


def afsk_soft(audio, fs, mark, space, baud, space_gain=1.0):
    """Tone keying in audio: positive = mark. Compares the two tones' strength over one bit."""
    t = np.arange(len(audio)) / fs; w = fs / baud
    m = np.abs(movavg(audio * np.exp(-2j * np.pi * mark * t), w)); s = np.abs(movavg(audio * np.exp(-2j * np.pi * space * t), w))
    return m - space_gain * s


def slices(soft, fs, baud, phases=8):
    """The bit stream at each timing phase: yields (bits, time of the first bit in s)."""
    sps = fs / baud
    n = int((len(soft) - 1) / sps)
    if n < 8: return
    k = np.arange(n) * sps
    for p in range(phases):
        o = p * sps / phases; i = (k + o).astype(int)
        yield (soft[i[i < len(soft)]] > 0).astype(np.uint8), o / fs


def find(bits, pattern, errors=0):
    """Where `pattern` (list or '0101' string) occurs in bits with at most `errors` wrong bits."""
    p = np.array([int(c) for c in pattern], np.int8) * 2 - 1
    if len(bits) < len(p): return np.zeros(0, int)
    c = np.correlate(bits.astype(np.float32) * 2 - 1, p.astype(np.float32), "valid")
    return np.flatnonzero(c >= len(p) - 2 * errors - 0.5)


def bits_of(value, n):
    return format(value, f"0{n}b")


# ---- HDLC (AX.25 and AIS) ----
_CRC = np.zeros(256, int)
for _i in range(256):
    _c = _i
    for _ in range(8): _c = (_c >> 1) ^ (0x8408 if _c & 1 else 0)
    _CRC[_i] = _c


def crc_x25(b):
    """The HDLC frame check over a whole frame with its two check bytes: 0xF0B8 when it's intact."""
    c = 0xFFFF
    for v in b: c = (c >> 8) ^ int(_CRC[(c ^ v) & 0xFF])
    return c


def hdlc(bits, min_bytes, max_bytes):
    """Intact frames in a sliced, still NRZI-coded stream: yields (bit position, bytes without the check bytes)."""
    if len(bits) < 8 * min_bytes: return
    s = np.empty(len(bits), np.uint8); s[0] = 1; s[1:] = bits[1:] == bits[:-1]            # NRZI: no change = 1
    F = find(s, "01111110")
    if len(F) < 2: return
    text = (s + 48).tobytes().decode()
    for i, j in zip(F[:-1], F[1:]):
        if not 8 * (min_bytes + 2) <= j - i - 8 <= 10 * (max_bytes + 2): continue
        r = text[i + 8:j]
        if "111111" in r: continue
        r = r.replace("111110", "11111")
        if len(r) % 8: continue
        b = np.packbits(np.frombuffer(r.encode(), np.uint8) - 48, bitorder="little").tobytes()
        if crc_x25(b) == 0xF0B8: yield int(i), b[:-2]


def unique(items, near_s=0.05):
    """The same message found at several timing phases, once: items are (t, key, value), t in s."""
    out = {}
    for t, k, v in sorted(items, key=lambda i: i[0]):
        L = out.setdefault(k, [])
        if not L or t - L[-1][0] > near_s: L.append((t, v))
    return [v for t, v in sorted(((t, v) for L in out.values() for t, v in L), key=lambda e: e[0])]


# ---- BCH(31,21) with an even parity bit: POCSAG and FLEX code words ----
def _syndrome(w):
    """Remainder of the 31-bit word (first bit = highest power) by x^10+x^9+x^8+x^6+x^5+x^3+1."""
    for i in range(30, 9, -1):
        if w >> i & 1: w ^= 0x769 << (i - 10)
    return w


_FIX = {}
for _i in range(31):
    _FIX[_syndrome(1 << _i)] = 1 << _i
    for _j in range(_i): _FIX.setdefault(_syndrome(1 << _i | 1 << _j), 1 << _i | 1 << _j)


def bch_fix(word, max_errors=2):
    """A 32-bit code word (31 bits + even parity) with up to `max_errors` wrong bits put right, or None. -> (word, errors)"""
    w = word >> 1; s = _syndrome(w); e = 0
    if s:
        m = _FIX.get(s)
        if m is None: return None
        w ^= m; e = bin(m).count("1")
    if bin(w).count("1") % 2 != (word & 1): e += 1
    return ((w << 1) | bin(w).count("1") % 2, e) if e <= max_errors else None


def bch_make(data21):
    """The 32-bit code word for 21 data bits."""
    w = data21 << 10; w |= _syndrome(w)
    return (w << 1) | bin(w).count("1") % 2
