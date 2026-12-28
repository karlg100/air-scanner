"""A P25 and DMR transmitter for the tests: speech parameters -> IMBE frames -> frames on the air -> FM discriminator signal."""
import numpy as np
from digital import fec, imbe, imbe_tables as T, p25
from digital.symbols import BAUD, LEVEL, bits_of, raised_cosine


# ---- a small IMBE encoder: it sends what it's told to, it doesn't analyse sound ----
def imbe_frame(b0, amps, voiced, state):
    """Frame with fundamental b0, `amps(Hz)` as harmonic amplitudes and voicing per band. `state` keeps the decoder's prediction."""
    L = imbe.harmonics(b0); Y = imbe.Layout(L); w0 = 4 * np.pi / (b0 + 39.5); logs = state.get("logs", np.zeros(30))
    want = np.log2(np.maximum(amps(np.arange(1, L + 1) * w0 * 8000 / 2 / np.pi), 1e-3)); pred = Y.predict(logs)
    g = np.linalg.solve(Y.M, want - pred); q = np.zeros(L + 3, int); q[0] = b0
    q[1] = sum(int(voiced(k)) << (Y.K - 1 - k) for k in range(Y.K)); q[2] = int(np.argmin(np.abs(np.array(T.GAIN) - g[0])))
    hi = 2 ** Y.bits - 1; q[3:L + 2] = np.where(Y.bits > 0, np.clip(np.round(g[1:] / np.where(Y.step > 0, Y.step, 1) + 2.0 ** (Y.bits - 1) - 0.5), 0, hi), 0)
    got = np.r_[T.GAIN[q[2]], np.where(Y.bits > 0, Y.step * (q[3:L + 2] - 2.0 ** (Y.bits - 1) + 0.5), 0)]
    state["logs"] = Y.M @ got + pred
    return imbe.pack(Y.words([int(x) for x in q]))


def vowel(n, hz=140):
    """n frames of a steady 'ah' at about hz: formants near 700 and 1200 Hz."""
    b0 = int(round(2 * 8000 / hz - 39.5)); st = {}
    amps = lambda f: 40 + 900 * np.exp(-((f - 700) / 150) ** 2) + 500 * np.exp(-((f - 1200) / 150) ** 2)
    return [imbe_frame(b0, amps, lambda k: True, st) for _ in range(n)], 16000 / (b0 + 39.5)


# ---- P25 ----
def _sym(bits): b = np.asarray(bits, int).reshape(-1, 2); return LEVEL[b[:, 0] * 2 + b[:, 1]]


def p25_unit(nac, duid, body):
    """Sync, identifier and body with status symbols, padded to a whole number of 36 symbols -> levels."""
    b = fec.to_bits(int(p25.SYNC["any"], 16), 48) + fec.to_bits(fec.nid_encode(nac, duid), 64) + [int(x) for x in body]
    d = list(_sym(b)); d += [1.0] * (-len(d) % 35); out = []
    for i in range(0, len(d), 35): out += d[i:i + 35] + [-1.0]
    return out


def _hex(data): b = [x for v in data for x in fec.to_bits(v, 8)]; return [fec.to_int(b[i:i + 6]) for i in range(0, len(b), 6)]


