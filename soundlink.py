"""The wireless speaker link of an LG soundbar (5730.35 and 5732.35 MHz) -> sound. How the format was worked out and what is still
missing: docs/soundbar-link.md.

Packets are pi/4-DQPSK at 1.5 Mbaud, one every 4.52 ms, on the two channels in turn. They aren't encrypted: every bit is XORed
with a fixed pattern that depends only on its place. Live turns a recording without gaps (receivers with the feature
"gapfree4") into sound as it arrives. Any sample rate from 4 MS/s works: a carrier near the band edge may wrap round, since the
two channels are never on together."""
import numpy as np

MHZ, LO, HI = 5731, 5729.5, 5733.5                     # where to tune, and where Listen means this link
CYCLE = 4.52e-3; RATE = 1.5e6; CARRIERS = (5730.318, 5732.318)
KNOWN = "0111100001111000011110000111101110110100010001100111110011011000101011001011011111001010011000011111110111101111101110000011110"   # bits 68.. of a speaker packet
STEP = {"00": 0, "01": 1, "11": 2, "10": 3}; GRAY = np.array([[0, 0], [0, 1], [1, 1], [1, 0]], np.uint8)
_k = np.array([STEP[KNOWN[i:i + 2]] for i in range(0, len(KNOWN) // 2 * 2, 2)])
REF = np.exp(-1j * np.radians(45 + 90 * _k)); NEED = 30 + 100 + 3 * 228      # phase steps: preamble, header, three blocks


def _taps(fs):
    t = np.arange(-int(4 * fs / RATE), int(4 * fs / RATE) + 1) / fs * RATE; f = np.linspace(-.7, .7, 281)
    H = np.cos(np.pi / 2 * np.clip((np.abs(f) - .3) / .4, 0, 1)); h = (H[:, None] * np.cos(2 * np.pi * f[:, None] * t)).sum(0); return h / np.sqrt((h ** 2).sum())


# Every 456-bit block is a shortened BCH code (511, 475) that mends up to 4 wrong bits: x^9 + x^4 + 1, roots a, a^3, a^5, a^7.
EXP = [1]
for _ in range(510): EXP.append((EXP[-1] << 1) ^ (0x211 if EXP[-1] & 256 else 0))
LOG = {v: i for i, v in enumerate(EXP)}; EXP = np.array(EXP * 2)
_p = 455 - np.arange(456); _S = [EXP[_p * m % 511] for m in (1, 3, 5, 7)]; WHITE = [[2, 174, 395, 309], [323, 39, 445, 310], [202, 161, 371, 231]]      # WHITE: the fixed pattern's own syndromes, per block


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
    """Mend three blocks; -> (bits, [ok, ok, ok], bits mended). If a plain repair fails, the most doubtful symbols are flipped first."""
    ok = []; fixed = 0
    for k in range(3):
        b = bits[456 * k:456 * k + 456]; s = [x ^ y for x, y in zip(syndromes(b), WHITE[k])]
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


class Reader:
    """One burst's samples -> the bits of its first three blocks."""
    PH = 8                                                # sampling moments tried per symbol

    def __init__(self, fs, tuned):
        self.fs, self.h = fs, _taps(fs)
        n = np.arange(int(3e-3 * fs)); self.mix = [np.exp(-2j * np.pi * (c - tuned) * 1e6 / fs * n) for c in CARRIERS]
        k = np.arange(NEED + 100) * fs / RATE; self.t = k[None, :] + (np.arange(self.PH) / self.PH * fs / RATE)[:, None]
        self.last = 0                                     # the channel of the last packet: the next one is normally on the other

    def _find(self, z, ch):
        y = np.convolve(z * self.mix[ch][:len(z)], self.h, "same"); t = np.minimum(self.t, len(y) - 1.001); i = t.astype(int); q = t - i
        s = y[i] * (1 - q) + y[i + 1] * q; d = s[:, 1:] * np.conj(s[:, :-1]); d /= np.maximum(np.abs(d), 1e-9); best = (0,)
        for ph in range(self.PH):
            g = np.correlate(d[ph, :190], np.conj(REF), "valid"); j = int(np.abs(g).argmax()); v = abs(g[j]) / len(REF)
            if v > best[0]: best = (v, d[ph], j, np.angle(g[j]), s[ph])
        return best

    def bits(self, z):
        """-> (the bits (1368), which of the three blocks are right, how many bits were mended), or None if it isn't a sound packet."""
        if len(z) < (NEED + 2) * self.fs / RATE: return None
        z = z[:len(self.mix[0])]; ch = 1 - self.last; best = self._find(z, ch)
        if best[0] < .8:
            other = self._find(z, 1 - ch)
            if other[0] > best[0]: best, ch = other, 1 - ch
        if best[0] < .5: return None
        self.last = ch; _, d, j, turn, s = best; a = j - 34 + 130
        if a < 0 or a + 684 > len(d): return None
        e = d[j:a + 684] * np.exp(-1j * turn); turn += np.angle(-(e ** 4).sum()) / 4                  # the exact carrier, from all symbols
        # coherent: take the carrier and the 45 degrees per symbol away, follow the phase, slice the four corners, then take the steps
        s = s[j:a + 685]; s = s * np.exp(-1j * (turn + np.pi / 4) * np.arange(len(s))); s /= np.maximum(np.abs(s), 1e-9)
        ph = np.unwrap(np.angle(np.convolve(-s ** 4, np.ones(61), "same"))) / 4; g = np.degrees(np.angle(s * np.exp(-1j * ph))) % 360
        c = (g // 90).astype(int) % 4; far = 45 - np.abs(g % 90 - 45); st = (c[1:] - c[:-1]) % 4; doubt = np.minimum(far[1:], far[:-1])
        return repair(GRAY[st[a - j:a - j + 684]].ravel(), doubt[a - j:a - j + 684])


# The fixed pattern over the audio bits, as signs: 48 samples of 8 bits for the two channels, 16 for the bass
SIGNS = [np.unpackbits(np.frombuffer(bytes.fromhex(h), np.uint8)).reshape(-1, 8) * 2. - 1 for h in (
    "3d9b33bd14c985bfaace1dc5ede9546887ccde5c4110c1a3263a5e9de6d3c8cc3c30b68570b5d447b06f12867ebc33ce",
    "7048bb90b967525f9d80acee51b92ed247932cde51033bcf18d665726a8f8b2314adc2289a194145d46bba0eb82135da",
    "96a99bdc09c7bcf999f7a241d6beeef7")]


# The 12 bits after the data say how large the block's numbers are, up to a fixed pattern. Blocks 0 and 1: 5 to 7 bits are sent as they
# are, 8 bits count double (and 9 four times: a guess, not heard yet). Bass: always the lower 8 bits.
# Very quiet blocks are packed in another way that isn't worked out; they give a number outside this range.
SIZE = [0b100010011110, 0b110111110000, 0b011100011011]; NEEDS = [(5, 9), (5, 9), (0, 15)]
WEIGHT = 2. ** np.arange(7, -1, -1)


def samples(k, b):
    """The numbers in block k and what they repeat after: (values, 32...1024), or None if this kind of block can't be read."""
    n = int(b[384:396] @ (1 << np.arange(11, -1, -1))) ^ SIZE[k]
    if not NEEDS[k][0] <= n <= NEEDS[k][1]: return None
    w = b[:384].reshape(-1, 8) if k < 2 else b[:384].reshape(-1, 24)[:, 16:]; big = 2 ** max(0, n - 7) if k < 2 else 1; n = min(n, 8) if k < 2 else 8
    return (((w * 2. - 1) * SIGNS[k] > 0) * WEIGHT)[:, 8 - n:].sum(1) * big, 2 ** n * big


class Sound:
    """Three blocks per packet -> 48 frames of (A, B, bass) at 10,619 frames/s, high-passed at 35 Hz (bass 20). A block that
    couldn't be mended or read, or a whole missed packet, becomes a smooth bridge instead of a click."""
    def __init__(self):
        self.last = [None] * 3; self.slope = [0.] * 3; self.lev = [0.] * 3; self.sub = 0.; self.lost = [False] * 3; self.mod = [64] * 3

    def _steps(self, k, n, got):
        """The n steps from the last sample on. Numbers wrap round: each is taken to be the one nearest to its neighbour."""
        at = self.last[k]
        if got is None:
            d = self.slope[k] * .7 ** np.arange(1, n + 1); self.lost[k] = True
            if at is not None: self.last[k] = at + d.sum()
            return d
        v, m = got; wrap = lambda d, m: (d + m / 2) % m - m / 2; d = np.empty(n); d[1:] = wrap(np.diff(v), m)
        d[0] = 0 if at is None else wrap(v[0] - at, min(m, self.mod[k]))       # the block before may have wrapped round earlier
        self.last[k], self.mod[k], self.slope[k] = v[-1], m, float(np.clip(d[-1], -8, 8))
        if self.lost[k]:                                                      # back from a bridge without a step
            d = np.diff(np.r_[0, np.cumsum(d) - d[0] * np.maximum(0, 1 - np.arange(n) / min(n, 24))]); self.lost[k] = False
        return d

    def add(self, b, ok=(True, True, True)):
        out = []
        for k in range(3):
            n = 48 if k < 2 else 16; d = self._steps(k, n, samples(k, b[456 * k:456 * k + 456]) if b is not None and ok[k] else None)
            r = 1 - 2 * np.pi * (35 / 10619.5 if k < 2 else 20 / 3539.8); o = np.empty(n); l = self.lev[k]
            for i, x in enumerate(d.tolist()): l = r * (l + x); o[i] = l
            self.lev[k] = l; out.append(o)
        u = np.interp(np.arange(1, 49) / 3, np.arange(17), np.r_[self.sub, out[2]]); self.sub = out[2][-1]
        return np.stack([out[0], out[1], u], 1)


class Live:
    """Frames of a recording without gaps, as they arrive -> 16-bit mono sound at `out` samples/s."""
    def __init__(self, fs, tuned=MHZ, out=31250):
        self.fs, self.out, self.reader, self.sound = fs, out, Reader(fs, tuned), Sound(); self.idx = self.last = None; self.parts = []; self.n = 0
        self.stat = dict(packets=0, missed=0, bad_blocks=0, mended_bits=0, lost=0); self.gain = 100.; self.tail = 0.; self.pos = 0.; self.level_db = None

    def feed(self, idx, iq, lost=0):
        """One frame (first sample number, int8 pairs) -> the sound of the burst that ended before it, or None."""
        out = None; self.stat["lost"] += int(lost)
        if self.parts and idx != self.idx + self.n: out = self._burst(); self.parts, self.n = [], 0
        if not self.parts: self.idx = idx
        self.parts.append(iq); self.n += len(iq); return out

    def _burst(self):
        if self.n < 500e-6 * self.fs: return None                       # the soundbar's own short packets
        z = np.concatenate(self.parts).astype(np.float32); z -= z.mean(0); got = self.reader.bits(z[:, 0] + 1j * z[:, 1])    # the board's DC offset sits beside a carrier
        t = self.idx / self.fs; running = self.last is not None and t - self.last < 0.1
        if got is None or sum(got[1]) < (1 if running else 2): return None                    # other signals now and then look like a packet, but their check bits don't fit
        gap = 0 if self.last is None else max(0, round((t - self.last) / CYCLE) - 1); self.last = t
        gap = gap if gap < 100 else 0                                    # longer than that is a pause, not missed packets
        bits, ok, mended = got; s = self.stat; s["packets"] += 1; s["missed"] += gap; s["bad_blocks"] += 3 - sum(ok); s["mended_bits"] += mended
        x = np.vstack([self.sound.add(None) for _ in range(gap)] + [self.sound.add(bits, ok)]); return self._pcm(x @ (.5, .5, .7))

    def _pcm(self, x):
        self.gain = max(np.percentile(np.abs(x), 90) * 1.6, self.gain * .999, 20.)          # a slow automatic level that one click doesn't turn down
        y = np.r_[self.tail, x]; t = np.arange(self.pos, len(x), 48 / CYCLE / self.out); self.pos = float(t[-1]) + 48 / CYCLE / self.out - len(x); self.tail = x[-1]
        p = np.interp(t, np.arange(len(y)), y) / self.gain; self.level_db = round(10 * np.log10(float(np.mean(p ** 2)) + 1e-9), 1)
        return np.round(np.clip(p, -1, 1) * 28000).astype(np.int16)
