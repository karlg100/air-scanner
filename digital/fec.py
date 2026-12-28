"""Error correction for digital voice radio: the codes P25 (TIA-102) and DMR (ETSI TS 102 361-1) put on the air.

Words are plain ints, first bit on the air highest; bit strings are lists or arrays of 0/1. Decoders return the data and how
many bits they corrected, or None when there is too much damage. The encoders are here for the tests."""
import numpy as np

parity = lambda x: bin(x).count("1") & 1


def to_int(bits):
    v = 0
    for b in bits: v = v << 1 | int(b)
    return v


def to_bits(v, n): return [v >> i & 1 for i in range(n - 1, -1, -1)]


def to_bytes(bits): return bytes(to_int(bits[i:i + 8]) for i in range(0, len(bits), 8))


# ---- cyclic codes that are decoded from a table of syndromes ----
class Cyclic:
    """(n, k) systematic code of a generator polynomial, correcting up to t bits; `ext` adds an overall parity bit at the end."""
    def __init__(self, n, k, poly, t, ext=False):
        self.n, self.k, self.r, self.poly, self.ext = n, k, n - k, poly, ext
        self.rem = [self._rem(1 << i) for i in range(n)]
        self.fix = {0: 0}; pats = [0]
        for _ in range(t):
            pats = [p | 1 << i for p in pats for i in range(p.bit_length(), n)]
            for p in pats: self.fix.setdefault(self.syn(p), p)

    def _rem(self, v):
        for i in range(self.n - 1, self.r - 1, -1):
            if v >> i & 1: v ^= self.poly << (i - self.r)
        return v

    def syn(self, w):
        s = i = 0
        while w:
            if w & 1: s ^= self.rem[i]
            w >>= 1; i += 1
        return s

    def encode(self, d):
        w = d << self.r; w |= self.syn(w)
        return w << 1 | parity(w) if self.ext else w

    def decode(self, w):
        last = w & 1 if self.ext else 0
        if self.ext: w >>= 1
        e = self.fix.get(self.syn(w))
        if e is None: return None
        n = bin(e).count("1"); w ^= e
        if self.ext: n += parity(w) != last
        return w >> self.r, n


GOLAY23 = Cyclic(23, 12, 0xC75, 3)
GOLAY24 = Cyclic(23, 12, 0xC75, 3, ext=True)      # P25's (24,12) and (18,6), DMR's (20,8): the shorter ones have leading zeros
QR16 = Cyclic(15, 7, 0x139, 2, ext=True)          # DMR's EMB: (17,9) quadratic residue, shortened by two and extended


def golay_ext(w, k):
    """A (12 + k, k) shortened extended Golay word. Four wrong bits are noticed, not corrected."""
    r = GOLAY24.decode(w)
    return None if r is None or r[1] > 3 or r[0] >> k else r


class Hamming:
    """Single-error-correcting code given by each data bit's parity bits (first data bit first)."""
    def __init__(self, rows, r):
        self.k, self.r, self.n = len(rows), r, len(rows) + r
        cols = list(rows) + [1 << i for i in range(r - 1, -1, -1)]          # what an error in each bit does to the syndrome
        self.rows = rows; self.fix = {0: 0, **{c: 1 << (self.n - 1 - i) for i, c in enumerate(cols)}}

    def _par(self, d):
        p = 0
        for i, row in enumerate(self.rows):
            if d >> (self.k - 1 - i) & 1: p ^= row
        return p

    def encode(self, d): return d << self.r | self._par(d)

    def decode(self, w):
        e = self.fix.get(self._par(w >> self.r) ^ (w & (1 << self.r) - 1))
        return None if e is None else ((w ^ e) >> self.r, int(e > 0))


P25_15 = Hamming((15, 14, 13, 12, 11, 10, 9, 7, 6, 5, 3), 4)
P25_10 = Hamming((14, 13, 11, 7, 3, 12), 4)
DMR_15 = Hamming((9, 13, 15, 14, 7, 10, 5, 11, 12, 6, 3), 4)
DMR_13 = Hamming((15, 14, 7, 10, 5, 11, 12, 6, 3), 4)
DMR_16 = Hamming((19, 26, 31, 28, 14, 21, 11, 22, 25, 13, 7), 5)
DMR_7 = Hamming((5, 7, 6, 3), 3)


