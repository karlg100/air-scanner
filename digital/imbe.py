"""The IMBE voice codec (TIA-102.BABA-A) that P25 Phase 1 radios speak: 144 bits in, 20 ms of sound out. Decoding only.

Follows the published standard: error correction (chapter 7), model parameters (6), spectral enhancement (8), smoothing under
errors (9) and synthesis (11). The structure and the reading of the standard's unclear spots follow the sdr-p25 crate by Mark
Tomlin, MimoCAD Inc. (MIT licence, in imbe_tables.py with the tables). IMBE's patents have expired. The half-rate codec of DMR
and P25 Phase 2 (AMBE+2) is still patented in the US, so it isn't here: see docs/digital-voice.md."""
import numpy as np
from . import imbe_tables as T
from .fec import GOLAY23, P25_15, to_bits, to_int

FS, N = 8000, 160
_IL = np.array(T.INTERLEAVE).reshape(-1, 2)                                 # 144 on-air bits -> (code word, bit)
_LEN = (23, 23, 23, 23, 15, 15, 15, 7)
_AT = [np.array([int(np.flatnonzero((_IL[:, 0] == w) & (_IL[:, 1] == b))[0]) for b in range(n - 1, -1, -1)]) for w, n in enumerate(_LEN)]
_U = (12, 12, 12, 12, 11, 11, 11, 7)


def _mask(u0):
    """The bits c1..c6 are scrambled with, seeded by the first word so that a wrong first word ruins the frame visibly."""
    p = u0 << 4; out = []
    for n in _LEN[1:7]:
        v = 0
        for _ in range(n): p = (173 * p + 13849) & 0xFFFF; v = v << 1 | p >> 15
        out.append(v)
    return out


def unpack(bits):
    """144 on-air bits -> (the 8 data words, errors corrected in each protected word)."""
    bits = np.asarray(bits); w = [to_int(bits[a]) for a in _AT]
    u, e = GOLAY23.decode(w[0]); U, err = [u], [e]
    for i, m in enumerate(_mask(u), 1):
        u, e = (GOLAY23 if i < 4 else P25_15).decode(w[i] ^ m); U.append(u); err.append(e)
    return U + [w[7]], err


def pack(U):
    out = np.zeros(144, int); m = [0] + _mask(U[0]) + [0]
    for i, a in enumerate(_AT):
        w = U[i] if i == 7 else (GOLAY23 if i < 4 else P25_15).encode(U[i])
        out[a] = to_bits(w ^ m[i], _LEN[i])
    return out


# ---- layout for each number of harmonics L ----
bands = lambda L: (L + 2) // 3 if L <= 36 else 12
harmonics = lambda b0: int(0.9254 * int((b0 + 39.5) / 4 + 0.25))


