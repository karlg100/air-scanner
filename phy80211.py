#!/usr/bin/env python3
"""802.11 PHY decoding from ESP32 raw I/Q (ESP Air Scanner).

What it gets out of a capture, per packet:
  OFDM (802.11a/g/n/ax):  L-SIG (rate, length; parity-checked)  ->  format: legacy / HT (11n) / HE (11ax)
                          HT-SIG (MCS, 20/40 MHz, length, LDPC, SGI; CRC-8 checked)
                          HE-SIG-A (MCS, BSS colour, UL/DL, bandwidth, GI/LTF; CRC-4 checked)
                          legacy BPSK/QPSK/16-QAM frames: MAC header (type, addresses), beacon SSID, FCS check
  DSSS (802.11b):         PLCP header (rate, length; CRC-16 checked), 1/2 Mbps MAC header, beacon SSID, FCS check

Formats: legacy (a/g, MAC decoded), HT (11n), VHT (11ac), HE (11ax) signal fields.
Works at 20, 40 or 16 MS/s (16 MS/s is resampled to 20 and the two outermost subcarriers are treated as erasures).
Only numpy is needed.
"""
import numpy as np

# ----------------------------------------------------------------------------- convolutional code (K=7, 133/171)
G0, G1 = 0o133, 0o171
_PAR = np.array([bin(i).count("1") & 1 for i in range(128)], np.int8)

def conv_encode(bits):
    reg = 0; out = []
    for b in bits:
        reg = ((reg << 1) | int(b)) & 0x7F            # bit0 = newest input
        w = int(f"{reg:07b}"[::-1], 2)
        out += [_PAR[w & G0], _PAR[w & G1]]
    return np.array(out, np.int8)

# Viterbi on soft values y (+1 means bit 0, -1 means bit 1, 0 = erased), pairs (A, B)
def _trellis():
    nxt = np.zeros((64, 2), int); outA = np.zeros((64, 2), np.int8); outB = np.zeros((64, 2), np.int8)
    for s in range(64):            # s = previous 6 inputs, bit0 = most recent
        for u in (0, 1):
            reg = ((s << 1) | u) & 0x7F
            w = int(f"{reg:07b}"[::-1], 2)
            outA[s, u], outB[s, u] = _PAR[w & G0], _PAR[w & G1]
            nxt[s, u] = reg & 0x3F
    return nxt, outA, outB
_NXT, _OA, _OB = _trellis()
# predecessor table for vectorised add-compare-select
_PRED = [[] for _ in range(64)]
for _s in range(64):
    for _u in (0, 1):
        _PRED[_NXT[_s, _u]].append((_s, _u))
_P0 = np.array([p[0][0] for p in _PRED]); _U0 = np.array([p[0][1] for p in _PRED])
_P1 = np.array([p[1][0] for p in _PRED]); _U1 = np.array([p[1][1] for p in _PRED])
_SA0 = 1 - 2 * _OA[_P0, _U0].astype(float); _SB0 = 1 - 2 * _OB[_P0, _U0].astype(float)
_SA1 = 1 - 2 * _OA[_P1, _U1].astype(float); _SB1 = 1 - 2 * _OB[_P1, _U1].astype(float)

def viterbi(y, terminated=True):
    y = np.asarray(y, float).reshape(-1, 2); n = len(y)
    pm = np.full(64, -1e9); pm[0] = 0.0
    dec = np.zeros((n, 64), np.int8)
    for t in range(n):
        a, b = y[t]
        m0 = pm[_P0] + _SA0 * a + _SB0 * b
        m1 = pm[_P1] + _SA1 * a + _SB1 * b
        c = m1 > m0
        dec[t] = c; pm = np.where(c, m1, m0)
    s = 0 if terminated else int(np.argmax(pm))
    bits = np.zeros(n, np.int8)
    for t in range(n - 1, -1, -1):
        c = dec[t, s]
        p, u = (_P1[s], _U1[s]) if c else (_P0[s], _U0[s])
        bits[t] = u; s = p
    return bits

