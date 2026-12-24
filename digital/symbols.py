"""From FM discriminator output to 4-level symbols at 4800 a second, for P25 and DMR.

There's no clock to recover: each frame sync pattern gives the symbol timing, the tuning error (an offset) and the deviation,
and holds for the frame after it. That locks on the first sync heard, and a lost one costs that frame only."""
import numpy as np
from audio import FIR, FS_AUDIO

FS, BAUD = FS_AUDIO, 4800.0
SPS = FS / BAUD                                  # 6.51 samples per symbol
LEVEL = np.array([1.0, 3.0, -1.0, -3.0])         # by dibit 00 01 10 11


def dibits(levels):
    v = np.asarray(levels); return np.where(v >= 0, np.where(v >= 2, 1, 0), np.where(v <= -2, 3, 2))


def bits_of(d):
    d = np.asarray(d); return np.stack([d >> 1, d & 1], 1).ravel()


def sync_levels(word, n=48):
    """A sync word in hex -> its 24 symbol levels."""
    return LEVEL[[int(word, 16) >> i & 3 for i in range(n - 2, -1, -2)]]


def taps(resp, n=61):
    """A linear-phase filter with the frequency response resp(f Hz), unity gain at DC."""
    N = 2048; h = np.roll(np.fft.irfft(resp(np.fft.rfftfreq(N, 1 / FS)), N), n // 2)[:n] * np.hanning(n + 2)[1:-1]
    return (h / h.sum()).astype(np.float32)


def raised_cosine(f, a=0.2):
    lo, hi = BAUD / 2 * (1 - a), BAUD / 2 * (1 + a)
    return np.where(f <= lo, 1.0, np.where(f >= hi, 0.0, 0.5 * (1 + np.cos(np.pi * (np.clip(f, lo, hi) - lo) / (hi - lo)))))


P25_RX = lambda f: np.sinc(f / BAUD) * (f < 3000)              # C4FM: one symbol's average, which undoes the transmitter's boost
DMR_RX = lambda f: np.sqrt(raised_cosine(f))


def _pulse(t, a=0.2):
    d = 1 - (2 * a * t) ** 2; d = np.where(np.abs(d) < 1e-6, 1e-6, d)
    return np.sinc(t) * np.cos(np.pi * a * t) / d


class Symbols:
    """A filtered stretch of discriminator output, addressed by sample number since the start, that finds syncs and reads symbols."""
    def __init__(self, resp, words, keep=2.5):
        self.f = FIR(taps(resp)); self.y = np.zeros(0); self.base = 0; self.keep = int(keep * FS)
        self.names = list(words); T = []; self.n = int(np.ceil(23 * SPS)) + 1; self.lv = {}
        for k, w in words.items():
            s = self.lv[k] = sync_levels(w); t = np.arange(self.n)[:, None] / SPS - np.arange(24)
            x = (_pulse(t) * s).sum(1); x -= x.mean(); T.append(x / np.linalg.norm(x))
        self.T = T

    @property
    def end(self): return self.base + len(self.y)

    def feed(self, d):
        self.y = np.concatenate([self.y, self.f(np.asarray(d, np.float32))])
        if len(self.y) > 2 * self.keep: k = len(self.y) - self.keep; self.y = self.y[k:]; self.base += k

    def find(self, a, b, least):
        """The best sync starting between samples a and b: (its first symbol's place, which, correlation) or None."""
        i, j = max(int(np.floor(a)) - self.base, 0), min(int(np.ceil(b)) + 1 - self.base, len(self.y) - self.n + 1)
        if j <= i: return None
        x = self.y[i:j + self.n - 1]; c1 = np.cumsum(np.r_[0, x]); c2 = np.cumsum(np.r_[0, x * x]); n = self.n
        nrm = np.sqrt(np.maximum(c2[n:] - c2[:-n] - (c1[n:] - c1[:-n]) ** 2 / n, 1e-9)); best = None
        for name, t in zip(self.names, self.T):
            r = np.correlate(x, t, "valid") / nrm; hit = np.flatnonzero(r >= least)
            if not len(hit): continue
            k = hit[0] + int(np.argmax(r[hit[0]:hit[0] + 7]))                    # the first one, at its top
            if best and k >= best[3] + 7 or best and abs(k - best[3]) < 7 and r[k] <= best[2]: continue
            d = 0.0
            if 0 < k < len(r) - 1:
                q = r[k - 1] - 2 * r[k] + r[k + 1]; d = 0.5 * (r[k - 1] - r[k + 1]) / q if q < 0 else 0.0
            best = (self.base + i + k + d, name, float(r[k]), k)
        return best and best[:3]

    def ready(self, t0, n): return self.end > t0 + (n - 1) * SPS + 3

    def _at(self, t):
        p = np.asarray(t) - self.base; k = np.clip(np.floor(p).astype(int), 1, len(self.y) - 3); u = p - k; y = self.y
        a, b, c, d = y[k - 1], y[k], y[k + 1], y[k + 2]                         # cubic between samples
        return b + 0.5 * u * (c - a + u * (2 * a - 5 * b + 4 * c - d + u * (3 * (b - c) + d - a)))

    def scale(self, t0, name):
        """(offset, deviation of one level) from the sync at t0."""
        v = self._at(t0 + np.arange(24) * SPS); s = self.lv[name]; k = np.polyfit(s, v, 1); return k[1], k[0]

    def read(self, t0, n, off, dev):
        """n symbols from t0 as levels near -3, -1, 1, 3; the scale is refined on the symbols themselves."""
        v = self._at(t0 + np.arange(n) * SPS)
        for _ in range(2):
            s = LEVEL[dibits((v - off) / dev)]
            if s.std() < 0.5: break
            g, o = np.polyfit(s, v, 1)
            if not 0.7 < g / dev < 1.4: break
            off, dev = o, g
        return (v - off) / dev


class Upsample:
    """8 kHz speech -> the scanner's 31.25 kHz, 160 samples in and 625 out; levelled like the analog side."""
    HALF = 12

    def __init__(self):
        H = self.HALF; d = np.arange(625)[:, None] * 160 / 625 - np.arange(-H, 160 + H)          # runs H samples late
        self.M = np.where(np.abs(d) < H, 0.94 * np.sinc(0.94 * d) * np.cos(np.pi * np.clip(d / H, -1, 1) / 2) ** 2, 0)
        self.h = np.zeros(2 * H); self.gain = None

    def __call__(self, x):
        y = np.concatenate([self.h, x]); self.h = y[-2 * self.HALF:]; a = self.M @ y
        pk = float(np.percentile(np.abs(a), 99.5))
        if pk > 300:
            want = min(16000 / pk, 12.0); g = self.gain
            self.gain = want if g is None or want < g else 0.97 * g + 0.03 * want
        return np.clip(a * (self.gain or 1.0), -32767, 32767).astype(np.int16)
