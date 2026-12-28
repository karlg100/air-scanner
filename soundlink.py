"""The wireless speaker link of a soundbar at 5.8 GHz -> the sound of each speaker channel. How the format was worked out:
docs/soundbar-link.md.

Packets are pi/4-DQPSK at 1.5 Mbaud on two or more channels in turn. They aren't encrypted: every bit is XORed with the output of
one 64-bit shift register. Nothing here belongs to one particular soundbar. The channels, the register's start, the place of the
sound in a packet, the part all packets share and the time between packets are worked out from the first few packets (Learner);
after that Reader finds packets faster and through more noise. Live turns a recording without gaps (receivers with the feature
"gapfree4") into sound as it arrives, and Remote does that in a process of its own. Any sample rate from 4 MS/s works: a carrier near the band edge may wrap round, since two
channels are never on together."""
import json, os, queue, struct, subprocess, sys, threading, time
import numpy as np

MHZ, LO, HI = 5731, 5729.5, 5733.5                     # the channel pair heard so far: where to tune, and where Listen means this link
SEEK_US = 1400                                         # as much of a burst as a whole packet can take
BAND = (5725, 5875)                                    # other pairs can be here; Listen then tunes to the detection's own centre


def place(mhz):
    """Where to tune for a link seen at mhz, or None if it can't be one."""
    return MHZ if LO <= mhz <= HI else round(mhz, 3) if BAND[0] <= mhz <= BAND[1] else None


RATE = 1.5e6; BLOCKS = 3; SYMS = 228 * BLOCKS; MOST = 8          # the first three blocks hold the sound, one of up to five more the last packet's bass
FRAMES = 48; BASS = 16; SUB = 0x100; COPY = 0x120                                 # samples in a packet: speakers, subwoofer
GRAY = np.array([[0, 0], [0, 1], [1, 1], [1, 0]], np.uint8)       # steps of 45, 135, 225 and 315 degrees


def _taps(fs):
    t = np.arange(-int(4 * fs / RATE), int(4 * fs / RATE) + 1) / fs * RATE; f = np.linspace(-.7, .7, 281)
    H = np.cos(np.pi / 2 * np.clip((np.abs(f) - .3) / .4, 0, 1)); h = (H[:, None] * np.cos(2 * np.pi * f[:, None] * t)).sum(0); return h / np.sqrt((h ** 2).sum())


# Every 456-bit block is a shortened BCH code (511, 475) that mends up to 4 wrong bits: x^9 + x^4 + 1, roots a, a^3, a^5, a^7.
EXP = [1]
for _ in range(510): EXP.append((EXP[-1] << 1) ^ (0x211 if EXP[-1] & 256 else 0))
LOG = {v: i for i, v in enumerate(EXP)}; EXP = np.array(EXP * 2)
_p = 455 - np.arange(456); _S = [EXP[_p * m % 511] for m in (1, 3, 5, 7)]
PARITY = np.concatenate([s[:, None] >> np.arange(9) & 1 for s in _S], 1).astype(np.float32)          # 456 x 36: which checks each bit is in


def _mul(a, b): return int(EXP[LOG[a] + LOG[b]]) if a and b else 0


def syndromes(b): on = np.flatnonzero(b); return [int(np.bitwise_xor.reduce(t[on])) if len(on) else 0 for t in _S]