PUNCT = {"1/2": None, "2/3": np.array([1, 1, 1, 0], bool), "3/4": np.array([1, 1, 1, 0, 0, 1], bool)}
def depuncture(y, rate):
    p = PUNCT[rate]
    if p is None: return y
    reps = int(np.ceil(len(y) / p.sum())) + 1
    mask = np.tile(p, reps); idx = np.flatnonzero(mask)[:len(y)]
    out = np.zeros(idx[-1] + 1 + (len(p) - 1 - (idx[-1] % len(p))))
    out[idx] = y
    return out[:len(out) - len(out) % 2]

# ----------------------------------------------------------------------------- OFDM constants (20 MHz, 64-FFT)
LTF_F = np.zeros(64, complex)
_l = [1,1,-1,-1,1,1,-1,1,-1,1,1,1,1,1,1,-1,-1,1,1,-1,1,-1,1,1,1,1,0,1,-1,-1,1,1,-1,1,-1,1,-1,-1,-1,-1,-1,1,1,-1,-1,1,-1,1,-1,1,1,1,1]
for _k, _v in zip(range(-26, 27), _l): LTF_F[_k % 64] = _v
LTF_T = np.fft.ifft(LTF_F)
PILOT_K = np.array([-21, -7, 7, 21]); PILOT_V = np.array([1, 1, 1, -1], float)
DATA_K48 = np.array([k for k in range(-26, 27) if k not in (0, -21, -7, 7, 21)])
DATA_K52 = np.array([k for k in range(-28, 29) if k not in (0, -21, -7, 7, 21)])

def _scrambler_seq(seed, n):
    st = [(seed >> i) & 1 for i in range(7)]      # st[6] = x7 ... st[0] = x1 (we keep a simple list register)
    reg = list(st); out = []
    for _ in range(n):
        b = reg[6] ^ reg[3]
        out.append(b); reg = [b] + reg[:6]
    return np.array(out, np.int8)
POLARITY = 1 - 2 * _scrambler_seq(0x7F, 127).astype(float)

