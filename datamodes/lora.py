"""LoRa packets: Meshtastic meshes and LoRaWAN sensors in the 915 MHz band (chirp spread spectrum).

The radio layer isn't documented by its maker; this follows the published reverse engineering (Robyns et al. 2018, Tapparel
et al. 2020). The contents are normally encrypted, and stay so here: reported are the network, the node numbers, hops, sizes and
how strong the link is, which every packet carries in the open. Only packets whose header checksum and CRC are right count."""
import numpy as np
from . import dsp

RANGES = [(902.0, 928.0)]
OS = 4                                                          # samples per chip, for the timing
# Meshtastic's US default channel for each of its speeds: (MHz, spreading factor, bandwidth, name)
MESH = [(906.875, 11, 250e3, "LongFast"), (908.75, 11, 125e3, "LongModerate"), (913.125, 9, 250e3, "MediumFast"), (914.875, 10, 250e3, "MediumSlow"),
        (918.875, 7, 250e3, "ShortFast"), (920.625, 8, 250e3, "ShortSlow")]
WAN_UP = [(round(902.3 + 0.2 * k, 1), 125e3) for k in range(64)]              # LoRaWAN US915 sensors, SF7-10
WAN_DOWN = [(round(923.3 + 0.6 * k, 1), 500e3) for k in range(8)]              # and what the gateways answer, SF7-12
SYNC = {0x2B: "Meshtastic", 0x34: "LoRaWAN", 0x12: "private LoRa network"}

_WHITE = []
_w = 0xFF
for _ in range(255):
    _WHITE.append(_w); _w = (_w << 1 | (_w >> 7 ^ _w >> 5 ^ _w >> 4 ^ _w >> 3) & 1) & 0xFF


def chirp(n, os=1):
    """One rising chirp of n chips, `os` samples each."""
    t = np.arange(n * os) / os
    return np.exp(1j * np.pi * (t * t / n - t)).astype(np.complex64)


def _centred(b, n):
    return (b + n / 2) % n - n / 2


def _peak(z, n):
    """Strongest bin of a dechirped symbol, to a fraction of a bin. -> (bin, how far it stands out)"""
    p = np.abs(np.fft.fft(z, 4 * n)); k = int(np.argmax(p))
    a, b, c = p[k - 1], p[k], p[(k + 1) % (4 * n)]; d = a - 2 * b + c
    return (k + (0.5 * (a - c) / d if d else 0)) / 4, float(b * b / max(np.mean(p * p), 1e-20))