# ---- Reed-Solomon ----
class RS:
    """Reed-Solomon over GF(2^m) with roots a^1..a^parity. Symbols are in air order, data first."""
    def __init__(self, m, prim):
        self.q = (1 << m) - 1; self.exp = [0] * (2 * self.q); self.log = [0] * (self.q + 1); x = 1
        for i in range(self.q):
            self.exp[i] = self.exp[i + self.q] = x; self.log[x] = i; x <<= 1
            if x > self.q: x ^= prim

    def mul(self, a, b): return self.exp[self.log[a] + self.log[b]] if a and b else 0

    def encode(self, data, par):
        g = [1]                                                             # highest power first
        for i in range(1, par + 1):
            g = [a ^ self.mul(b, self.exp[i]) for a, b in zip(g + [0], [0] + g)]
        rem = list(data) + [0] * par
        for i in range(len(data)):
            c = rem[i]
            if c:
                for j, v in enumerate(g): rem[i + j] ^= self.mul(c, v)
        return list(data) + rem[len(data):]

    def _eval(self, poly, x):                                               # poly lowest power first
        v = 0
        for c in reversed(poly): v = self.mul(v, x) ^ c
        return v

    def decode(self, sym, par, erased=()):
        """-> (data symbols, symbols corrected) or None. `erased`: positions known to be bad, which cost half as much."""
        n = len(sym); w = list(sym); q = self.q
        for i in erased: w[i] = 0
        c = w[::-1]; S = [self._eval(c, self.exp[i]) for i in range(1, par + 1)]
        if not any(S): return w[:n - par], len(erased)
        if len(erased) > par: return None
        lam = [1]
        for i in erased:
            X = self.exp[(n - 1 - i) % q]; lam = [a ^ self.mul(b, X) for a, b in zip(lam + [0], [0] + lam)]
        L = E = len(erased); B = lam[:]; b = 1; m = 1                          # Berlekamp-Massey, started from the erasures
        for r in range(E, par):
            d = 0
            for j in range(min(len(lam), r + 1)): d ^= self.mul(lam[j], S[r - j])
            if d:
                k = self.exp[(self.log[d] - self.log[b]) % q]
                sh = [0] * m + [self.mul(k, v) for v in B]; N = max(len(lam), len(sh))
                new = [(lam[i] if i < len(lam) else 0) ^ (sh[i] if i < len(sh) else 0) for i in range(N)]
                if 2 * L <= r + E: B, b, L, m = lam, d, r + 1 + E - L, 1
                else: m += 1
                lam = new
            else: m += 1
        while lam and not lam[-1]: lam.pop()
        deg = len(lam) - 1
        if 2 * deg - E > par: return None
        om = [0] * par
        for i in range(par):
            for j in range(min(i + 1, len(lam))): om[i] ^= self.mul(lam[j], S[i - j])
        dl = [lam[i] if i % 2 else 0 for i in range(1, len(lam))]               # formal derivative
        found = 0
        for p in range(n):
            xi = self.exp[-p % q]
            if self._eval(lam, xi): continue
            den = self._eval(dl, xi)
            if not den: return None
            c[p] ^= self.mul(self._eval(om, xi), self.exp[-self.log[den] % q]); found += 1
        if found != deg or any(self._eval(c, self.exp[i]) for i in range(1, par + 1)): return None
        return c[::-1][:n - par], found


GF64 = RS(6, 0x43)                                # P25
GF256 = RS(8, 0x11D)                              # DMR


# ---- the P25 network identifier: BCH (63,16) ----
_NID = None


def _nid_table():
    global _NID
    if _NID is None:
        t = np.zeros(1, np.uint64)
        for i in range(16):
            r = 1 << (47 + i)
            for j in range(62, 46, -1):
                if r >> j & 1: r ^= 0xCD930BDD3B2B << (j - 47)
            t = np.concatenate([t, t ^ np.uint64(1 << (47 + i) | r)])
        _NID = t
    return _NID


def nid_encode(nac, duid):
    w = int(_nid_table()[nac << 4 | duid]); return w << 1 | parity(w)


def nid_decode(w):
    """64 bits -> (NAC, data unit id, bits corrected), or None past the 11 the code can correct."""
    t = _nid_table(); d = np.bitwise_count(t ^ np.uint64(w >> 1)); i = int(np.argmin(d))
    return None if d[i] > 11 else (i >> 4, i & 15, int(d[i]))


# ---- checksums ----
def crc16(data):
    """CRC-CCITT as P25 and DMR control messages use it (starts at 0, sent inverted)."""
    c = 0
    for b in data:
        c ^= b << 8
        for _ in range(8): c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
    return c ^ 0xFFFF