def interleave_idx(ncbps, nbpsc, ncol=16):
    """j(k): position of coded bit k after interleaving (802.11 legacy/HT; ncol=13 for the 52-tone HE-SIG)."""
    s = max(nbpsc // 2, 1); nrow = ncbps // ncol
    k = np.arange(ncbps)
    i = nrow * (k % ncol) + k // ncol
    j = s * (i // s) + (i + ncbps - (ncol * i) // ncbps) % s
    return j

RATES = {0b1101: (6, 1, "1/2"), 0b1111: (9, 1, "3/4"), 0b0101: (12, 2, "1/2"), 0b0111: (18, 2, "3/4"),
         0b1001: (24, 4, "1/2"), 0b1011: (36, 4, "3/4"), 0b0001: (48, 6, "2/3"), 0b0011: (54, 6, "3/4")}

def demap(sym, nbpsc, noise=1.0):
    """Soft values (+ = bit 0) for 802.11 Gray constellations (BPSK, QPSK, 16-QAM, 64-QAM)."""
    if nbpsc == 1: return -sym.real / noise
    if nbpsc == 2: return np.stack([-sym.real, -sym.imag], 1).ravel() / noise * np.sqrt(2)
    if nbpsc == 4:
        I, Q = sym.real * np.sqrt(10), sym.imag * np.sqrt(10)
        return np.stack([-I, np.abs(I) - 2, -Q, np.abs(Q) - 2], 1).ravel() / noise
    I, Q = sym.real * np.sqrt(42), sym.imag * np.sqrt(42)
    return np.stack([-I, np.abs(I) - 4, np.abs(np.abs(I) - 4) - 2, -Q, np.abs(Q) - 4, np.abs(np.abs(Q) - 4) - 2], 1).ravel() / noise

def crc8_ht(bits):
    """HT-SIG / VHT-SIG-A / HE-SIG-A CRC: x^8+x^2+x+1, init ones, output complemented (c7 first)."""
    c = [1] * 8
    for b in bits:
        fb = int(b) ^ c[7]
        c = [fb, c[0] ^ fb, c[1] ^ fb] + c[2:7]
    return [1 - v for v in c[::-1]]

def crc32_ok(data):
    import zlib
    return len(data) >= 5 and zlib.crc32(data[:-4]) & 0xFFFFFFFF == int.from_bytes(data[-4:], "little")

def bits_to_bytes(bits):
    bits = np.asarray(bits[:len(bits) // 8 * 8], int).reshape(-1, 8)
    return bytes((bits * (1 << np.arange(8))).sum(1).astype(np.uint8))

def bits_lsb(bits):
    return int(sum(int(b) << i for i, b in enumerate(bits)))

# ----------------------------------------------------------------------------- MAC header parsing
FTYPES = {(0, 0): "assoc req", (0, 1): "assoc resp", (0, 4): "probe req", (0, 5): "probe resp", (0, 8): "beacon",
          (0, 10): "disassoc", (0, 11): "auth", (0, 12): "deauth", (0, 13): "action",
          (1, 8): "block ack req", (1, 9): "block ack", (1, 10): "PS-poll", (1, 11): "RTS", (1, 12): "CTS", (1, 13): "ACK",
          (1, 4): "beamforming report poll", (1, 5): "NDP announcement", (1, 2): "trigger",
          (2, 0): "data", (2, 4): "null", (2, 8): "QoS data", (2, 12): "QoS null"}
mac = lambda b: ":".join(f"{v:02x}" for v in b)

def parse_mac(psdu, complete):
    if len(psdu) < 10: return None
    fc = psdu[0] | (psdu[1] << 8)
    ver, ftype, sub = fc & 3, (fc >> 2) & 3, (fc >> 4) & 15
    if ver != 0 or ftype == 3: return None
    r = dict(type=FTYPES.get((ftype, sub), f"type {ftype}/{sub}"), fcs_ok=bool(complete and crc32_ok(psdu)), bytes=len(psdu))
    to_ds, from_ds = (fc >> 8) & 1, (fc >> 9) & 1
    r["ra"] = mac(psdu[4:10])
    if len(psdu) >= 16 and not (ftype == 1 and sub in (12, 13)): r["ta"] = mac(psdu[10:16])
    if ftype == 0 and len(psdu) >= 22: r["bssid"] = mac(psdu[16:22])
    elif ftype == 2 and len(psdu) >= 22:
        r["bssid"] = mac(psdu[4:10] if to_ds and not from_ds else psdu[10:16] if from_ds and not to_ds else psdu[16:22])
        r["dir"] = "to AP" if to_ds and not from_ds else "from AP" if from_ds and not to_ds else "other"
    if ftype == 0 and sub in (8, 5) and len(psdu) >= 38:           # beacon / probe response: SSID is the first IE
        if psdu[36] == 0 and 38 + psdu[37] <= len(psdu):
            ssid = psdu[38:38 + psdu[37]]
            r["ssid"] = ssid.decode("utf-8", "replace") if ssid.strip(b"\0") else "(hidden)"
    if ftype == 0 and sub == 4 and len(psdu) >= 26 and psdu[24] == 0 and 26 + psdu[25] <= len(psdu):
        r["ssid"] = psdu[26:26 + psdu[25]].decode("utf-8", "replace") or "(any)"
    return r

# ----------------------------------------------------------------------------- front end helpers
def lowpass(x, fs, bw):
    X = np.fft.fft(x); f = np.fft.fftfreq(len(x), 1 / fs); X[np.abs(f) > bw / 2] = 0
    return np.fft.ifft(X)

def to20(x, fs, f_off):
    """Shift f_off Hz to 0 and resample to 20 MS/s. Returns (y, erased_tones) where erased tones lie outside the capture."""
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * f_off * n / fs)
    if fs == 20e6: return y, set()
    if fs == 40e6: return lowpass(y, fs, 19e6)[::2], set()
    if fs == 80e6: return lowpass(y, fs, 19e6)[::4], set()
    # generic (16 MS/s): resample in the frequency domain; tones beyond the captured band are erased
    N = len(y); M = int(round(N * 20e6 / fs))
    Y = np.fft.fftshift(np.fft.fft(y)); Z = np.zeros(M, complex)
    a = (M - N) // 2; Z[a:a + N] = Y
    edge = (fs / 2 - abs(f_off) * 0) / 312.5e3                       # tones above this are missing / aliased
    erased = {k for k in range(-28, 29) if abs(k) > edge - 0.6}
    return np.fft.ifft(np.fft.ifftshift(Z)) * (M / N), erased

def movsum(a, n):
    c = np.cumsum(np.r_[0, a]); return c[n:] - c[:-n]

def find_bursts(y, min_us=8, fs=20e6, k_db=10):
    p = np.abs(y) ** 2; ps = movsum(p, 8) / 8
    floor = np.percentile(ps, 3) + 1e-9
    on = ps > floor * 10 ** (k_db / 10)
    out, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and (on[j] or (j + 40 < n and on[j:j + 40].any())): j += 1
            if j - i >= min_us * fs / 1e6: out.append((i, j))
            i = j
        else: i += 1
    return out, floor

# ----------------------------------------------------------------------------- OFDM receiver
class Sym:
    """Equalised OFDM symbols after channel estimation from the L-LTF."""
    def __init__(self, y, p_ltf, cfo, H, erased):
        self.y, self.p, self.cfo, self.H, self.erased = y, p_ltf, cfo, H, erased
        self.n = np.arange(len(y)); self.ph = 0.0
    def fft(self, start):
        if start + 64 > len(self.y): return None
        seg = self.y[start:start + 64] * np.exp(-1j * self.cfo * self.n[start:start + 64])
        return np.fft.fft(seg)
    def eq(self, idx, pilots=True, pol=1.0, extra=None):
        """Symbol idx counted from L-SIG = 0 (each 80 samples, CP 16)."""
        F = self.fft(self.p + 128 + 16 + 80 * idx)
        if F is None: return None
        H = self.H.copy()
        if extra is not None: H.update(extra)
        Z = {k: F[k % 64] / H[k] for k in H if abs(H[k]) > 1e-9}
        if pilots:
            pv = np.array([Z[k] for k in PILOT_K]) * PILOT_V * pol
            ph = np.angle(pv.sum()); Z = {k: v * np.exp(-1j * ph) for k, v in Z.items()}
        return Z

def ofdm_rx(y, a, b, erased=frozenset()):
    """Synchronise on a burst (20 MS/s samples a..b). Returns Sym or None."""
    s = max(0, a - 20); seg = y[s:min(len(y), a + 420)]
    if len(seg) < 320: return None
    # coarse CFO from the short training field (0.8 us period)
    stf = seg[:160]
    c16 = np.sum(stf[16:] * np.conj(stf[:-16]))
    cfo_c = np.angle(c16) / 16
    n = np.arange(len(y))
    yc = y * np.exp(-1j * cfo_c * n)
    # fine timing: cross-correlate with the long training symbol, look for two peaks 64 apart
    w = yc[s:min(len(y), a + 420)]
    xc = np.abs(np.correlate(w, LTF_T, "valid"))
    if len(xc) < 70: return None
    pair = xc[:-64] + xc[64:]
    p1 = int(np.argmax(pair)); norm = np.sqrt(np.sum(np.abs(w[p1:p1 + 128]) ** 2) * np.sum(np.abs(LTF_T) ** 2) * 2) + 1e-9
    if pair[p1] / norm < 0.45: return None
    p = s + p1
    l1, l2 = yc[p:p + 64], yc[p + 64:p + 128]
    if len(l2) < 64: return None
    cfo_f = np.angle(np.sum(l2 * np.conj(l1))) / 64
    cfo = cfo_c + cfo_f
    corr = np.exp(-1j * cfo * n)
    F1 = np.fft.fft(y[p:p + 64] * corr[p:p + 64]); F2 = np.fft.fft(y[p + 64:p + 128] * corr[p + 64:p + 128])
    H = {k: (F1[k % 64] + F2[k % 64]) / 2 / LTF_F[k % 64] for k in range(-26, 27) if k != 0 and k not in erased}
    return Sym(y, p, cfo, H, set(erased))

def lsig_bits(Z, erased):
    soft = np.array([(-Z[k].real if k in Z and k not in erased else 0.0) for k in DATA_K48])
    j = interleave_idx(48, 1)
    coded = soft[j]
    return viterbi(coded), soft

def decode_lsig(rx):
    Z = rx.eq(0, pol=POLARITY[0])
    if Z is None: return None
    bits, soft = lsig_bits(Z, rx.erased)
    rate_bits = bits[0:4]; rcode = (rate_bits[0] << 3) | (rate_bits[1] << 2) | (rate_bits[2] << 1) | rate_bits[3]
    length = bits_lsb(bits[5:17])
    ok = (bits[:17].sum() % 2 == bits[17]) and not bits[18:24].any() and rcode in RATES and bits[4] == 0 and length > 0
    evm = float(np.mean([abs(abs(Z[k].real) - 1) for k in DATA_K48 if k in Z and k not in rx.erased]))
    return dict(ok=bool(ok), rate=RATES.get(rcode, (None,))[0], rcode=rcode, length=length, evm=round(evm, 2), Z=Z, soft=soft)

def _sig_soft(Z, keys, q=False, erased=()):
    return np.array([((-Z[k].imag if q else -Z[k].real) if (k in Z and k not in erased) else 0.0) for k in keys])

def decode_ht_sig(rx):
    soft = []
    for i in (1, 2):
        Z = rx.eq(i, pol=POLARITY[i])
        if Z is None: return None
        s = _sig_soft(Z, DATA_K48, q=True, erased=rx.erased)
        soft.append(s[interleave_idx(48, 1)])
    bits = viterbi(np.concatenate(soft))
    for flip in (False, True):
        b = 1 - bits if flip else bits
        b = np.asarray(b, int)
        if crc8_ht(b[:34]) == list(b[34:42]) and not b[42:48].any():
            return dict(ok=True, mcs=bits_lsb(b[0:7]), cbw=40 if b[7] else 20, length=bits_lsb(b[8:24]),
                        aggregation=bool(b[27]), stbc=bits_lsb(b[28:30]), ldpc=bool(b[30]), sgi=bool(b[31]))
    return dict(ok=False)

def decode_vht_sig_a(rx):
    """802.11ac VHT-SIG-A: symbol 1 BPSK, symbol 2 QBPSK (90° rotated), 48 bits, rate-1/2 BCC, CRC-8 as HT-SIG.
    Returns None when the second symbol isn't QBPSK (not a VHT packet)."""
    Z1, Z2 = rx.eq(1, pol=POLARITY[1]), rx.eq(2, pol=POLARITY[2])
    if Z1 is None or Z2 is None: return None
    keys = [k for k in DATA_K48 if k in Z2 and k not in rx.erased]
    e_i2 = np.mean([Z2[k].real ** 2 for k in keys]); e_q2 = np.mean([Z2[k].imag ** 2 for k in keys])
    e_i1 = np.mean([Z1[k].real ** 2 for k in keys]); e_q1 = np.mean([Z1[k].imag ** 2 for k in keys])
    if not (e_q2 > 2.5 * e_i2 and e_i1 > 2.5 * e_q1): return None
    soft = [_sig_soft(Z1, DATA_K48, q=False, erased=rx.erased)[interleave_idx(48, 1)],
            _sig_soft(Z2, DATA_K48, q=True, erased=rx.erased)[interleave_idx(48, 1)]]
    bits = viterbi(np.concatenate(soft))
    for flip in (False, True):
        b = np.asarray(1 - bits if flip else bits, int)
        if crc8_ht(b[:34]) == list(b[34:42]) and not b[42:48].any():
            gid = bits_lsb(b[4:10]); su = gid in (0, 63)
            return dict(ok=True, cbw={0: 20, 1: 40, 2: 80, 3: 160}[bits_lsb(b[0:2])], stbc=bool(b[3]), group_id=gid,
                        mu=not su, nsts=(bits_lsb(b[10:13]) + 1) if su else None, partial_aid=bits_lsb(b[13:22]) if su else None,
                        sgi=bool(b[24]), ldpc=bool(b[26]), mcs=bits_lsb(b[28:32]) if su else None, beamformed=bool(b[32]))
    return dict(ok=False)

def decode_he_sig_a(rx, lsig_Z):
    # channel at the 4 extra tones from L-SIG's known values (-1,-1,-1,+1 at -28,-27,27,28)
    F = rx.fft(rx.p + 128 + 16); F2 = rx.fft(rx.p + 128 + 16 + 80)
    extra = {}
    for k, v in zip((-28, -27, 27, 28), (-1, -1, -1, 1)):
        if k in rx.erased: continue
        # L-SIG's data tones are BPSK; the extra tones carry fixed values; RL-SIG repeats them
        extra[k] = (F[k % 64] + F2[k % 64]) / 2 / v
    soft = []
    for i in (2, 3):
        Z = rx.eq(i, pol=POLARITY[i - 1], extra=extra)
        if Z is None: return None
        # pilot phase was removed using 4 pilots; the extra tones had their own channel from L-SIG
        s = _sig_soft(Z, DATA_K52, erased=rx.erased)
        soft.append(s[interleave_idx(52, 1, ncol=13)])
    bits = np.asarray(viterbi(np.concatenate(soft)), int)
    a1, a2 = bits[:26], bits[26:52]
    full = list(a1) + list(a2[:16])
    crc = crc8_ht(full)
    ok = (crc[4:8] == list(a2[16:20]) or crc[0:4] == list(a2[16:20])) and not a2[20:26].any()
    if not ok: return dict(ok=False)
    return dict(ok=True, su=bool(a1[0]), uplink=bool(a1[2]), mcs=bits_lsb(a1[3:7]), dcm=bool(a1[7]), bss_color=bits_lsb(a1[8:14]),
                bw=[20, 40, 80, 160][bits_lsb(a1[19:21])], gi_ltf=bits_lsb(a1[21:23]), nsts=bits_lsb(a1[23:26]) + 1,
                ldpc=bool(a2[7]), crc_variant="lsb" if crc[4:8] == list(a2[16:20]) else "msb")

def classify_after_lsig(rx, lsig):
    """legacy / HT / HE from the symbol after L-SIG."""
    Z1 = rx.eq(1, pol=POLARITY[1])
    if Z1 is None: return "unknown", {}
    keys = [k for k in DATA_K48 if k in Z1 and k not in rx.erased]
    e_i = np.mean([Z1[k].real ** 2 for k in keys]); e_q = np.mean([Z1[k].imag ** 2 for k in keys])
    # RL-SIG: same BPSK values as L-SIG
    rl = np.mean([np.sign(Z1[k].real) == np.sign(lsig["Z"][k].real) for k in keys])
    if rl > 0.9 and lsig["length"] % 3 != 0: return "HE", {}
    if e_q > 2.5 * e_i: return "HT", {}
    return "legacy", {}

def descramble_ofdm(bits):
    """Data scrambler: the first 7 SERVICE bits are zero before scrambling, which gives the seed."""
    b = np.asarray(bits, np.int8)
    reg = [int(v) for v in b[6::-1]]                      # x7..x1 recovered from first 7 bits
    # Run the scrambler from that state: s_n = s_{n-7} ^ s_{n-4}
    s = list(b[:7].astype(int)); out = list(b[:7] ^ np.array(s, np.int8))
    for n in range(7, len(b)):
        sn = s[n - 7] ^ s[n - 4]; s.append(sn); out.append(int(b[n]) ^ sn)
    return np.array(out, np.int8)

def decode_legacy_data(rx, lsig, max_syms=None):
    rate, nbpsc, cr = RATES[lsig["rcode"]]
    ncbps = 48 * nbpsc; ndbps = int(ncbps * {"1/2": .5, "2/3": 2 / 3, "3/4": .75}[cr])
    nsym_total = int(np.ceil((16 + 8 * lsig["length"] + 6) / ndbps))
    avail = (len(rx.y) - (rx.p + 128 + 80 + 16)) // 80
    nsym = min(nsym_total, avail, max_syms or 10 ** 9)
    if nsym <= 0: return None
    jj = interleave_idx(ncbps, nbpsc)
    soft = []
    for i in range(nsym):
        Z = rx.eq(1 + i, pol=POLARITY[(1 + i) % 127])
        if Z is None: break
        sym = np.array([Z.get(k, 0) if k not in rx.erased else 0 for k in DATA_K48])
        s = demap(sym, nbpsc)
        if rx.erased:
            em = np.repeat([k in rx.erased for k in DATA_K48], nbpsc); s[em] = 0
        soft.append(s[jj])
    y = depuncture(np.concatenate(soft), cr)
    complete = nsym == nsym_total
    bits = viterbi(y, terminated=complete)
    nb = 16 + 8 * lsig["length"]
    bits = bits[:min(len(bits), nb)]
    d = descramble_ofdm(bits)
    if d[:7].any(): return dict(service_ok=False)
    psdu = bits_to_bytes(d[16:])
    return dict(service_ok=True, complete=complete, psdu=psdu, mac=parse_mac(psdu, complete and len(psdu) == lsig["length"]))

def decode_ofdm_capture(x, fs, f_offs=(0.0,), max_bursts=40):
    """Decode every OFDM packet start found in a capture. f_offs: channel centres (Hz from the LO) to try."""
    out = []
    for f_off in f_offs:
        y, erased = to20(x, fs, f_off)
        bursts, floor = find_bursts(y)
        for a, b in bursts[:max_bursts]:
            rx = ofdm_rx(y, a, b, frozenset(erased))
            if rx is None: continue
            ls = decode_lsig(rx)
            if not ls or not ls["ok"]: continue
            snr = 10 * np.log10(np.mean(np.abs(y[a:b]) ** 2) / floor)
            pk = dict(kind="ofdm", f_off_mhz=f_off / 1e6, at_us=round(a / 20, 1), dur_us=round((b - a) / 20, 1),
                      snr_db=round(float(snr), 1), l_rate=ls["rate"], l_len=ls["length"], evm=ls["evm"],
                      clipped=bool(np.max(np.abs(x)) >= 126.5))
            fmt, _ = classify_after_lsig(rx, ls)
            pk["format"] = fmt
            if fmt == "HT":
                h = decode_ht_sig(rx)
                if h and h.get("ok"): pk.update(ht={k: v for k, v in h.items() if k != "ok"})
                else: pk["format"] = "HT?"
            elif fmt == "HE":
                h = decode_he_sig_a(rx, ls["Z"])
                if h and h.get("ok"): pk.update(he={k: v for k, v in h.items() if k != "ok"})
                else: pk["format"] = "HE?"
            else:
                v = decode_vht_sig_a(rx)
                if v is not None:
                    if v.get("ok"): pk["format"] = "VHT"; pk.update(vht={k: x for k, x in v.items() if k != "ok"})
                    else: pk["format"] = "VHT?"
                else:
                    d = decode_legacy_data(rx, ls)
                    if d and d.get("service_ok") and d.get("mac"):
                        pk["mac"] = d["mac"]; pk["complete"] = d["complete"]
            out.append(pk)
    return out

# ----------------------------------------------------------------------------- DSSS / 802.11b
BARKER = np.array([1, -1, 1, 1, -1, 1, 1, 1, -1, -1, -1], float)

def _barker_template(fs):
    n = int(round(fs * 1e-6))
    t = (np.arange(n) + 0.5) / n * 11
    return BARKER[np.minimum(t.astype(int), 10)]

def crc16_plcp(bits):
    c = [1] * 16
    for b in bits:
        fb = int(b) ^ c[15]
        c = [fb] + c[:15]
        if fb: c[5] ^= 1; c[12] ^= 1
    return [1 - v for v in c[::-1]]

def descramble_b(bits):
    b = np.asarray(bits, np.int8); out = b.copy()
    out[7:] = b[7:] ^ b[3:-4] ^ b[:-7]
    return out

SFD_LONG = np.array([(0xF3A0 >> i) & 1 for i in range(16)], np.int8)
SFD_SHORT = np.array([(0x05CF >> i) & 1 for i in range(16)], np.int8)

def decode_dsss_capture(x, fs, f_off=0.0):
    """802.11b: Barker despread, DBPSK/DQPSK, descramble, PLCP header (CRC-16), then 1/2 Mbps PSDU."""
    n = np.arange(len(x))
    y = lowpass(x * np.exp(-2j * np.pi * f_off * n / fs), fs, min(fs, 22e6) * 0.95)
    tpl = _barker_template(fs); L = len(tpl)
    c = np.correlate(y, tpl, "valid")
    mag = np.abs(c)
    # pick the sampling phase with the strongest despread output, per region
    best = None; res = []
    phases = [np.mean(mag[p::L][:len(mag) // L - 1]) for p in range(L)]
    ph = int(np.argmax(phases))
    d = c[ph::L]
    if len(d) < 200: return res
    dm = np.abs(d)
    noise = np.percentile(dm, 25) + 1e-9
    # DBPSK bits over the whole capture, then descramble and search SFDs
    diff = d[1:] * np.conj(d[:-1])
    bits = (diff.real < 0).astype(np.int8)
    ds = descramble_b(bits)
    for sfd, kind in ((SFD_LONG, "long"), (SFD_SHORT, "short")):
        win = np.lib.stride_tricks.sliding_window_view(ds, 16)
        for i in np.flatnonzero((win == sfd).all(1)):
            if dm[max(0, i - 8):i + 16].mean() < 3 * noise: continue
            h0 = i + 16
            if kind == "long":
                if h0 + 48 > len(ds): continue
                hdr = ds[h0:h0 + 48]; ps = h0 + 48
            else:
                # short preamble: header at 2 Mbps DQPSK (24 symbols)
                if h0 + 24 + 1 > len(d) - 1: continue
                k0 = h0  # symbol index into diff
                dq = diff[k0:k0 + 24]
                ang = np.angle(dq)
                q = np.round(ang / (np.pi / 2)).astype(int) % 4
                m = {0: (0, 0), 1: (0, 1), 2: (1, 1), 3: (1, 0)}
                raw = np.array([v for s in q for v in m[s]], np.int8)
                # continue the descrambler across the rate change
                prev = bits[max(0, k0 - 7):k0]
                full = descramble_b(np.concatenate([prev, raw]))[len(prev):]
                hdr = full; ps = None
            if crc16_plcp(hdr[:32]) != list(hdr[32:48]): continue
            sig = bits_lsb(hdr[0:8]); length_us = bits_lsb(hdr[16:32])
            rate = {0x0A: 1, 0x14: 2, 0x37: 5.5, 0x6E: 11}.get(sig)
            if rate is None: continue
            pk = dict(kind="dsss", preamble=kind, rate=rate, length_us=length_us, at_us=round((ph + i * L) / fs * 1e6, 1),
                      snr_db=round(float(20 * np.log10(dm[i:i + 40].mean() / noise)), 1), f_off_mhz=f_off / 1e6)
            if rate == 1 and ps is not None:
                nb = length_us                      # 1 bit per microsecond
                pb = ds[ps:ps + nb]
                psdu = bits_to_bytes(pb)
                pk["mac"] = parse_mac(psdu, len(pb) == nb); pk["complete"] = len(pb) == nb
            res.append(pk)
    return res
