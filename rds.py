"""RDS (Radio Data System) from broadcast FM: which station it is and what it says is playing. numpy only.

Stations send 1187.5 bit/s on a 57 kHz subcarrier next to the stereo sound: a station code (PI, which gives a US station's
call sign), an 8-character name, 64 characters of free text (usually the song), the kind of programme, and on some
stations the song's title and artist marked as such (RadioText+). Every 26-bit block carries a checksum.

  Channelizer   wide I/Q -> one 200 kHz channel per station, all from the same FFT, so a single 2.4 MS/s recording gives
                every station within 2 MHz
  discriminator channel I/Q -> multiplex (sound, 19 kHz pilot, 57 kHz RDS)
  Bits          multiplex -> bits: mix 57 kHz down, matched filter, clock and carrier phase per quarter second
  Groups        bits -> checked 4-block groups: finds the block rhythm, repairs bursts of up to 2 wrong bits
  Weak          the same multiplex, for a station too weak for that: only its PI code, from every repeat of it added up
  Station       groups -> fields. A value is used only once it has been received twice the same (text: every segment twice).

IEC 62106 (RDS) and NRSC-4-B (RBDS: US programme types and call signs).
"""
import time
from fractions import Fraction
from math import gcd

import numpy as np

from audio import FIR, DecimFIR, lowpass

BITRATE = 1187.5
FS_SYM = 19000.0                 # 16 samples per bit
SPB = 16
BLOCK_S = 0.25