class Layout:
    """Where the 88 data bits go, the quantizer steps and the inverse transforms, for L harmonics."""
    _all = {}

    def __new__(cls, L):
        if L not in cls._all: cls._all[L] = o = super().__new__(cls); o._make(L)
        return cls._all[L]

    def _make(self, L):
        i = L - 9; K = self.K = bands(L); J = [int(x) for x in T.BLOCKS[i].split()]
        self.L, self.J = L, J
        self.w = w = [8, K, 6] + [int(x) for x in T.GAIN_BITS[i].split()] + [int(x, 16) for x in T.BITS[i]] + [1]
        # chapter 7.1: the bits that matter most go in the best protected words
        scan = [(m, b) for b in range(max(w[3:L + 2]) - 1, -1, -1) for m in range(3, L + 2) if w[m] > b]
        self.order = ([(0, b) for b in range(7, 1, -1)] + [(2, 5), (2, 4), (2, 3)] + scan[:39] + [(1, b) for b in range(K - 1, -1, -1)] +
                      [(2, 2), (2, 1)] + scan[39:] + [(2, 0), (0, 1), (0, 0), (L + 2, 0)])
        ki = [(b, k) for b in range(6) for k in range(2, J[b] + 1)]           # block and coefficient of b8..b(L+1)
        self.bits = np.array(w[3:L + 2])
        self.step = np.array(list(T.GAIN_STEP[i]) + [T.STEP[n - 1] * T.SPREAD[k - 2] if n else 0 for n, (_, k) in zip(w[8:L + 2], ki)])
        dct = lambda n: np.array([[(1 if k == 0 else 2) * np.cos(np.pi * k * (j + 0.5) / n) for k in range(n)] for j in range(n)])
        # one matrix from (gain, b3..b(L+1)) straight to the L log amplitudes
        M = np.zeros((L, L)); G = dct(6); r0 = 0
        for b in range(6):
            D = dct(J[b]); s = slice(r0, r0 + J[b]); r0 += J[b]
            M[s, :6] = D[:, :1] * G[b]
            for n, (bb, k) in enumerate(ki):
                if bb == b: M[s, 6 + n] = D[:, k - 1]
        self.M = M; self.rho = 0.4 if L <= 15 else 0.03 * L - 0.05 if L <= 24 else 0.7
        self.band = np.minimum(np.arange(L) // 3, 11)

    def values(self, U):
        """The 8 data words -> the quantizer values b0..b(L+2)."""
        q = [0] * (self.L + 3)
        for (m, b), x in zip(self.order, (x for u, n in zip(U, _U) for x in to_bits(u, n))): q[m] |= x << b
        return q

    def words(self, q):
        x = [q[m] >> b & 1 for m, b in self.order]; out = []; p = 0
        for n in _U: out.append(to_int(x[p:p + n])); p += n
        return out

    def predict(self, prev):
        """What the last frame's log amplitudes say about this one's, on this frame's harmonics."""
        P = len(prev); y = np.interp(P / self.L * np.arange(1, self.L + 1), np.arange(P + 2), np.concatenate([[0], prev, prev[-1:]]))
        return self.rho * (y - y.mean())


_W = np.clip((105 - np.abs(np.arange(-256, 257))) * 0.02, 0, 1)             # Annex I, the synthesis window; index n + 256
_NOISE = np.zeros(53125)
_u = 3147
for _i in range(53125): _u = (171 * _u + 11213) % 53125; _NOISE[_i] = _u
_GAMMA = 146.64327
_n = np.arange(N)
_W0, _W1 = _W[256 + _n], _W[256 + _n - N]
_DEN = _W0 ** 2 + _W1 ** 2


class Decoder:
    """frame(bits) -> 160 samples at 8 kHz (float, 16-bit scale). Keeps what one frame needs from the last."""
    def __init__(self): self.t = 0; self.er = 0.0; self.reset()

    def reset(self):
        self.w0, self.V, self.A = 0.02985 * np.pi, np.zeros(30, bool), np.ones(30); self.logs = np.zeros(30)
        self.phi, self.psi = np.zeros(57), np.zeros(57); self.uv = np.zeros(256); self.se, self.tau = 75000.0, 20480.0
        self.last = None; self.bad = 0

    def frame(self, bits):
        U, err = unpack(bits); et = sum(err); self.er = 0.95 * self.er + 0.000365 * et
        b0 = U[0] >> 6 << 2 | U[7] >> 1 & 3
        if self.er > 0.0875: self.reset(); return np.zeros(N)
        if b0 > 207 or et >= 10 + 40 * self.er:                              # unusable: say the last one again, for a moment
            self.bad += 1
            if self.last is None or self.bad > 3: self.reset(); return np.zeros(N)
            return self._speak(*self.last, 0, 0)
        self.bad = 0; Y = Layout(harmonics(b0)); q = np.array(Y.values(U)); L = Y.L
        V = (q[1] >> (Y.K - 1 - Y.band) & 1).astype(bool)
        g = np.concatenate([[T.GAIN[q[2]]], np.where(Y.bits > 0, Y.step * (q[3:L + 2] - 2.0 ** (Y.bits - 1) + 0.5), 0)])
        self.logs = Y.M @ g + Y.predict(self.logs)
        self.last = (4 * np.pi / (b0 + 39.5), V, 2.0 ** self.logs)
        return self._speak(*self.last, et, err[4])

    def _speak(self, w0, V, M, et, e4):
        L = len(M); l = np.arange(1, L + 1)
        # chapter 8: sharpen the formants, keep the energy
        c = np.cos(w0 * l); r0 = float((M ** 2).sum()); r1 = float((M ** 2 * c).sum()); d = w0 * r0 * (r0 ** 2 - r1 ** 2)
        w = np.sqrt(M) * np.maximum(0.96 * np.pi * (r0 ** 2 + r1 ** 2 - 2 * r0 * r1 * c) / d, 0) ** 0.25 if d > 0 else np.ones(L)
        A = M * np.where(8 * l <= L, 1, np.clip(w, 0.5, 1.2)); A *= np.sqrt(r0 / max(float((A ** 2).sum()), 1e-30))
        # chapter 9: under bit errors, loud harmonics are taken as voiced and outbursts are held down
        self.se = max(0.95 * self.se + 0.05 * r0, 10000.0)
        if self.er > 0.005 or et > 4:
            V = V | (A > (45.255 * self.se ** 0.375 / np.exp(277.26 * self.er) if self.er <= 0.0125 and e4 == 0 else 1.414 * self.se ** 0.375))
        if self.er <= 0.005 and et <= 6: self.tau = 20480.0
        else:
            self.tau += 6000 - 300 * et; am = float(A.sum())
            if self.tau < am: A = A * max(self.tau, 0) / am
        return self._synth(w0, V, A)

    def _synth(self, w0, V, A):
        L, P = len(A), len(self.A); p0 = self.w0
        noise = _NOISE[(self.t * N + np.arange(209)) % 53125]; self.t += 1
        # 11.2: unvoiced bands are shaped noise
        x = np.zeros(256); n = np.arange(-104, 105); x[n] = (noise - 26562) * _W[256 + n]; X = np.fft.rfft(x)
        e = np.minimum(np.ceil(256 / (2 * np.pi) * (np.arange(1, L + 2) - 0.5) * w0).astype(int), 128); g = np.zeros(129)
        for k in np.flatnonzero(~V):
            if e[k + 1] > e[k]: g[e[k]:e[k + 1]] = _GAMMA * A[k] / max(np.sqrt(np.mean(np.abs(X[e[k]:e[k + 1]]) ** 2)), 1e-9)
        uv = np.roll(np.fft.irfft(X * g, 256), 128)                          # index n + 128
        a = np.where(_n < 128, self.uv[np.minimum(_n + 128, 255)], 0); b = np.where(_n >= 32, uv[np.maximum(_n - 32, 0)], 0)
        out = (_W0 * a + _W1 * b) / _DEN
        # 11.3: voiced harmonics are sinusoids whose phase carries on from the last frame
        l = np.arange(1, 57); psi = self.psi[1:] + (p0 + w0) * l * N / 2
        rho = 2 * np.pi * noise[l + 104] / 53125 - np.pi; phi = np.where(l <= L // 4, psi, psi + (~V).sum() * rho / L)
        phi = (phi + np.pi) % (2 * np.pi) - np.pi; old = self.phi[1:]
        Z = max(L, P); l = l[:Z]; new, old = phi[:Z], old[:Z]
        pad = lambda v, n: np.concatenate([v, np.zeros(Z - n, v.dtype)])
        Ac, Ap, Vc, Vp = pad(A, L), pad(self.A, P), pad(V, L), pad(self.V, P)
        smooth = Vc & Vp & (l < 8) if abs(w0 - p0) < 0.1 * w0 else np.zeros(Z, bool)
        k = Vp & ~smooth
        if k.any(): out += 2 * _W0 * (Ap[k] @ np.cos(p0 * np.outer(l[k], _n) + old[k, None]))
        k = Vc & ~smooth
        if k.any(): out += 2 * _W1 * (Ac[k] @ np.cos(w0 * np.outer(l[k], _n - N) + new[k, None]))
        k = smooth
        if k.any():
            dphi = new[k] - old[k] - (p0 + w0) * l[k] * N / 2; dw = (dphi - 2 * np.pi * np.floor((dphi + np.pi) / (2 * np.pi))) / N
            th = old[k, None] + np.outer(p0 * l[k] + dw, _n) + np.outer((w0 - p0) * l[k], _n ** 2 / (2 * N))
            out += 2 * ((Ap[k, None] + np.outer(Ac[k] - Ap[k], _n / N)) * np.cos(th)).sum(0)
        self.w0, self.V, self.A, self.uv = w0, V, A, uv
        self.phi = np.concatenate([[0], phi]); self.psi = self.phi
        return out