def packets(y, sf, fc_hz, bw):
    """LoRa packets of one spreading factor in a channel sampled at OS x bw. -> [dict(start, sync, payload, crc_ok, cr, snr_db)]"""
    n = 1 << sf; m = n * OS; up, down = np.conj(chirp(n)), chirp(n); W = len(y) // m
    if W < 13: return []
    z = y[:W * m:OS].reshape(W, n) * up                                    # every window dechirped: a preamble gives the same bin again and again
    P = np.abs(np.fft.fft(z, axis=1)) ** 2; b = P.argmax(1); q = P.max(1) / np.maximum(P.mean(1), 1e-20)
    need = 14 + np.log(n); near = np.abs(_centred(b[1:] - b[:-1], n)) <= 1; good = (q[1:] > need) & (q[:-1] > need) & near
    out, i = [], 0
    while i < len(good):
        if not good[i]: i += 1; continue
        j = i
        while j < len(good) and good[j]: j += 1
        if j - i >= 4:
            r = _packet(y, i, j, sf, n, m, up, down, fc_hz, bw)
            if r: out.append(r); j = max(j, int(r["end"] // m))
        i = j + 1
    return out


def _packet(y, i, j, sf, n, m, up, down, fc_hz, bw):
    u = float(np.median([_centred(_peak(y[k * m:(k + 1) * m:OS] * up, n)[0], n) for k in range(i + 1, j)]) if j - i > 1 else 0)
    best = None                                                 # the falling chirps that end the preamble
    for k2 in range(2 * j, 2 * j + 12):
        s = y[k2 * m // 2:k2 * m // 2 + m:OS]
        if len(s) < n: break
        d, q = _peak(s * down, n)
        if best is None or q > best[1]: best = (_centred(d, n), q, k2 * m // 2)
    if not best or best[1] < 20: return None
    d, _, at = best
    if (at // (m // 2)) % 2: u = _centred(u - n / 2, n)                          # that window was half a symbol later than the preamble's
    cfo = _centred(u + d, n) / 2; tau = _centred(d - cfo, n)                     # u = cfo - tau, d = cfo + tau, in bins and chips
    drift = cfo * bw / n / fc_hz                                      # one crystal sets the carrier and the chip rate
    start = at + tau * OS
    t = np.arange(len(y))
    seg0 = max(0, int(start) - 6 * m)

    def symbol(at_, ref=up):
        a = int(round(at_)); s = y[a:a + m:OS] if a >= 0 else y[:0]
        if len(s) < n: return None
        s = s * np.exp(-2j * np.pi * cfo * (t[a:a + m:OS] - seg0) / m) * ref
        p = np.abs(np.fft.fft(s)); k = int(p.argmax()); return k, float(p[k] ** 2), float((p ** 2).sum() - p[k] ** 2)
    for s0 in (start, start - m, start + m, start - 2 * m):                    # s0: where the first falling chirp begins
        a, b, c = symbol(s0 - 3 * m), symbol(s0 - 2 * m), symbol(s0 - m)
        if not (a and b and c) or min(a[0], n - a[0]) > 1: continue
        hi, lo = round(b[0] / 8), round(c[0] / 8)
        if 0 < hi < 16 and 0 < lo < 16 and abs(b[0] - 8 * hi) <= 1 and abs(c[0] - 8 * lo) <= 1: break
    else: return None
    # now that the symbols are lined up, measure both offsets again on whole ones
    fine = lambda at_, ref: _centred(_peak(y[int(round(at_)):int(round(at_)) + m:OS] * ref, n)[0], n)
    ups = [fine(s0 - k * m, up) for k in range(4, min(j - i + 4, 9)) if s0 - k * m >= 0]; downs = [fine(s0 + k * m, down) for k in (0, 1) if s0 + (k + 1) * m <= len(y)]
    if ups and downs:
        u2, d2 = float(np.median(ups)), float(np.mean(downs)); c2, t2 = (u2 + d2) / 2, (d2 - u2) / 2
        if abs(c2 - cfo) < 1.5 and abs(t2) < 1.5: cfo = c2; s0 += t2 * OS; drift = cfo * bw / n / fc_hz
    a = symbol(s0 - 4 * m) or a
    data = lambda k: symbol(s0 + (2.25 + k) * m * (1 - drift))
    snr = 10 * np.log10(max(a[1] / max(a[2], 1e-20), 1e-6))                         # signal over the noise in the channel
    ldro = n / bw > 16e-3; S = []

    def value(k, reduced):
        r = data(k)
        if r is None: return None
        return round((r[0] - 1) / 4) % (n // 4) if reduced else (r[0] - 1) % n
    for k in range(8):
        v = value(k, True)
        if v is None: return None
        S.append(v)
    nib = _block(S, sf - 2, 4); h = nib[:5]; length = h[0] << 4 | h[1]; cr = h[2] >> 1; crc = h[2] & 1
    if not 1 <= cr <= 4 or length < 1 or (h[3] & 1) << 4 | h[4] != _check(h): return None
    nib = nib[5:]; k = 8; sfa = sf - 2 if ldro else sf
    while len(nib) < 2 * (length + 2 * crc):
        S = [value(k + e, ldro) for e in range(4 + cr)]
        if None in S: return None
        nib += _block(S, sfa, cr); k += 4 + cr
    raw = bytes(nib[2 * e] | nib[2 * e + 1] << 4 for e in range(length + 2 * crc)); pay = bytes(v ^ _WHITE[e] for e, v in enumerate(raw[:length]))
    ok = bool(crc) and length >= 2 and raw[length] | raw[length + 1] << 8 == crc16(pay)
    return dict(start=s0 - (j - i + 2) * m, end=s0 + (2.25 + k) * m, sync=hi << 4 | lo, payload=pay, crc_ok=ok, cr=cr, sf=sf, snr_db=round(float(snr), 1), offset_hz=round(cfo * bw / n))


def _block(sym, sfa, cr):
    """One interleaved block of 4 + cr symbols -> sfa nibbles, single wrong bits repaired where the code can."""
    w = 4 + cr; g = [v ^ v >> 1 for v in sym]; B = [[0] * w for _ in range(sfa)]
    for i in range(w):
        for j in range(sfa): B[(i - j - 1) % sfa][i] = g[i] >> (sfa - 1 - j) & 1
    out = []
    for c in B:
        if cr >= 3:
            s = (c[0] ^ c[1] ^ c[2] ^ c[4]) | (c[1] ^ c[2] ^ c[3] ^ c[5]) << 1 | (c[0] ^ c[1] ^ c[3] ^ c[6]) << 2
            if not (cr == 4 and sum(c) % 2 == 0) and s in (5, 7, 3, 6): c[{5: 0, 7: 1, 3: 2, 6: 3}[s]] ^= 1
        out.append(c[0] | c[1] << 1 | c[2] << 2 | c[3] << 3)
    return out


def _check(h):
    """The header's 5-bit checksum over its first three nibbles."""
    b = lambda v, *k: sum(v >> e for e in k) & 1
    a, c, d = h[0], h[1], h[2]
    return b(a, 0, 1, 2, 3) << 4 | (b(a, 3) ^ b(c, 1, 2, 3) ^ b(d, 0)) << 3 | (b(a, 2) ^ b(c, 0, 3) ^ b(d, 1, 3)) << 2 | \
        (b(a, 1) ^ b(c, 0, 2) ^ b(d, 0, 1, 2)) << 1 | (b(a, 0) ^ b(c, 1) ^ b(d, 0, 1, 2, 3))


def crc16(p):
    c = 0
    for v in p[:-2]:
        c ^= v << 8
        for _ in range(8): c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
    return c ^ p[-1] ^ p[-2] << 8


def channels(fc_mhz, fs):
    """What to try in this capture: [(MHz, bandwidth, spreading factors)]"""
    inside = lambda f, bw: abs(f - fc_mhz) * 1e6 + 0.6 * bw < fs / 2; out = {}
    for f, sf, bw, _ in MESH:
        if inside(f, bw): out.setdefault((f, bw), set()).add(sf)
    for f, bw in WAN_UP:
        if inside(f, bw): out.setdefault((f, bw), set()).update((7, 8, 9, 10))
    for f, bw in WAN_DOWN:
        if inside(f, bw): out.setdefault((f, bw), set()).update((7, 8, 9, 10, 11, 12))
    return [(f, bw, sorted(s)) for (f, bw), s in out.items()]


def decode(x, fs, fc_mhz, want=None):
    want = want or channels(fc_mhz, fs)
    if not want: return []
    C = dsp.Channeliser(x, fs); out = []
    for f, bw, sfs in want:
        y, fo = C.channel((f - fc_mhz) * 1e6, bw * 1.1, OS * bw)
        if abs(fo / (OS * bw) - 1) > 1e-6: continue
        for sf in sfs:
            for p in packets(y, sf, f * 1e6, bw):
                if p["crc_ok"]: out.append(dict(describe(p, bw), freq=f, t=round(max(0.0, float(p["start"]) / fo), 3)))
    return out


def describe(p, bw):
    """What the packet says in the open."""
    b, net = p["payload"], SYNC.get(p["sync"], "LoRa"); le = lambda a, n: int.from_bytes(b[a:a + n], "little")
    out = dict(model=net, id="", spreading=p["sf"], bandwidth_khz=round(bw / 1e3), size=len(b), snr=p["snr_db"], sync=f"0x{p['sync']:02x}")
    if net == "Meshtastic" and len(b) >= 16:
        to, src, fl = le(0, 4), le(4, 4), b[12]; left, first = fl & 7, fl >> 5
        out.update(id=f"!{src:08x}", to="everyone" if to == 0xFFFFFFFF else f"!{to:08x}", packet=f"{le(8, 4):08x}", hops_left=left, channel_hash=b[13], through_internet=bool(fl & 16))
        if first >= left and first: out["hops"] = first - left
        s = f"to {out['to']}" + ("" if not first else ", heard directly" if first == left else f", after {first - left} hop{'s' if first - left > 1 else ''}")
    elif net == "LoRaWAN" and b:
        t = b[0] >> 5
        if t in (2, 3, 4, 5) and len(b) >= 12:
            out.update(id=f"{le(1, 4):08x}", type=("sensor message", "gateway message")[t % 2], counter=le(6, 2)); s = f"{out['type']} number {out['counter']}"
        elif t == 0 and len(b) == 23: out.update(id="".join(f"{v:02x}" for v in b[16:8:-1]), type="join request"); s = "a sensor asking to join its network"
        else: out["type"] = "join answer" if t == 1 else "other"; s = out["type"]
    else: s = "a packet"
    out["summary"] = f"{s}, {len(b)} bytes, SF{p['sf']} at {bw / 1e3:.0f} kHz, {p['snr_db']:.0f} dB SNR"
    return out