# ---- wide I/Q -> channels ----
class Channelizer:
    """Cut channels out of wide I/Q, every one from the same FFT (overlap-save), each at the sample rate it asks for.
    want: {key: (offset Hz, output rate, half width Hz, edge Hz)}. feed(x) -> {key: complex64 at that rate}. The output
    rates may be any fraction of fs: HD Radio needs 744187.5 S/s out of 2.4 MS/s."""
    def __init__(self, fs, want, block_s=0.13):
        self.fs = int(fs); u = 1
        ratio = {k: Fraction(w[1]).limit_denominator(1000) / self.fs for k, w in want.items()}
        for r in ratio.values(): u = u * r.denominator // gcd(u, r.denominator)      # blocks of u samples give whole outputs
        nb = max(8, round(self.fs * block_s / u)); self.N = u * nb; self.V = u * max(1, nb // 8)
        self.buf = np.zeros(self.V, np.complex64); self.n = 0; self.ch = {}
        for key, (off, rate, half, edge) in want.items():
            M = int(self.N * ratio[key]); f = np.abs(np.fft.fftfreq(M, 1 / float(rate)))
            w = np.clip((half + edge - f) / edge, 0, 1)
            self.ch[key] = (int(round(off * self.N / self.fs)), M, int(self.V * ratio[key]),
                            ((0.5 - 0.5 * np.cos(np.pi * w)) * M / self.N).astype(np.float32))

    def feed(self, x):
        self.buf = np.concatenate([self.buf, np.asarray(x, np.complex64)]); out = {k: [] for k in self.ch}; i = 0
        while len(self.buf) - i >= self.N:
            X = np.fft.fft(self.buf[i:i + self.N])
            for key, (k, M, v, w) in self.ch.items():
                y = np.fft.ifft(np.fft.ifftshift(X[(np.arange(M) - M // 2 + k) % self.N]) * w)[v:]
                out[key].append((y * np.exp(-2j * np.pi * ((k * self.n) % self.N) / self.N)).astype(np.complex64))     # one phase origin for all blocks
            i += self.N - self.V; self.n += self.N - self.V
        self.buf = self.buf[i:]
        return {k: (np.concatenate(v) if v else np.zeros(0, np.complex64)) for k, v in out.items()}


class Discriminator:
    """Channel I/Q -> multiplex: instantaneous frequency in units of the 75 kHz peak deviation."""
    def __init__(self, fs): self.k = fs / (2 * np.pi * 75e3); self.prev = np.complex64(1)

    def __call__(self, z):
        if not len(z): return np.zeros(0, np.float32)
        zz = np.concatenate([[self.prev], z]); self.prev = zz[-1]
        return (np.angle(zz[1:] * np.conj(zz[:-1])) * self.k).astype(np.float32)


def pilot_db(mpx, fs):
    """How far the 19 kHz stereo pilot stands over its surroundings (dB). Over about 10: a stereo FM station."""
    n = min(len(mpx), int(fs)); n -= n % 2
    if n < fs / 10: return 0.0
    P = np.abs(np.fft.rfft(mpx[:n] * np.hanning(n))) ** 2; df = fs / n
    a = P[int(18990 / df):int(19010 / df) + 1].max(); b = np.median(np.r_[P[int(17000 / df):int(18700 / df)], P[int(19300 / df):int(21000 / df)]])
    # the pilot is one line and noise is spread over all of them: compare in a 100 Hz bandwidth, whatever the length
    return float(10 * np.log10((a + 1e-20) / (b * max(1.0, 100 / df) + 1e-20)))


# ---- multiplex -> bits ----
class Bits:
    """Multiplex at fs -> RDS bits with a confidence each. Works with or without a stereo pilot."""
    def __init__(self, fs):
        self.fs = fs; self.D = max(1, int(fs // 40000)); self.f1 = fs / self.D
        self.lp = DecimFIR(lowpass(2600, fs, 32 * self.D + 1), self.D)
        self.n = 0; self.t = 0.0                           # t: next output instant, in samples at f1 from the start of `y`
        self.y = np.zeros(0, np.complex64); self.s = np.zeros(0, np.complex64)
        self.s0 = 0                                        # absolute index (at FS_SYM) of s[0]
        self.next = None                                   # absolute index of the next bit
        self.ph = None; self.acc = 0j; self.en = np.zeros(SPB); self.last = None
        self.q = 0.0                                       # signal quality 0..1: how much of the energy is on the data axis
        t = (np.arange(SPB + 1) - SPB / 2)
        self.h = np.sinc(2 * 2400 / FS_SYM * t) * np.hanning(SPB + 3)[1:-1]; self.h = (self.h / self.h.sum()).astype(np.float32)
        self.mf = FIR(self.h)

    def feed(self, mpx):
        """-> (bits uint8, confidence float)"""
        n = len(mpx)
        if not n: return np.zeros(0, np.uint8), np.zeros(0)
        cyc = (57000.0 / self.fs) * np.arange(n) + (57000.0 * self.n / self.fs) % 1.0; self.n += n
        z = self.lp(np.asarray(mpx, np.float32) * np.exp(-2j * np.pi * (cyc % 1.0)).astype(np.complex64))
        self.y = np.concatenate([self.y, z]); r = self.f1 / FS_SYM
        m = int((len(self.y) - 1 - self.t) / r)
        if m > 0:                                          # to 16 samples per bit: linear interpolation (2.4 kHz of signal at 40+ kS/s)
            p = self.t + r * np.arange(m); i = p.astype(np.int64); f = (p - i).astype(np.float32)
            u = self.mf((self.y[i] * (1 - f) + self.y[i + 1] * f).astype(np.complex64)); self.s = np.concatenate([self.s, u])
            self.t += r * m; k = int(self.t); self.y = self.y[k:]; self.t -= k
        bits, conf = [], []; L = int(BLOCK_S * FS_SYM); L -= L % SPB
        while len(self.s) >= L + 2 * SPB:
            b, c = self._block(L); bits.append(b); conf.append(c); self.s = self.s[L:]; self.s0 += L
        return (np.concatenate(bits), np.concatenate(conf)) if bits else (np.zeros(0, np.uint8), np.zeros(0))

    def _block(self, L):
        # a bit is a pulse and its opposite half a bit later: the difference of the two halves is the matched filter
        m = self.s[:L + SPB]; m = m - m.mean(); d = m[:L] - m[SPB // 2:L + SPB // 2]
        e = (np.abs(d) ** 2).reshape(-1, SPB).mean(0); self.en = 0.6 * self.en + e
        k = int(np.argmax(self.en + 0.5 * (np.roll(self.en, 1) + np.roll(self.en, -1)))); g = (self.s0 + k) % SPB
        if self.next is None: self.next = self.s0 + k
        delta = (g - self.next) % SPB
        if delta > SPB // 2: delta -= SPB
        first = self.next + delta
        while first < self.s0: first += SPB
        idx = np.arange(first - self.s0, L, SPB); v = d[idx]; self.next = int(first + SPB * len(idx))
        s2 = np.sum(v ** 2); self.acc = 0.5 * self.acc + s2; ph = np.angle(self.acc) / 2
        if self.ph is not None:                            # squaring leaves two answers half a turn apart: stay with the last one
            while ph - self.ph > np.pi / 2: ph -= np.pi
            while ph - self.ph < -np.pi / 2: ph += np.pi
        self.ph = ph; r = (v * np.exp(-1j * ph)).real
        self.q = 0.7 * self.q + 0.3 * float(np.abs(s2) / (np.sum(np.abs(v) ** 2) + 1e-20))
        hard = (r > 0).astype(np.uint8); rr = np.r_[self.last if self.last is not None else (0, 0.0)]
        prev_b = np.r_[np.uint8(rr[0]), hard[:-1]]; prev_c = np.r_[rr[1], np.abs(r)[:-1]]
        if len(hard): self.last = (hard[-1], abs(r[-1]))
        return hard ^ prev_b, np.minimum(np.abs(r), prev_c)       # differential coding: a bit is a change


# ---- bits -> groups ----
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
G = 0x5B9                                                          # x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1


def crc(v, n=26):
    """Remainder of an n-bit word divided by the generator."""
    for i in range(n - 1, 9, -1):
        if v >> i & 1: v ^= G << (i - 10)
    return v


_POW = np.array([crc(1 << (25 - i)) for i in range(26)], np.int64)        # syndrome of a single 1 at bit i (first sent first)
_BURST = {}
for _i in range(26): _BURST.setdefault(int(_POW[_i]), 1 << (25 - _i))
for _i in range(25): _BURST.setdefault(int(_POW[_i] ^ _POW[_i + 1]), 3 << (24 - _i))      # one wrong channel bit makes two wrong bits


def encode(word, off):
    """16-bit word -> 26-bit block (for the tests)."""
    return word << 10 | (crc(word << 10) ^ OFFSETS[off])


class Groups:
    """Bits -> groups [(A, B, C, D)], a block that failed its checksum is None."""
    def __init__(self):
        self.b = np.zeros(0, np.uint8); self.sync = False; self.bad = 0; self.blocks = 0; self.ok = 0
        self.err = 0.0                                     # recent share of bad blocks: repairing is only safe when few are bad

    @staticmethod
    def _syn(b):
        """Syndrome of the 26 bits starting at every position."""
        W = np.lib.stride_tricks.sliding_window_view(b, 26); s = np.zeros(len(W), np.int64)
        for i in range(26): s ^= np.where(W[:, i], _POW[i], 0)
        return s

    @staticmethod
    def _word(b): return int("".join("1" if x else "0" for x in b), 2)

    def _block(self, p, names, fix):
        v = self._word(self.b[p:p + 26])
        for n in names:
            s = crc(v) ^ OFFSETS[n]
            if s == 0: return v >> 10
        if fix:
            for n in names:
                e = _BURST.get(crc(v) ^ OFFSETS[n])
                if e: return (v ^ e) >> 10
        return None

    def feed(self, bits):
        self.b = np.concatenate([self.b, bits]); out = []
        while True:
            if not self.sync:
                if len(self.b) < 26 * 9: return out
                s = self._syn(self.b); n = len(s) - 26 * 8
                if n <= 0: return out
                hit = [(s == OFFSETS[k]) for k in ("A", "B", "C", "D")]; hit[2] = hit[2] | (s == OFFSETS["C'"])
                # a position where at least 4 of the next 8 blocks check out in order: 1 in 10^9 by chance
                sc = sum(hit[j % 4][26 * j:26 * j + n].astype(int) for j in range(8)); p = np.flatnonzero(sc >= 4)
                if not len(p): self.b = self.b[n:]; return out
                self.b = self.b[p[0]:]; self.sync = True; self.bad = 0
            if len(self.b) < 104: return out
            g, nbad = [], 0
            for j, names in enumerate((("A",), ("B",), ("C", "C'"), ("D",))):
                w = self._block(26 * j, names, self.err < 0.35); g.append(w); nbad += w is None
            self.blocks += 4; self.ok += 4 - nbad; self.err = 0.9 * self.err + 0.1 * nbad / 4; self.bad = self.bad + 1 if nbad >= 3 else 0
            if self.bad >= 6: self.sync = False; self.b = self.b[1:]; continue
            self.b = self.b[104:]
            if nbad < 4: out.append(tuple(g))


# ---- the call sign of a weak station ----
_CODES = {}


def _codes(off="A"):
    """A block with every possible 16-bit word as it's on the air: 65536 x 27 values of -1 and 1, the last bit before it and
    its own 26, each the opposite of the one before where the data has a 1."""
    if off not in _CODES:
        w = np.arange(65536); s = np.zeros(65536, np.int64)
        for b in range(16): s ^= np.where(w >> b & 1, _POW[15 - b], 0)
        c = 1 - 2 * ((w << 10 | s ^ OFFSETS[off])[:, None] >> np.arange(25, -1, -1) & 1)
        _CODES[off] = np.concatenate([np.ones((65536, 1)), np.cumprod(c, axis=1)], 1).astype(np.float32)
    return _CODES[off]


class Carrier:
    """Multiplex -> one value per bit as sent (before differential decoding). Carrier and bit clock both come from the stereo pilot (57 kHz
    is 3 times 19 kHz, a bit is 16 of its cycles) and one steady offset from it, so they hold where the data itself is far below the noise. feed() takes a
    recording piece by piece and keeps little of it, so most of the work can be done while it's made; bits() does the rest."""
    def __init__(self, fs):
        self.fs = fs; self.D = int(fs // 1000); self.D2 = max(1, int(fs // 40000)); self.n = 0; self.rest = np.zeros(0, np.float32); self.p = []; self.y = []; self.off = 0.0
        self.lp = DecimFIR(lowpass(2600, fs, 32 * self.D2 + 1), self.D2)

    def feed(self, mpx):
        m = np.concatenate([self.rest, mpx]); size = self.D * 128; k = 0
        while len(m) - k >= size: self._block(m[k:k + size]); k += size
        self.rest = m[k:]; return self

    def _block(self, m):
        n = np.arange(self.n, self.n + len(m)); self.n += len(m); w = lambda hz: np.exp(-2j * np.pi * ((hz / self.fs * n) % 1.0))
        k = len(m) // self.D; self.p.append((m[:k * self.D] * w(19000.0)[:k * self.D]).reshape(k, self.D).mean(1)); self.y.append(self.lp((m * w(57000.0)).astype(np.complex64)).astype(np.complex64))

    def bits(self, listed=()):
        """None without a steady pilot. `listed`: the PI codes this channel's stations have, to find a very weak one's offset with."""
        if len(self.rest): self._block(self.rest); self.rest = self.rest[:0]
        fs, D, D2 = self.fs, self.D, self.D2; p = np.concatenate(self.p) if self.p else np.zeros(0); k = len(p); f1 = fs / D
        if k < 2000: return None
        P = np.fft.fft(p); f = np.fft.fftfreq(k, 1 / f1); i = int(np.argmax(np.abs(P) * (np.abs(f) < 4)))      # 4 Hz: a dongle 200 ppm off
        A = np.abs(P); far = (np.abs(f) > 4) & (np.abs(f) < 50)
        if A[i] <= A[far].max(): return None                         # lost samples smear the pilot: whatever came out would be made up
        P[np.abs(f - f[i]) > 3] = 0; ph = np.unwrap(np.angle(np.fft.ifft(P))); y = np.concatenate(self.y); f2 = fs / D2
        ty = np.arange(len(y)) / f2 - 16 * D2 / fs; ph = np.interp(ty, (np.arange(k) + 0.5) * D / fs, ph)
        def halves(df):                                              # 16 values per bit: one half of it less the next, data at df Hz from 3 pilots
            q = ph + 2 * np.pi * df / 3 * ty; z = y * np.exp(-3j * q); cyc = 19000.0 * ty + q / (2 * np.pi); c = np.arange(np.ceil(cyc[0]), cyc[-1])
            u = FIR(Bits(fs).h)((np.interp(c, cyc, z.real) + 1j * np.interp(c, cyc, z.imag)).astype(np.complex64))
            d = u[:-SPB // 2] - u[SPB // 2:]; return d[:len(d) - len(d) % SPB].reshape(-1, SPB)
        d = halves(0.0); self.off = _offset(d, listed)
        if self.off: d = halves(self.off)
        s2 = (d ** 2).sum(0); o = int(np.argmax(np.abs(s2))); return (d[:, o] * np.exp(-0.5j * np.angle(s2[o]))).real


def _offset(d, listed=(), span=6.0, clear=9.0, lines=12):
    """How far the data's carrier is from three times the pilot, in Hz: some stations' encoders run on a clock of their own (+2.5 Hz
    and -0.8 Hz were measured), and the bit clock is off with it. Squared, the data leaves a line at twice the offset, and what the bit clock adds
    lies k/48 of the offset beside it. Where no line stands out, the strongest ones are tried with the codes of the `listed` stations.
    0 when that shows nothing either."""
    n = len(d); N = 1 << int(np.ceil(np.log2(8 * n))); df = np.arange(-span, span, BITRATE / N / 2); F = []
    e = np.fft.fft(d ** 2, axis=1)
    for k in (0, 1, -1): F.append(np.fft.fft(e[:, k], N)[np.round((2 + k / 48) * df * N / BITRATE).astype(int) % N])
    turn = np.exp(2j * np.pi * np.arange(SPB) / SPB)[:, None]; p = (np.abs(F[0] + F[1] * turn + F[2] / turn) ** 2).max(0)
    i = int(np.argmax(p))
    if p[i] > clear * np.median(p): return float(df[i])
    if not len(listed) or n < 104 * 20: return 0.0
    tried = [(_listed_score(d, 0.0, listed), 0.0)]
    for _ in range(lines): i = int(np.argmax(p)); f = float(df[i]); tried.append((_listed_score(d, f, listed), f)); p[np.abs(df - f) < BITRATE / n] = 0
    s, f = max(tried); return f if s > 8.5 else 0.0                     # (noise reaches about 6)


def _listed_score(d, df, listed):
    """What the best of these codes would score (see Weak) with the data at this offset. Takes the nearest of the 16 values per bit, so
    it's quick and only a little worse than resampling."""
    t = np.arange(len(d) - 2) + 1; z = d.ravel(); shift = np.round(-SPB * df / 48 / BITRATE * t).astype(int); turn = np.exp(-2j * np.pi * df / BITRATE * t)
    v = [z[np.clip(t * SPB + o + shift, 0, len(z) - 1)] * turn for o in range(SPB)]; s2 = [np.sum(x ** 2) for x in v]; o = int(np.argmax(np.abs(s2)))
    r = _even((v[o] * np.exp(-0.5j * np.angle(s2[o]))).real); n = (len(r) - 130) // 104; i = np.arange(n)[:, None] * 104 + np.arange(27); C = _codes()[list(listed)]; best = -np.inf
    for o in range(104): X = r[o + i]; best = max(best, float(np.einsum("ij,ij->i", C @ (X.T @ X), C).max()))
    return (best / 27 - n) / np.sqrt(2 * n)


def soft_bits(mpx, fs, listed=()): return Carrier(fs).feed(mpx).bits(listed)


def _even(r):
    """Bits at an rms of 1, where clicks count for little."""
    r = np.clip(r / (np.sqrt(np.mean(r ** 2)) + 1e-20), -3, 3); return (r / (np.sqrt(np.mean(r ** 2)) + 1e-20)).astype(np.float32)


class Weak:
    """PI code of a station whose blocks don't pass their checksum. Every group starts with the same 26 bits, 11 times a
    second, but sent upside down or not depending on what came before. So for every possible PI at every position in the
    group, the squares of its match with each group are added up. feed() takes a recording each; what they say adds up too.
    Reads about 11 dB further down than Groups does."""
    NOISE = 2.7                                            # what a wrong code scores per recording (its best of 104 positions)
    def __init__(self): self.s = np.zeros(65536, np.float32); self.n = 0; self.groups = 0; self.tops = {}

    def feed(self, mpx, fs): return self.add(soft_bits(mpx, fs))

    def add(self, r):
        if r is None or len(r) < 104 * 20: return self
        r = _even(r); n = (len(r) - 130) // 104; i = np.arange(n)[:, None] * 104 + np.arange(27); C = _codes(); best = np.full(65536, -np.inf, np.float32)
        for o in range(104):
            X = r[o + i]; best = np.maximum(best, np.einsum("ij,ij->i", C @ (X.T @ X), C))       # = the sum over groups of (match)^2
        t = int(np.argmax(best)); self.tops[t] = self.tops.get(t, 0) + 1
        self.s += (best / 27 - n) / np.sqrt(2 * n); self.groups = n; self.n += 1; return self

    def best(self, listed=()):
        """The PI, or None while it's uncertain. In noise the best of all the codes scores about 6 in one recording. A second
        code nearly as good means a few bits are still open: the best one has to be over 1000 times as likely. One of the
        codes `listed` for this frequency needs less: there are a few hundred of them, not 65536, that noise could hit. Any other
        has to be very clear, or come out on top of two recordings on its own."""
        if not self.n: return None
        a, b = np.argpartition(self.s, -2)[-2:]
        if self.s[a] < self.s[b]: a, b = b, a
        sure = (self.s[a] - self.NOISE * self.n) / np.sqrt(self.n)
        if sure < (2.6 + 1.9 / np.sqrt(self.n) if a in listed else 6.2): return None
        if a not in listed and sure < 12 and self.tops.get(int(a), 0) < 2: return None
        snr = self.s[a] / self.n * np.sqrt(2 / self.groups)
        return int(a) if 0.5 * snr / (1 + snr) * np.sqrt(2 * self.groups) * (self.s[a] - self.s[b]) >= 7 else None

    @property
    def pi(self): return self.best()

    @staticmethod
    def has(r, pi):
        """Is this station's code in the bits? Much quicker than looking for all of them."""
        if r is None or len(r) < 104 * 20: return False
        r = _even(r); n = (len(r) - 130) // 104; i = np.arange(n)[:, None] * 104 + np.arange(27); a = _codes()[pi]
        return max(float(np.sum((r[o + i] @ a) ** 2)) for o in range(104)) / 27 - n > 6 * np.sqrt(2 * n)


def _lse(x):
    m = x.max(1, keepdims=True); return m[:, 0] + np.log(np.exp(x - m).sum(1))


_WORD = np.arange(65536); _TYPE = _WORD >> 11; _LOW = _WORD & 31                                             # what a block B says
_CHARS = np.array([13, *range(32, 127)]); _PAIRS = (_CHARS[:, None] << 8 | _CHARS).ravel()                     # two printable characters


class Repeats:
    """Name and text of a weak station whose PI is known, from adding up their repeats: a name is sent about once a second, a
    text every few seconds, always in the same pieces. Which piece a group holds is itself uncertain, so every group counts
    for each piece by how likely it is, helped by the order pieces come in. A piece is used once it stands far out of the noise."""
    STEP = 0.94                                            # how often the next piece is the one after the last
    FLIP = 4                                               # this many groups must speak for a new text
    LOOK = 17                                              # groups (1.5 s) that are taken to show one name; many stations change it all the time
    NAME, TEXT = (("D", True),), (("C", False), ("D", True))       # where two characters are, and whether the block is known by how it ends
    SAME = 5.0                                             # head start (as a log likelihood) of "the same name again" over "another one"

    def __init__(self, pi):
        self.pi = pi; self.prior = np.full(1024, 1 / 1024.0); self.pty = None; self.types = np.zeros(64); self.shown = []; self.texts = []; self.fed = 0; self.new_text()

    def new_text(self):
        """Some time went by: the next recording may find another text. (One seen before is recognised.)"""
        self.ab = None; self.now = None

    def _flag(self, a, b):
        """Stations flip the A/B flag with a new text, some every few seconds. From how likely each group is text under A and
        under B: the most likely course of the flag, a flip costing FLIP groups, as [(flag, from group, to group)]."""
        d = np.zeros(2) if self.ab is None else np.array([-1.0, 1.0]) * (self.ab * 2 - 1) * self.FLIP / 2; back = []
        for x in np.stack([a, b], 1):
            back.append(d[::-1] - self.FLIP > d); d = np.maximum(d, d[::-1] - self.FLIP) + x
        f = [int(np.argmax(d))]
        for c in back[:0:-1]: f.append(f[-1] ^ int(c[f[-1]]))
        f = np.array(f[::-1]); at = [0, *(np.flatnonzero(np.diff(f)) + 1), len(f)]; return [(int(f[g]), g, h) for g, h in zip(at, at[1:])]

    def _text(self, ab, e):
        """Add what one stretch without a flip says of the text to the same text's earlier ones."""
        e["l"] = self._said(e["v"], self.TEXT); o = self.now if ab == self.ab else None; self.ab = ab
        if o is None or not self._join(e, [o], -self.SAME, self.TEXT): self.texts.append(e); self.now = e
        if self._join(self.now, others := [o for o in self.texts if o is not self.now], self.SAME, self.TEXT): self.texts = others; self.now = self.last
        self.now["fed"] = self.fed; self.texts = [o for o in self.texts if o is not self.now][-7:] + [self.now]

    @staticmethod
    def _said(v, how):
        """How much better the best two characters per piece explain these sums than chance does (log likelihood)."""
        out = 0.0
        for i, (off, end) in enumerate(how):
            C = _codes(off)[_PAIRS]; C = C * C[:, -1:] if end else C; out += float((_lse(v[i::len(how)] @ C.T) - np.log(len(C))).sum())
        return out

    def _join(self, e, among, least, how):
        """Add e to the one of `among` that shows the same, if one explanation for both is better than two by `least`."""
        g = [self._said(e["v"] + o["v"], how) - e["l"] - o["l"] for o in among]; i = int(np.argmax(g)) if g else 0
        if not g or g[i] < least: return False
        o = self.last = among[i]; o["v"] += e["v"]; o["w"] += e["w"]; o["n"] += e["n"]; o["l"] = self._said(o["v"], how); return True

    def feed(self, soft):
        r = _even(soft); a = _codes()[self.pi]; n = (len(r) - 130) // 104
        if n < 20: return self
        i = np.arange(n)[:, None] * 104 + np.arange(27); o = max(range(104), key=lambda k: float(np.sum((r[k + i] @ a) ** 2)))
        X = r[o + np.arange((len(r) - o - 1) // 104)[:, None] * 104 + np.arange(105)]; m = X[:, :27] @ a
        amp = np.sqrt(max(float(np.mean(m ** 2)) - 27, 1.0)) / 27; k = amp / max(1 - amp ** 2, 0.05); self.noise = max(1 - amp ** 2, 0.05)
        # which way up each group starts: block A says so, and it's the end of the group before as well
        up = np.tanh(np.clip(k * m, -20, 20)); up_b = up * a[-1]; up_end = np.r_[up[1:], 0]
        xb = k * X[:, 26:53] * up_b[:, None]; same = _WORD >> 5 & 63                    # TP and PTY: the same in every group
        L = xb[:150] @ _codes("B").T; L -= L.max(1, keepdims=True)
        self.types = self.types / 2 + [_lse(L[:, same == j]).sum() for j in range(64)]         # (halved: programmes change, over a few recordings)
        t = int(np.argmax(self.types)); W = _WORD[same == t]; y = self.types.reshape(2, 32).max(0); self.pty = t & 31 if y[t & 31] - np.delete(y, t & 31).max() > 5 else None
        L = xb @ _codes("B")[W].T; L -= L.max(1, keepdims=True)
        P = self._pieces(L); ty, low = _TYPE[W], _LOW[W]; u = P * _codes("B")[W, -1] * up_b[:, None]
        w = np.stack([P[:, (ty >> 1 == 0) & (low & 3 == j)].sum(1) for j in range(4)]) * up_end; self._shown(k * w, X[:, 78:105])
        self.fed += 1
        for ab, g, h in self._flag(*(P[:, (ty == 4) & (low >> 4 == ab)].sum(1) for ab in (0, 1))):
            c = [(ty == 4) & (low == (ab << 4 | j)) for j in range(16)]; e = dict(v=np.zeros((32, 27)), w=np.zeros((32, 2)), n=1)       # C and D of piece 0, of piece 1, ...
            self._add(e["v"], e["w"], slice(0, 32, 2), k * np.stack([u[g:h, q].sum(1) for q in c]), X[g:h, 52:79])
            self._add(e["v"], e["w"], slice(1, 32, 2), k * np.stack([P[g:h, q].sum(1) for q in c]) * up_end[g:h], X[g:h, 78:105]); self._text(ab, e)
        self.k = k; return self

    def _shown(self, w, x):
        """Sort short looks at the name by what they show: two belong together when one name explains both better than two do."""
        for a in range(0, w.shape[1] - self.LOOK // 2, self.LOOK):
            e = dict(v=np.zeros((4, 27)), w=np.zeros((4, 2)), n=1); self._add(e["v"], e["w"], slice(None), w[:, a:a + self.LOOK], x[a:a + self.LOOK]); e["l"] = self._said(e["v"], self.NAME)
            if not self._join(e, self.shown, -self.SAME, self.NAME): self.shown.append(e)
        for e in sorted(self.shown, key=lambda e: e["n"]):
            if self._join(e, [o for o in self.shown if o is not e], -self.SAME, self.NAME): self.shown = [o for o in self.shown if o is not e]
        self.shown = sorted(self.shown, key=lambda e: -e["n"])[:16]

    def _add(self, v, s, at, w, x):
        v[at] += w @ x; s[at] += np.stack([(w ** 2).sum(1), np.abs(w).sum(1)], 1)

    def _pieces(self, L):
        """Probability of every block B in every group. States: the last piece of the name and the last of the text."""
        i = _WORD[(_WORD >> 5 & 63) == 0]; ty, low = _TYPE[i], _LOW[i]
        n0, n2 = [(ty >> 1 == 0) & (low & 3 == j) for j in range(4)], [(ty == 4) & (low & 15 == j) for j in range(16)]; rest = (ty >> 1 != 0) & (ty != 4)
        move = lambda n: np.where((np.arange(n) - np.arange(n)[:, None]) % n == 1, self.STEP, (1 - self.STEP) / (n - 1)); M0, M2 = move(4), move(16); G = len(L)
        for _ in range(6):
            Q = L + np.log(self.prior + 1e-9); E0 = np.stack([_lse(Q[:, c]) for c in n0], 1); E2 = np.stack([_lse(Q[:, c]) for c in n2], 1); E = _lse(Q[:, rest])
            z = np.maximum(np.maximum(E0.max(1), E2.max(1)), E); e0, e2, e = np.exp(E0 - z[:, None]) * 4, np.exp(E2 - z[:, None]) * 16, np.exp(E - z)
            f = [np.full((4, 16), 1 / 64)]
            for g in range(G): y = (M0.T @ f[g]) * e0[g][:, None] + (f[g] @ M2) * e2[g] + f[g] * e[g]; f.append(y / y.sum())
            b = np.ones((4, 16)); P = np.zeros_like(Q)
            for g in range(G - 1, -1, -1):
                x0, x2, x = (M0.T @ f[g]) * e0[g][:, None] * b, (f[g] @ M2) * e2[g] * b, f[g] * e[g] * b; s = x0.sum() + x2.sum() + x.sum()
                for c, p, l in [*zip(n0, x0.sum(1) / s, E0[g]), *zip(n2, x2.sum(0) / s, E2[g]), (rest, x.sum() / s, E[g])]: P[g, c] = np.exp(Q[g, c] - l) * p
                b = M0 @ (e0[g][:, None] * b) + (b * e2[g]) @ M2.T + e[g] * b; b /= b.max()
            self.prior = P.sum(0) + 0.02; self.prior /= self.prior.sum()
        return P

    def _two(self, v, w, off, end):
        """The two characters of a piece, or None. `end`: the block is known by how it ends, not how it starts."""
        if not w[0]: return None
        C = _codes(off)[_PAIRS]; q = (C * C[:, -1:] if end else C) @ v; a, b = np.argpartition(q, -2)[-2:]
        if q[a] < q[b]: a, b = b, a
        # 6.2 standard deviations; 400 times as likely as the next; and most of what repeats say, not one text of several
        if q[a] < 6.2 * np.sqrt(27 * w[0]) or q[a] - q[b] < 6 or q[a] < 0.6 * 27 * self.noise * self.k * w[1]: return None
        return chr(_PAIRS[a] >> 8) + chr(_PAIRS[a] & 255)

    @property
    def names(self):
        """Every name seen for long enough, the most frequent first. (One look alone may hold the end of one and the start of the next.)"""
        out = []
        for e in self.shown:
            p = [self._two(e["v"][i], e["w"][i], "D", True) for i in range(4)] if e["n"] >= 3 else [None]
            if None not in p and (t := "".join(p).replace("\r", " ").strip()) and t not in out: out.append(t)
        return out

    @property
    def name(self): return next(iter(self.names), None)

    @property
    def share(self):
        """How much of the time the most frequent name is there, 0 to 1."""
        return self.shown[0]["n"] / sum(e["n"] for e in self.shown) if self.shown else 0.0

    @property
    def text(self):
        """(text, whole?) with an ellipsis for what's missing, or None while less than half of it is known: the last one, or if that
        isn't readable yet, one that was on the air shortly before, in the same recording."""
        return next((t for e in reversed(self.texts if self.now else []) if e["fed"] == self.fed and (t := self._read(e))), None)

    def _read(self, e):
        p = [self._two(e["v"][j], e["w"][j], *self.TEXT[j % 2]) for j in range(32)]
        end = next((i for i, x in enumerate(p) if x and "\r" in x), 31); p = p[:end + 1]; n = sum(x is not None for x in p)
        if n < max(2, 0.5 * len(p)): return None
        t = "".join(x if x is not None else "\0" for x in p).split("\r")[0].rstrip(); out = "".join("\0" if x == "\0" else x for x in t)
        while "\0\0" in out: out = out.replace("\0\0", "\0")
        out = " ".join(out.replace("\0", "…").split()); return (out, None not in p) if out.strip("… ") else None


# ---- groups -> what the station says ----
PTY_US = ("", "News", "Information", "Sports", "Talk", "Rock", "Classic rock", "Adult hits", "Soft rock", "Top 40", "Country", "Oldies", "Soft",
          "Nostalgia", "Jazz", "Classical", "Rhythm and blues", "Soft R&B", "Foreign language", "Religious music", "Religious talk", "Personality",
          "Public", "College", "Spanish talk", "Spanish music", "Hip hop", "", "", "Weather", "Emergency test", "Emergency")
PTY_EU = ("", "News", "Current affairs", "Information", "Sport", "Education", "Drama", "Culture", "Science", "Varied", "Pop music", "Rock music",
          "Easy listening", "Light classical", "Serious classical", "Other music", "Weather", "Finance", "Children's", "Social affairs", "Religion",
          "Phone-in", "Travel", "Leisure", "Jazz", "Country", "National music", "Oldies", "Folk", "Documentary", "Alarm test", "Alarm")
RTP_AID = 0x4BD7
RTP = {1: "title", 2: "album", 4: "artist", 31: "station_long", 32: "programme", 33: "programme_next", 36: "host", 39: "homepage"}
_THREE = {0x99A5: "KBW", 0x99A6: "KCY", 0x9990: "KDB", 0x99A7: "KDF", 0x9950: "KEX", 0x9951: "KFH", 0x9952: "KFI", 0x9953: "KGA", 0x9991: "KGB",
          0x9954: "KGO", 0x9955: "KGU", 0x9956: "KGW", 0x9957: "KGY", 0x99AA: "KHQ", 0x9958: "KID", 0x9959: "KIT", 0x995A: "KJR", 0x995B: "KLO",
          0x995C: "KLZ", 0x995D: "KMA", 0x995E: "KMJ", 0x995F: "KNX", 0x9960: "KOA", 0x99AB: "KOB", 0x9992: "KOY", 0x9993: "KPQ", 0x9964: "KQV",
          0x9994: "KSD", 0x9965: "KSL", 0x9966: "KUJ", 0x9995: "KUT", 0x9967: "KVI", 0x9968: "KWG", 0x9996: "KXL", 0x9997: "KXO", 0x996B: "KYW",
          0x9999: "WBT", 0x996D: "WBZ", 0x996E: "WDZ", 0x996F: "WEW", 0x999A: "WGH", 0x9971: "WGL", 0x9972: "WGN", 0x9973: "WGR", 0x999B: "WGY",
          0x9975: "WHA", 0x9976: "WHB", 0x9977: "WHK", 0x9978: "WHO", 0x999C: "WHP", 0x999D: "WIL", 0x997A: "WIP", 0x99B3: "WIS", 0x997B: "WJR",
          0x99B4: "WJW", 0x99B5: "WJZ", 0x997C: "WKY", 0x997D: "WLS", 0x997E: "WLW", 0x999E: "WMC", 0x999F: "WMT", 0x9981: "WOC", 0x99A0: "WOI",
          0x9983: "WOL", 0x9984: "WOR", 0x99A1: "WOW", 0x99B9: "WRC", 0x99A2: "WRR", 0x99A3: "WSB", 0x99A4: "WSM", 0x9988: "WWJ", 0x9989: "WWL"}


def callsign(pi):
    """US call sign of a PI code (NRSC-4-B annex D), or None: network and other codes carry none.
    Codes from 0x1000 to 0x1FFF are doubtful: some US stations change the first digit to 1 for their traffic service, which
    turns a W call sign into a wrong K one, so those give None."""
    if pi is None: return None
    if pi in _THREE: return _THREE[pi]
    if pi & 0xFF00 == 0xAF00: pi = (pi & 0xFF) << 8                 # xx00 is sent as AFxx
    elif pi & 0xF000 == 0xA000: pi = (pi & 0xF00) << 4 | pi & 0xFF  # x0xx is sent as Axxx
    if 0x2000 <= pi < 0x54A8: n, c = pi - 0x1000, "K"
    elif 0x54A8 <= pi < 0x9950: n, c = pi - 0x54A8, "W"
    else: return None
    return c + "".join(chr(65 + x) for x in (n // 676, n // 26 % 26, n % 26))


def pi_codes(call):
    """The PI codes a US station with this call sign may send: its own, and the one with the first digit changed to 1."""
    if call in _THREE.values(): pi = next(k for k, v in _THREE.items() if v == call)
    else:
        a, b, c = (ord(x) - 65 for x in call[1:]); pi = (0x1000 if call[0] == "K" else 0x54A8) + a * 676 + b * 26 + c
        if not pi & 0xFF: pi = 0xAF00 | pi >> 8
        elif not pi & 0xF00: pi = 0xA000 | pi >> 4 & 0xF00 | pi & 0xFF
    return pi, 0x1000 | pi & 0xFFF


def _char(b): return chr(b) if 32 <= b < 127 else {0x82: "é", 0x91: "ä", 0x97: "ö", 0x99: "ü", 0x8A: "ê", 0x8D: "ß"}.get(b, " ")


class Station:
    """Everything one station has sent. feed(groups) updates it, fields() gives what's certain."""
    def __init__(self, us=True):
        self.us = us; self.pi = None; self._pi = {}; self.pty = None; self._pty = {}; self.tp = None; self.groups = 0
        self.ps = [None] * 4; self.names = {}                      # names: every complete 8-character name -> times seen
        self.rt = {}; self.rt_ab = None; self.text = None; self.text_ts = None
        self.rtp_group = None; self.tags = {}; self._tag = {}; self.ptyn = [None, None]; self.raw = ""

    def feed(self, groups, now=None):
        now = now or time.time()
        for a, b, c, d in groups:
            self.groups += 1
            if a is not None: self._pi[a] = self._pi.get(a, 0) + 1
            if self._pi:
                p, n = max(self._pi.items(), key=lambda kv: kv[1])
                if n >= 2: self.pi = p
            if b is None: continue
            gt, ver = b >> 12, b >> 11 & 1; pty = b >> 5 & 31; self._pty[pty] = self._pty.get(pty, 0) + 1
            p, n = max(self._pty.items(), key=lambda kv: kv[1])
            if n >= 3: self.pty = p
            if gt == 0 and d is not None: self._name(b & 3, d)
            elif gt == 2: self._text(b, ver, c, d, now)
            elif gt == 3 and ver == 0 and d == RTP_AID: self.rtp_group = b & 31
            elif gt == 10 and ver == 0 and c is not None and d is not None:
                self.ptyn[b & 1] = "".join(_char(x) for x in (c >> 8, c & 255, d >> 8, d & 255))
            if self.rtp_group is not None and b & 0x1F and None not in (c, d) and (gt << 1 | ver) == self.rtp_group: self._plus(b, c, d)
        return self

    def _name(self, i, d):
        """The name comes in 4 pairs of characters, in order. Many US stations change it all the time (a song, scrolled)."""
        if i == 0: self.ps = [None] * 4
        self.ps[i] = _char(d >> 8) + _char(d & 255)
        if i == 3 and None not in self.ps:
            s = "".join(self.ps).strip()
            if s: self.names[s] = self.names.get(s, 0) + 1
            self.ps = [None] * 4

    def _text(self, b, ver, c, d, now):
        ab = b >> 4 & 1
        if ab != self.rt_ab: self.rt_ab = ab; self.rt = {}
        i = b & 15; w = 2 if ver else 4
        by = (d >> 8, d & 255) if ver and d is not None else (c >> 8, c & 255, d >> 8, d & 255) if not ver and None not in (c, d) else None
        if by is None: return
        old = self.rt.get(i)
        if old and old[0] != by:                                   # some stations change the text without the flag
            self.rt = {}; old = None
        self.rt[i] = (by, (old[1] if old else 0) + 1)
        end = None; n = 0
        while n in self.rt:
            if 13 in self.rt[n][0]: end = n; break
            n += 1
        if end is None and n * w >= 64: end = n - 1
        if end is None and n and not any(k >= n for k in self.rt) and sum(v[1] for v in self.rt.values()) >= 3 * n: end = n - 1    # no end mark
        if end is None or min(self.rt[k][1] for k in range(end + 1)) < 2: return
        by = [x for k in range(end + 1) for x in self.rt[k][0]]
        if 13 in by: by = by[:by.index(13)]
        s = "".join(_char(x) for x in by); self.raw = s; t = " ".join(s.split())
        if t != self.text: self.text = t or None; self.text_ts = now; self.tags = {}

    def _plus(self, b, c, d):
        """RadioText+: which characters of the text are the title, the artist..."""
        v = (b & 0x1F) << 32 | c << 16 | d; run = v >> 35 & 1
        for ct, st, ln in ((v >> 29 & 63, v >> 23 & 63, v >> 17 & 63), (v >> 11 & 63, v >> 5 & 63, v & 31)):
            if not ct or ct not in RTP: continue
            k = (ct, st, ln, self.text); self._tag[k] = self._tag.get(k, 0) + 1
            if self._tag[k] >= 2 and self.text and st + ln < len(self.raw) and run:
                s = " ".join(self.raw[st:st + ln + 1].split())
                if s: self.tags[RTP[ct]] = s

    def fields(self):
        """Certain values only: {pi, call, name, names, pty, text, title, artist, ...}."""
        names = sorted((s for s, n in self.names.items() if n >= 2), key=lambda s: -self.names[s])
        o = dict(pi=f"{self.pi:04X}" if self.pi is not None else None, call=callsign(self.pi) if self.us else None,
                 name=names[0] if names else None, names=names, pty=((PTY_US if self.us else PTY_EU)[self.pty] or None) if self.pty is not None else None,
                 text=self.text, **self.tags)
        if None not in self.ptyn and "".join(self.ptyn).strip(): o["pty_name"] = "".join(self.ptyn).strip()
        return {k: v for k, v in o.items() if v}


class Receiver:
    """One station, from channel I/Q (about 200-250 kS/s, centred) to fields: the whole chain, for continuous use."""
    def __init__(self, fs, us=True):
        self.fs = fs; self.disc = Discriminator(fs); self.bits = Bits(fs); self.groups = Groups(); self.station = Station(us)

    def feed(self, z, now=None):
        b, _ = self.bits.feed(self.disc(z)); self.station.feed(self.groups.feed(b), now); return self

    @property
    def ok(self): return self.groups.ok / self.groups.blocks if self.groups.blocks else 0.0