# ---- P25's rate 1/2 trellis (control channel messages): 98 symbols <-> 12 bytes ----
_POINTS = ((1, -1), (-1, -1), (3, -3), (-3, -3), (-3, -1), (3, -1), (-1, -3), (1, -3), (-3, 3), (3, 3), (-1, 1), (1, 1), (1, 3), (-1, 3), (3, 1), (-3, 1))
_NEXT = ((0, 15, 12, 3), (4, 11, 8, 7), (13, 2, 1, 14), (9, 6, 5, 10))
_PAIR = np.array([[_POINTS[p] for p in row] for row in _NEXT], float)          # [state, input] -> two symbol levels
_ORDER = [8 * ((o if o < 26 else (o - 26) % 24) // 2) + 2 * (0 if o < 26 else 1 + (o - 26) // 24) + o % 2 for o in range(98)]     # on-air place -> coder place


def trellis_encode(block):
    d = [b >> s & 3 for b in block for s in (6, 4, 2, 0)] + [0]; out = []; st = 0
    for x in d: out += list(_PAIR[st, x]); st = x
    return [out[i] for i in _ORDER]


def trellis_decode(levels):
    """98 received symbol levels (nominally -3, -1, 1, 3) -> 12 bytes. Always gives the nearest message: check its CRC."""
    r = np.empty(98); r[_ORDER] = levels
    pm = np.array([0, 1e9, 1e9, 1e9]); back = []
    for i in range(49):
        c = pm[:, None] + np.abs(_PAIR - r[2 * i:2 * i + 2]).sum(2)
        back.append(c.argmin(0)); pm = c.min(0)
    s = 0; seq = []
    for b in reversed(back): seq.append(s); s = int(b[s])
    seq = seq[::-1][:48]
    return bytes(seq[i] << 6 | seq[i + 1] << 4 | seq[i + 2] << 2 | seq[i + 3] for i in range(0, 48, 4))


# ---- DMR's block product turbo code (196,96), and the link control spread over voice bursts ----
_BPTC = [(i * 181) % 196 for i in range(196)]


def bptc_encode(bits):
    m = np.zeros((13, 15), int); d = [0, 0, 0] + list(bits)
    for r in range(9): m[r] = to_bits(DMR_15.encode(to_int(d[11 * r:11 * r + 11])), 15)
    for c in range(15): m[:, c] = to_bits(DMR_13.encode(to_int(m[:9, c])), 13)
    out = [0] * 196
    for i, b in enumerate([0] + [int(x) for x in m.ravel()]): out[_BPTC[i]] = b
    return out


def bptc_decode(bits):
    """196 bits -> (96 bits, corrections), or None if rows and columns can't be made to agree."""
    m = np.array([int(bits[p]) for p in _BPTC][1:]).reshape(13, 15); n = 0
    for _ in range(4):
        bad = 0
        for M, code in ((m.T, DMR_13), (m[:9], DMR_15)):                       # views: corrections land in m
            for row in M:
                w = to_int(row); r = code.decode(w)
                if r is None: bad += 1; continue
                if r[1]: row[:] = to_bits(code.encode(r[0]), code.n); bad += 1; n += 1
        if not bad: return [int(x) for x in m[:9, :11].ravel()[3:]], n
    return None


def emb_lc_encode(lc):
    b = [x for v in lc for x in to_bits(v, 8)]; cs = to_bits(sum(lc) % 31, 5); m = np.zeros((8, 16), int); p = 0
    for r in range(7):
        k = 11 if r < 2 else 10; d = b[p:p + k] + ([] if r < 2 else [cs[r - 2]]); p += k
        m[r] = to_bits(DMR_16.encode(to_int(d)), 16)
    m[7] = m[:7].sum(0) % 2
    return [int(x) for x in m.T.ravel()]


def emb_lc_decode(bits):
    """The 128 bits collected from four voice bursts -> 9 bytes of link control, or None."""
    m = np.array([int(b) for b in bits]).reshape(16, 8).T; d, cs = [], []
    for r in range(7):
        x = DMR_16.decode(to_int(m[r]))
        if x is None: return None
        w = to_bits(x[0], 11); m[r] = to_bits(DMR_16.encode(x[0]), 16)
        d += w if r < 2 else w[:10]
        if r >= 2: cs.append(w[10])
    lc = to_bytes(d)
    return lc if sum(lc) % 31 == to_int(cs) else None