def mend(s):
    """Positions of the wrong bits for these four syndromes (Berlekamp-Massey, then try every place), or None if beyond repair."""
    S = [0] * 9; S[1], S[3], S[5], S[7] = s
    for i in (2, 4, 6, 8): S[i] = _mul(S[i // 2], S[i // 2])
    C, B, n, m, b = [1], [1], 0, 1, 1
    for r in range(8):
        d = S[r + 1]
        for i in range(1, n + 1):
            if i < len(C): d ^= _mul(C[i], S[r + 1 - i])
        if not d: m += 1; continue
        q = _mul(d, int(EXP[(511 - LOG[b]) % 511])); T = C[:]; C = C + [0] * (len(B) + m - len(C))
        for i, v in enumerate(B): C[i + m] ^= _mul(q, v)
        if 2 * n <= r: n, B, b, m = r + 1 - n, T, d, 1
        else: m += 1
    if n > 4: return None
    v = np.ones(456, int)
    for i in range(1, len(C)):
        if C[i]: v ^= EXP[(LOG[C[i]] - _p * i) % 511]
    w = np.flatnonzero(v == 0); return w if len(w) == n else None


def repair(bits, doubt):
    """Mend the blocks; -> (bits, [ok, ...], bits mended). If a plain repair fails, the most doubtful symbols are flipped first."""
    ok = []; fixed = 0
    for k in range(BLOCKS):
        b = bits[456 * k:456 * k + 456]; s = syndromes(b)
        if not any(s): ok.append(True); continue
        w = mend(s); u = doubt[228 * k:228 * k + 228]
        if w is None:
            for i in np.argsort(u)[:10]:
                for g in (1, 2, 3):                                        # a doubtful step can be wrong in either bit or both
                    f = [2 * i + q for q in (0, 1) if g >> q & 1]; t = [x ^ int(np.bitwise_xor.reduce(T[f])) for x, T in zip(s, _S)]; w = mend(t)
                    if w is not None and len(w) <= 3: b[f] ^= 1; break
                    w = None
                if w is not None: break
        ok.append(w is not None)
        if w is not None: b[w] ^= 1; fixed += len(w)
    return bits, ok, fixed


# The scrambler: each bit is the XOR of those 4, 22, 24, 30, 36 and 64 places before it, straight on through all blocks. Its first
# 64 bits (the start) are all that can differ. The check bits of an error-free packet are linear in them: 108 equations for 64
# unknowns, so one packet gives the start, and the 44 equations left over prove that it is such a packet and where its sound begins.
def _register():
    r = np.zeros((456 * MOST, 64), np.uint8); r[:64] = np.eye(64, dtype=np.uint8)
    for i in range(64, len(r)): r[i] = r[i - 4] ^ r[i - 22] ^ r[i - 24] ^ r[i - 30] ^ r[i - 36] ^ r[i - 64]
    return r


def _checks(b): return np.concatenate([(b[..., 456 * k:456 * k + 456].astype(np.float32) @ PARITY) % 2 for k in range(BLOCKS)], -1).astype(np.uint8)


def _solver(A):
    """For A x = s over bits: (P, Z) with x = P s, and Z s = 0 exactly when there is a solution."""
    n, m = A.shape; W = np.c_[A, np.eye(n, dtype=np.uint8)]
    for c in range(m):
        p = c + int(np.flatnonzero(W[c:, c])[0]); W[[c, p]] = W[[p, c]]; on = np.flatnonzero(W[:, c]); W[on[on != c]] ^= W[c]
    return W[:m, m:], W[m:, m:]


REGISTER = _register(); START, PROOF = (x.T.astype(np.float32) for x in _solver(_checks(REGISTER[:456 * BLOCKS].T).T))


def scramble(start): return (REGISTER @ np.asarray(start, np.uint8) & 1).astype(np.uint8)


def locate(bits):
    """All bits of a burst (from an even place on) -> (where block 0 begins, the scrambler's start), or None."""
    n = (len(bits) - 456 * BLOCKS) // 2 + 1
    if n < 1: return None
    s = _checks(np.lib.stride_tricks.sliding_window_view(bits, 456 * BLOCKS)[::2]).astype(np.float32); hit = np.flatnonzero(~((s @ PROOF) % 2).any(1))
    for i in hit:
        x = ((s[i] @ START) % 2).astype(np.uint8)
        if x.any(): return 2 * int(i), x
    return None


def _symbols(y, t):
    t = np.minimum(t, len(y) - 1.001); i = t.astype(int); q = t - i; return y[i] * (1 - q) + y[i + 1] * q


def _slice(s, turn):
    """Symbols and the turn per symbol beyond the steps -> (steps 0..3, how far from doubt each is in degrees). Coherent: take the
    carrier and 45 degrees per symbol away, follow the phase, slice the four corners, then take the steps."""
    s = s * np.exp(-1j * (turn + np.pi / 4) * np.arange(len(s))); s /= np.maximum(np.abs(s), 1e-9)
    ph = np.unwrap(np.angle(np.convolve(-s ** 4, np.ones(61), "same"))) / 4; g = np.degrees(np.angle(s * np.exp(-1j * ph))) % 360
    c = (g // 90).astype(int) % 4; far = 45 - np.abs(g % 90 - 45); return (c[1:] - c[:-1]) % 4, np.minimum(far[1:], far[:-1])


EDGE = .39                                             # beyond this part of the sample rate a carrier may be wrapped round, and it's not known where it really is


class Learner:
    """Bursts of any such link -> what Reader needs to know about it, once a few of them agree."""
    PH = 8; AGREE = 4

    def __init__(self, fs, tuned):
        self.fs, self.tuned, self.h = fs, tuned, _taps(fs); self.seen = []; n = 1024; self.f = np.fft.fftfreq(n, 1 / fs)
        d = (self.f[None, :] - self.f[:, None] + fs / 2) % fs - fs / 2; self.shape = np.clip((.7 - np.abs(d) / RATE) / .4, 0, 1)      # a packet's spectrum at each possible carrier

    def _burst(self, z):
        k = len(z) // 1024
        if not k: return None
        P = (np.abs(np.fft.fft(z[:1024 * k].reshape(k, 1024) * np.hanning(1024))) ** 2).mean(0); f0 = self.f[int((self.shape @ np.sqrt(P)).argmax())]
        y = np.convolve(z * np.exp(-2j * np.pi * f0 / self.fs * np.arange(len(z))), self.h, "same"); n = int((len(z) - 2) * RATE / self.fs) - 1; best = (0,)
        for ph in range(self.PH):
            s = _symbols(y, (np.arange(n) + ph / self.PH) * self.fs / RATE); d = s[1:] * np.conj(s[:-1]); d /= np.maximum(np.abs(d), 1e-9); m = -(d ** 4).mean()
            if abs(m) > best[0]: best = (abs(m), m, s)
        if best[0] < .3: return None                                     # some other signal
        turn = np.angle(best[1]) / 4; st, _ = _slice(best[2], turn)
        for q in (0, 1, -1):                                             # the carrier is only known to a quarter turn per symbol
            v = (st - q) % 4; got = locate(GRAY[v].ravel())
            if got: return v[:got[0] // 2], got[1], f0 + (turn + q * np.pi / 2) / 2 / np.pi * RATE
        return None

    def add(self, t, z, tuned=None):
        """A burst that began at t seconds (heard at `tuned` MHz) -> dict(start, carriers in MHz, cycle, steps, off) or None as long as it isn't sure."""
        got = self._burst(z)
        if got is None or tuned and abs(got[2]) > EDGE * self.fs: return None
        self.seen = [s for s in self.seen if 0 < t - s[0] < 2][-23:] + [(t, *got[:2], (tuned or self.tuned) + got[2] / 1e6)]; same = [s for s in self.seen if (s[2] == got[1]).all()]
        if len(same) < self.AGREE: return None
        n = min(len(s[1]) for s in same); H = np.array([s[1][-n:] for s in same]); same_step = (H == H[0]).all(0)      # what all packets have before their sound
        if n < 64: return None
        i = int(np.convolve(same_step, np.ones(64), "valid").argmax()); on = same_step[i:i + 64]
        if on.sum() < 40: return None
        carriers = []
        for f in sorted(s[3] for s in same):
            if carriers and f - carriers[-1][-1] < .2: carriers[-1].append(f)
            else: carriers.append([f])
        gaps = np.diff([s[0] for s in same]); g = float(gaps.min()); cycle = float(np.median(gaps[gaps < 1.5 * g]))
        return dict(start=got[1], carriers=[float(np.median(c)) for c in carriers], cycle=cycle, steps=H[-1][i:i + 64], on=on, off=n - i)


def same_link(fs, tuned, frames, start):
    """Is a link with this scrambler start in a recording's frames? -> the carrier in MHz or None. One error-free packet is proof."""
    l = Learner(fs, tuned); bursts = []
    for idx, iq, *_ in frames:
        if bursts and bursts[-1][0] + bursts[-1][1] == idx: bursts[-1][1] += len(iq); bursts[-1][2].append(iq)
        else: bursts.append([idx, len(iq), [iq]])
    for _, n, parts in bursts:
        if n < SYMS / RATE * fs: continue
        z = np.concatenate(parts).astype(np.float32); z -= z.mean(0); got = l._burst(z[:, 0] + 1j * z[:, 1])
        if got and (got[1] == start).all() and abs(got[2]) < EDGE * fs: return round(tuned + got[2] / 1e6, 3)
    return None


def find_other(rx, code, mhz, start, keep_going=lambda: True, first=None):
    """Look for the link's other channel with short recordings all over the band. -> (whole MHz to tune to, the carrier) or None.
    `first`: where it was last time. Leaves the receiver tuned elsewhere."""
    fs = rx.caps.rates[code]; step = int(fs * .75e-6); places = [f for f in range(BAND[0] + step // 2, BAND[1] + 1, step) if abs(f - mhz) > step / 4]
    for f in ([first] if first else []) + places:
        if not keep_going(): return None
        rx.tune(f); frames, _ = rx.record(code, .06, 6, keep_going, bits=4, burst_us=SEEK_US)
        at = same_link(fs, f, frames, start)
        if at and abs(at - mhz) > 3: return round(at), at
    return None


class Reader:
    """One burst's samples -> the bits of its first blocks, for a link that Learner has worked out."""
    PH = 8                                                # sampling moments tried per symbol

    def __init__(self, fs, tuned, link):
        self.fs, self.h, self.link = fs, _taps(fs), link; self.ref = np.exp(-1j * np.radians(45 + 90 * link["steps"])) * link["on"]; self.weight = link["on"].sum()
        n = np.arange(int(3e-3 * fs)); tuned = tuned if isinstance(tuned, (list, tuple)) else [tuned]                      # the frequencies a recording hops between
        near = [int(np.argmin([abs(c - f) for f in tuned])) for c in link["carriers"]]; self.at = [[i for i, k in enumerate(near) if k == s] for s in range(len(tuned))]
        self.mix = [np.exp(-2j * np.pi * (c - tuned[k]) * 1e6 / fs * n) for c, k in zip(link["carriers"], near)]
        self.mask = scramble(link["start"]); self.more = []; self.last = 0                                                                # the channel of the last packet

    def _find(self, z, ch):
        y = np.convolve(z * self.mix[ch][:len(z)], self.h, "same"); n = int((len(z) - 2) * RATE / self.fs) - 1; best = (0,)
        m = min(n - SYMS - self.link["off"], 160)                         # where the packet can begin
        if m < 1: return best
        for ph in range(self.PH):
            d = _symbols(y, (np.arange(m + 64) + ph / self.PH) * self.fs / RATE); d = d[1:] * np.conj(d[:-1]); d /= np.maximum(np.abs(d), 1e-9)
            g = np.correlate(d, np.conj(self.ref), "valid"); j = int(np.abs(g).argmax()); v = abs(g[j]) / self.weight
            if v > best[0]: best = (v, j, np.angle(g[j]), y, ph, n)
        return best

    def bits(self, z, more=True, side=0):
        """-> (the bits (1368), which blocks are right, how many bits were mended), or None if it isn't a packet with sound.
        `more` then has the error-free ones of the blocks after them, as far as the burst was kept
        (more=False leaves them alone, in half the time)."""
        z = z[:len(self.mix[0]) if more else int((self.link["off"] + 160 + SYMS + 8) * self.fs / RATE)]; best = (0,); n = len(self.mix)
        for i in range(1, n + 1):                                        # normally the next channel's turn
            ch = (self.last + i) % n
            if ch not in self.at[side]: continue
            b = self._find(z, ch)
            if b[0] > best[0]: best, at = b, ch
            if best[0] >= .8: break
        if best[0] < .5: return None
        self.last = at; _, j, turn, y, ph, n = best; a = j + self.link["off"]; k = min((n - 1 - a) // 228, MOST if more else BLOCKS)
        s = _symbols(y, (np.arange(n) + ph / self.PH) * self.fs / RATE); d = s[1:] * np.conj(s[:-1]); d /= np.maximum(np.abs(d), 1e-9)
        e = d[j:a + SYMS] * np.exp(-1j * turn); turn += np.angle(-(e ** 4).sum()) / 4                                      # the exact carrier, from all symbols
        st, doubt = _slice(s[j:a + 228 * k + 1], turn); st, doubt = st[a - j:], doubt[a - j:]; b = GRAY[st].ravel() ^ self.mask[:456 * k]
        self.more = [q for q in b[456 * BLOCKS:].reshape(-1, 456) if not any(syndromes(q))]; return repair(b[:456 * BLOCKS], doubt[:SYMS])


def header(b): return int(b[384:396] @ (1 << np.arange(11, -1, -1)))


def samples(b):
    """A block's 456 bits -> (its kind, its samples as signed numbers on a 16-bit scale). The 12 bits after the data say what is in
    it: the lowest four how many of 16 bits are left out at the top because the sound is quiet, 0x30 which part of a channel's data it
    is (0: the sound), 0x080 the second speaker, 0x100 the subwoofer, 0x800 (heard for the subwoofer only) that the numbers sit at the
    top of their words. The kind is all but the size and the last. A speaker's numbers get at most 8 bits here, and the lowest bits
    are dropped if that isn't enough."""
    h = header(b); n = h & 15; w = 16 - n; sub = h & SUB; bits = b[:384].astype(int)
    if sub: v = bits.reshape(-1, 24) @ (1 << np.arange(23, -1, -1)); drop = 0; v = v >> 8 + n if h & 0x800 else v
    else: v = bits.reshape(-1, 8) @ (1 << np.arange(7, -1, -1)); drop = max(0, w - 8); w -= drop
    v = v & (1 << w) - 1; return h & 0x7f0, (v - (v >> w - 1 << w)) << drop


def bass_before(blocks):
    """The bass of the packet before, which a packet repeats in one of its later blocks (after two numbers of 16 - n bits), or None. All
    zeros mean that the soundbar left it out."""
    for b in blocks:
        h = header(b); at = 2 * (16 - (h & 15))
        if h & 0xff0 == COPY and at <= 8:
            v = b[:384].astype(int).reshape(-1, 24)[:, at:at + 16] @ (1 << np.arange(15, -1, -1)); v = v - (v >> 15 << 16); return v if v.any() else None
    return None


class Resampler:
    """Samples at one rate -> another (upwards), without the mirror images that straight lines between samples would add."""
    N = 16; AT = 1 + np.arange(N)
    K = np.arange(N) - (np.arange(4096)[:, None] + .5) / 4096 - N / 2 + 1; K = np.sinc(K * .95) * .95 * np.cos(np.pi * K / (N + 1)) ** 2        # one filter for each place between two samples

    def __init__(self, step): self.step, self.pos, self.old = step, 0., np.zeros(self.N)

    def __call__(self, x):
        y = np.r_[self.old, x]; t = np.arange(self.pos, len(x), self.step); t = t[t < len(x)]; self.pos += len(t) * self.step - len(x); self.old = y[-self.N:]
        i = t.astype(int); return (y[i[:, None] + self.AT] * self.K[((t - i) * len(self.K)).astype(int)]).sum(1)


class HighPass:
    """Butterworth, second order."""
    def __init__(self, f, rate):
        k = np.tan(np.pi * f / rate); q = 1 / (1 + 2 ** .5 * k + k * k); self.c = float(q), float(2 * (k * k - 1) * q), float((1 - 2 ** .5 * k + k * k) * q); self.z = 0., 0.

    def __call__(self, x):
        g, a, b = self.c; u, w = self.z; y = []
        for v in x.tolist(): v *= g; o = v + u; u = w - 2 * v - a * o; w = v - b * o; y.append(o)
        self.z = u, w; return np.array(y)


class Channel:
    """One speaker's blocks -> steady sound: a missing block becomes a smooth bridge, and what is too low to hear goes."""
    def __init__(self, kind, cycle, out):
        self.kind, self.sub = kind, bool(kind & SUB); self.n = BASS if self.sub else FRAMES; rate = self.n / cycle; self.last = self.slope = self.off = 0.; self.lost = True
        self.high = HighPass(25 if self.sub else 90, rate); self.up = Resampler(rate / out)

    def add(self, v, after=None):
        n = self.n
        if v is None and after is not None:                              # a hole with sound on both sides: a curve that meets both
            a, b = self.last, float(after[0]); u = np.arange(1, n + 1) / (n + 1); p, q = self.slope * (n + 1), float(after[1] - after[0]) * (n + 1)
            x = a * (1 + 2 * u) * (1 - u) ** 2 + p * u * (1 - u) ** 2 + b * u * u * (3 - 2 * u) + q * u * u * (u - 1); self.slope = float(x[-1] - x[-2])
        elif v is None: x = self.last + np.cumsum(np.clip(self.slope, -40, 40) * .7 ** np.arange(1, n + 1)); self.lost = True
        else:
            x = v.astype(float); s = float(x[-1] - x[-2])
            if self.lost: x = x + (self.last + np.clip(self.slope, -40, 40) * .7 - x[0]) * np.maximum(0, 1 - np.arange(n) / (n / 2)); self.lost = False       # back from a bridge without a step
            self.slope = s
        self.last = float(x[-1]); return self.up(self.high(x))


class Live:
    """Frames of a recording without gaps, as they arrive -> 16-bit mono sound at `out` samples/s, of all channels together or of the
    one in `channel` (1...; 0 is all). `names` lists the channels once a packet has been read."""
    MIX = (1., .12)                                                      # speakers, subwoofer (it is sent far louder)

    def __init__(self, fs, tuned=MHZ, out=31250):
        self.fs, self.tuned, self.out, self.learner, self.reader = fs, tuned, out, Learner(fs, tuned), None; self.side = 0; self.places = [tuned]; self.idx = self.last = None; self.parts = []; self.n = self.unread = 0
        self.tries = 0; self.hurry = False; self.stat = dict(packets=0, missed=0, bad_blocks=0, mended_bits=0, lost=0); self.channel = 0; self.level_db = None; self.channels = []; self.names = []; self.gain = self.power = self.anchor = None; self.count = self.odd = self.other = 0; self.bass = None; self.half = 0.; self.turns = 0

    def hop(self, second=None):
        """A new recording follows, one that hops between the first frequency and this one (MHz; None: the first one alone)."""
        self.places = [self.tuned] + ([second] if second else []); self.parts = []; self.n = 0; self.last = self.idx = self.anchor = self.bass = None; self.learner.seen = []; self.tries = 0
        if self.reader: self.reader = Reader(self.fs, self.places, self.reader.link)

    def feed(self, idx, iq, lost=0, side=0):
        """One frame (first sample number, int8 pairs, samples lost before it, 1 from the second frequency) -> the sound of the burst that ended before it, or None."""
        out = None; self.stat["lost"] += int(lost)
        if self.parts and (idx != self.idx + self.n or side != self.side): out = self._burst(); self.parts, self.n = [], 0
        if not self.parts: self.idx, self.side = idx, side
        self.parts.append(iq); self.n += len(iq); return out

    def _burst(self):
        if self.n < SYMS / RATE * self.fs: return None                       # too short for sound: the soundbar's own packets
        z = np.concatenate(self.parts).astype(np.float32); z -= z.mean(0); z = z[:, 0] + 1j * z[:, 1]; t = self.idx / self.fs       # the board's DC offset sits beside a carrier
        self.turns += 1; more = not self.hurry and self.turns % 16 < 5 or self.last is None or self.reader is None or t - self.last > 1.2 * self.reader.link["cycle"]        # the repeated bass is of use after a missed packet, and to notice a channel out of reach
        got = self.reader.bits(z, more, self.side) if self.reader else None; running = self.last is not None and t - self.last < 0.1
        if running and self.reader and (got is None or not sum(got[1])):     # another sender just before it, such as a Wi-Fi beacon: look where the packet is due
            cycle = self.reader.link["cycle"]; k = max(1, round((t + len(z) / self.fs / 2 - self.last) / cycle)); at = [int((self.last + q * cycle - t - 4e-5) * self.fs) for q in (k, k + 1)]
            if at := next((q for q in at if 0 < q < len(z) - SYMS / RATE * self.fs), None):
                if (late := self.reader.bits(z[at:], more, self.side)) and sum(late[1]) > 1: got = late; t += at / self.fs
        if got is None or sum(got[1]) < (1 if running else 2):               # not a packet: its check bits don't fit
            self.unread += 1; self.tries += 1
            if (not self.reader or self.tries < 60 or self.tries % 10 == 0) and (link := self.learner.add(t, z, self.places[self.side] if len(self.places) > 1 else None)): self._learned(link)
            return None
        self.unread = 0; bits, ok, mended = got; blocks = [samples(bits[456 * k:456 * k + 456]) if ok[k] else None for k in range(BLOCKS)]; link = self.reader.link; copy = bass_before(self.reader.more); self._hidden(copy, t); cycle = link["cycle"]
        if self.channels and not mended and all(ok) and [b[0] for b in blocks] != [c.kind for c in self.channels]:       # an error-free packet is right about what it holds
            self.odd += 1
            if self.odd > 3: self.channels = []
        else: self.odd = 0
        if not self.channels:
            self.anchor = None
            if not all(ok) or mended: return None                            # the first one has to be beyond doubt
            self.channels = [Channel(b[0], cycle, self.out) for b in blocks]; self.gain = np.full(BLOCKS + 1, 20.); self.held = self.alike = None; self.power = np.zeros(BLOCKS); n = m = 0; self.names = []
            for c in self.channels:
                if c.sub: m += 1
                else: n += 1
                self.names.append(f"Subwoofer{f' {m}' if m > 1 else ''}" if c.sub else f"Speaker {n}")
        gap = 0 if self.last is None else max(0, round((t - self.last) / cycle) - 1); self.last = t
        if gap >= 100: gap = 0; self.anchor = None                       # that is a pause, not missed packets
        self.anchor, self.count = (t, 0) if self.anchor is None else (self.anchor, self.count + gap + 1)
        if self.count and self.count % 200 == 0:                         # the exact time per packet, so that playing never runs dry or falls behind
            self.reader.link["cycle"] = cycle = (t - self.anchor) / self.count
            for c in self.channels: c.up.step = c.n / cycle / self.out
        s = self.stat; s["packets"] += 1; s["missed"] += gap; s["mended_bits"] += mended
        self.half += .02 * (min(gap, 1) - self.half)
        got = [b[1] if b is not None and b[0] == c.kind else None for b, c in zip(blocks, self.channels)]           # about 1 in 30 broken blocks passes for a mended one
        s["bad_blocks"] += sum(v is None for v in got)
        rows = [[(None, None)] * BLOCKS for _ in range(gap)] + [[(v, None) for v in got]]
        if gap:                                                          # what is known about the last packet that was missed
            rows[-2] = [(copy if c.sub else None, v if gap == 1 else None) for c, v in zip(self.channels, got)]
        self.bass = next((v for c, v in zip(self.channels, got) if c.sub), None)
        return np.concatenate([self._pcm([c.add(*q) for c, q in zip(self.channels, row)]) for row in rows])

    def _hidden(self, copy, t):
        """A soundbar can send every second packet on a channel too far away to be heard. What is heard then looks regular, only twice as
        slow. But the bass that a packet repeats isn't that of the last packet heard."""
        if copy is None or self.bass is None or self.last is None or t - self.last > 1.2 * self.reader.link["cycle"]: return
        self.other = 0 if (copy == self.bass).all() else self.other + 1
        if self.other >= 4: self.reader.link["cycle"] /= 2; self.channels = []; self.other = 0; self.half = 1.

    def _learned(self, link):
        """Start reading, or go on with one more channel of the same soundbar, or with another soundbar."""
        old = self.reader and self.reader.link; same = old and (old["start"] == link["start"]).all()
        if same:
            new = [c for c in link["carriers"] if all(abs(c - o) > .2 for o in old["carriers"])]
            if new: link = dict(old, carriers=sorted(old["carriers"] + new)[:4], cycle=min(old["cycle"], link["cycle"]))
            elif self.unread < 50: return
        if not same or link["cycle"] < .9 * old["cycle"]: self.channels = []
        self.reader = Reader(self.fs, self.places, link); self.unread = self.tries = 0

    def _signs(self, x):
        """1 or -1 for each channel in the mix. Surround speakers often get the same sound upside down (left minus right, and right minus
        left); simply added, the music would vanish and only the noise stay. So each speaker is turned to go with the first one."""
        sp = [i for i, c in enumerate(self.channels) if not c.sub]; d = np.diff(x[sp]) if sp else np.zeros((0, 1))          # differences: the bass says little about it
        if self.alike is None: self.alike, self.sign, self.turn = np.zeros((2, len(sp))), np.ones(len(self.channels)), np.ones(len(self.channels))
        if not sp: return self.turn
        self.alike += .02 * (np.array([d @ d[0], (d ** 2).sum(1)]) - self.alike); c = self.alike[0] / np.sqrt(self.alike[1] * self.alike[1][0] + 1e-9)
        for i, v in zip(sp, c):
            if abs(v) > .25: self.sign[i] = np.sign(v)
            if self.half > .4: self.sign[i] = 0                          # sound with holes in half of it would only spoil the bass
            elif not self.sign[i]: self.sign[i] = 1
        self.turn = self.turn + np.clip(self.sign - self.turn, -.05, .05); return self.turn                                   # a change glides over 0.2 s

    def _pcm(self, x):
        """One packet's sound goes out when the next is known, so that the slow automatic level (one for each choice) can glide to what that needs."""
        n = min(map(len, x)); x = np.array([a[:n] for a in x]); self.power += .02 * ((x ** 2).mean(1) - self.power)
        x = np.vstack([(np.array([self.MIX[c.sub] for c in self.channels]) * self._signs(x)) @ x, x]); held, self.held = self.held, x; was = self.gain
        self.gain = np.maximum(np.maximum(np.abs(x).max(1) * 1.1, was * .9995), 40.)
        if held is None: return np.zeros(0, np.int16)
        k = self.channel if 0 <= self.channel <= BLOCKS else 0; p = held[k] / np.linspace(was[k], self.gain[k], held.shape[1])
        self.level_db = round(10 * np.log10(float(np.mean(p ** 2)) + 1e-9), 1); return np.round(np.clip(p, -1, 1) * 28000).astype(np.int16)

    def state(self):
        """For the page: the channels and how loud each is, in dB below the loudest a 16-bit number can be."""
        return dict(self.stat, half=self.half > .4, channels=[dict(id=i + 1, name=n, db=round(10 * float(np.log10(p + 1e-3)) - 90.3, 1)) for i, (n, p) in enumerate(zip(self.names, self.power if self.power is not None else []))],
                    carriers=[round(c, 2) for c in self.reader.link["carriers"]] if self.reader else [])


MESSAGE = struct.Struct("<cqqiI")                      # what: F a frame, H hop, C channel, T nothing new; sample number, samples lost, side or channel, bytes that follow
LATE = .4


def serve(fs, tuned, out, src, dst):
    """The other side of Remote: frames from src, sound (P) and state (S) to dst."""
    live = Live(fs, tuned, out); pcm = []; told = sent = time.monotonic(); ahead = None
    def tell(what, b): dst.write(what + struct.pack("<I", len(b)) + b); dst.flush()
    while True:
        head = src.read(MESSAGE.size); end = len(head) < MESSAGE.size
        if not end:
            what, idx, lost, side, n = MESSAGE.unpack(head); data = src.read(n)
            if what == b"C": live.channel = side
            elif what == b"H": live.hop(side or None); ahead = None
            elif what == b"F":
                now = time.monotonic() - idx / fs; ahead = now if ahead is None else min(ahead, now); live.hurry = now - ahead > LATE     # behind: leave out what only helps now and then
                try: p = live.feed(idx, np.frombuffer(data, np.int8).reshape(-1, 2), lost, side)
                except Exception as e: print("soundbar link:", repr(e), file=sys.stderr, flush=True); p = None
                if p is not None and len(p): pcm.append(p)
        now = time.monotonic()
        if pcm and (len(pcm) >= 10 or end or now - sent > .1): tell(b"P", np.concatenate(pcm).tobytes()); pcm = []; sent = now          # 45 ms at a time
        if end or now - told > .25:
            link = live.reader and live.reader.link; told = now
            tell(b"S", json.dumps(dict(live.state(), channel=live.channel, level_db=live.level_db, behind=round(now - live.idx / fs - ahead, 2) if live.idx is not None and ahead is not None else 0,
                                       cycle=link and link["cycle"], start=link and link["start"].tolist())).encode())
        if end: return


class Remote:
    """Live in a process of its own: next to the thread that empties the receiver, the two would share one processor core. Sound goes to on_pcm(bytes)."""
    def __init__(self, fs, tuned, out, on_pcm):
        self.now = dict(packets=0, half=False); self.cycle = self.start = None; self.dropped = 0; self._channel = 0; self.on_pcm = on_pcm; self.q = queue.Queue(maxsize=8000)
        self.p = subprocess.Popen([sys.executable, os.path.abspath(__file__), str(fs), str(tuned), str(out)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env=dict(os.environ, OPENBLAS_NUM_THREADS="1"))          # more threads take four times the processor time and are no faster
        self.t = [threading.Thread(target=f, daemon=True) for f in (self._write, self._read)]; [t.start() for t in self.t]

    def _write(self):
        try:
            while True:
                try: m = self.q.get(timeout=.2)
                except queue.Empty: m = (b"T", 0, 0, 0, b"")             # so that the last sound and state come out in a pause
                if not m: break
                self.p.stdin.write(MESSAGE.pack(*m[:4], len(m[4])) + m[4]); self.p.stdin.flush()
            self.p.stdin.close()
        except OSError: pass                                             # it has ended: alive() says so

    def _read(self):
        r = self.p.stdout
        while len(h := r.read(5)) == 5:
            b = r.read(struct.unpack_from("<I", h, 1)[0])
            if h[:1] == b"P": self.on_pcm(b)
            else: s = json.loads(b); self.cycle, self.start = s.pop("cycle"), s.pop("start"); self.now = s

    def feed(self, idx, iq, lost=0, side=0):
        try: self.q.put_nowait((b"F", int(idx), int(lost), int(side), iq.tobytes()))
        except queue.Full: self.dropped += 1                             # decoding fell behind

    def hop(self, second=None): self.q.put((b"H", 0, 0, int(second or 0), b""), timeout=10)

    @property
    def channel(self): return self._channel

    @channel.setter
    def channel(self, v):
        if v != self._channel: self._channel = v; self.q.put((b"C", 0, 0, int(v), b""), timeout=10)

    def alive(self): return self.p.poll() is None

    def state(self): return dict(self.now, **(dict(dropped=self.dropped) if self.dropped else {}))

    def close(self):
        try: self.q.put(None, timeout=10); self.p.wait(timeout=30)
        except (queue.Full, subprocess.TimeoutExpired): self.p.kill(); self.p.wait()
        self.t[1].join(timeout=5)


if __name__ == "__main__":
    try: serve(*map(float, sys.argv[1:4]), sys.stdin.buffer, sys.stdout.buffer)
    except (BrokenPipeError, KeyboardInterrupt): pass