def p25_ldu(nac, first, extra, voice):
    b = np.zeros(1568, int); par = 12 if first else 8
    for p, f in zip(p25.VOICE, voice): b[2 * p:2 * p + 144] = f
    for i, h in enumerate(fec.GF64.encode(_hex(extra), par)):
        p = 2 * (p25.EXTRA[i // 4] + 5 * (i % 4)); b[p:p + 10] = fec.to_bits(fec.P25_10.encode(h), 10)
    return p25_unit(nac, 5 if first else 10, b)


def p25_header(nac, tg, alg=0x80, key=0):
    x = bytes(9) + bytes([0, alg, key >> 8, key & 255, tg >> 8, tg & 255])
    return p25_unit(nac, 0, [b for h in fec.GF64.encode(_hex(x), 16) for b in fec.to_bits(fec.GOLAY24.encode(h), 18)] + [0] * 10)


def p25_call(nac, tg, unit, voice, alg=0x80, header=True):
    lc = bytes([0, 0, 0, 0, tg >> 8, tg & 255]) + unit.to_bytes(3, "big"); es = bytes(9) + bytes([alg, 0, 0])
    if alg != 0x80: es = bytes(range(1, 10)) + bytes([alg, 0x12, 0x34])
    out = p25_header(nac, tg, alg) if header else []
    for i in range(0, len(voice) - 8, 9): out += p25_ldu(nac, i % 18 == 0, lc if i % 18 == 0 else es, voice[i:i + 9])
    return out + p25_unit(nac, 3, []) * 2


def p25_control(nac, msgs):
    """Control channel messages: [(opcode, 8 bytes as an int)], up to three."""
    b = []
    for k, (op, a) in enumerate(msgs):
        m = bytes([op | (0x80 if k == len(msgs) - 1 else 0), 0]) + a.to_bytes(8, "big"); m += fec.crc16(m).to_bytes(2, "big")
        lv = np.array(fec.trellis_encode(m)); b += [int(x) for x in bits_of(np.where(lv > 0, np.where(lv > 2, 1, 0), np.where(lv < -2, 3, 2)))]
    return p25_unit(nac, 7, b)


# ---- DMR, from a repeater: one slot talks, the other idles ----
def _cach(slot): w = fec.DMR_7.encode((slot - 1) << 2); b = [0] * 24; [b.__setitem__(p, x) for p, x in zip((0, 4, 8, 12, 14, 18, 22), fec.to_bits(w, 7))]; return b


def dmr_burst(slot, sync, info=None, kind=None, cc=1, mid=None, rng=np.random.default_rng(1)):
    from digital import dmr
    if info is None: a = [int(x) for x in rng.integers(0, 2, 216)]; mid = mid or fec.to_bits(int(dmr.SYNC[sync], 16), 48); b = a[:108] + mid + a[108:]
    else:
        x = fec.bptc_encode([v for y in info for v in fec.to_bits(y, 8)]); s = fec.to_bits(fec.GOLAY24.encode(cc << 4 | kind), 20)
        b = x[:98] + s[:10] + fec.to_bits(int(dmr.SYNC[sync], 16), 48) + s[10:] + x[98:]
    return list(_sym(_cach(slot) + b))


def dmr_lc(tg, unit, enc=False, private=False): return bytes([3 if private else 0, 0, 0x40 if enc else 0]) + tg.to_bytes(3, "big") + unit.to_bytes(3, "big")


def dmr_full(lc, mask): r = fec.GF256.encode(list(lc), 3); return bytes(r[:9]) + bytes(v ^ mask for v in r[9:])


def dmr_call(tg, unit, frames=4, cc=1, slot=1, enc=False, header=True, private=False):
    lc = dmr_lc(tg, unit, enc, private); idle = dmr_burst(3 - slot, "base data", bytes(12), 9, cc); out = []
    e = fec.emb_lc_encode(lc); start = [1, 3, 3, 2]
    put = lambda b: out.extend(b + idle if slot == 1 else idle + b)
    if header: put(dmr_burst(slot, "base data", dmr_full(lc, 0x96), 1, cc))
    for _ in range(frames):
        put(dmr_burst(slot, "base voice"))
        for k in range(5):
            w = fec.to_bits(fec.QR16.encode(cc << 3 | (start[k] if k < 4 else 0)), 16); put(dmr_burst(slot, None, mid=w[:8] + (e[32 * k:32 * k + 32] if k < 4 else [0] * 32) + w[8:]))
    put(dmr_burst(slot, "base data", dmr_full(lc, 0x99), 2, cc))
    return out


# ---- on the air ----
def modulate(levels, fs, kind="p25", dev=None):
    """Symbol levels -> FM deviation in Hz at fs."""
    n = int(len(levels) * fs / BAUD) + int(0.004 * fs); N = 4096; os = 32; f = np.fft.rfftfreq(N, 1 / (BAUD * os))
    H = raised_cosine(f) / np.maximum(np.sinc(f / BAUD), 0.1) if kind == "p25" else np.sqrt(raised_cosine(f))
    pulse = np.roll(np.fft.irfft(H, N), N // 2) * os                       # one symbol's shape, 32 points to a symbol
    t = np.arange(n) * BAUD / fs - 2; k0 = np.floor(t).astype(int); lv = np.r_[levels, 0.0]; y = np.zeros(n)
    for j in range(-15, 17):                                               # its neighbours reach this far
        k = k0 + j; ok = (k >= 0) & (k < len(levels)); y[ok] += lv[k[ok]] * np.interp((t[ok] - k[ok]) * os + N // 2, np.arange(N), pulse)
    return y * (dev or (600 if kind == "p25" else 648))
