"""Bluetooth and 802.15.4 (Zigbee, Thread) read from raw samples of the 2.4 GHz band.

The Pi's Bluetooth chip only reports adverts, and only their address, contents and level. From the samples themselves come
also: who asks whom for more (scan requests), who connects to whom, connections already running, classic Bluetooth, extended
adverts, the channel, the exact time between adverts and how far off frequency a device's crystal is. Together with 802.15.4
frames this is what nearby.py merges with the chip's own list.

  scan(stretches, fs, fc)    -> dict(ble=[...], links=[...], classic=[...], z154=[...])     packets, each checksum-verified
  summarise(found, seconds)  -> one entry per device, connection or network member
  Window rotation: next_window(i)

Only who, when, how strong and how often is kept: the contents of connections and of 802.15.4 frames are neither decrypted nor stored.

A stretch is (first sample number, complex samples), as recordings without gaps deliver them (iqrec.py).
"""
import numpy as np
import phy154

SPS = 4                                  # samples per 1 us symbol after channelising
RATE = SPS * 1e6
ADV_AA = 0x8E89BED6
ADV_FREQ = {2402: 37, 2426: 38, 2480: 39}
BURST_X = 6.0                            # a burst is this far over the noise (power)
GIAC, LIAC = 0x9E8B33, 0x9E8B00          # classic Bluetooth "who's there?", general and limited
MAX_BURSTS = 60000
WIDE_X = 2.5                             # a 1 MHz packet is at least this far (power) over the middle one of the channels heard with it; Wi-Fi isn't

# 8 MHz each: the three advertising channels turn and turn about, then the rest of the 802.15.4 channels and the hops between
WINDOWS_ADV = (2403, 2428, 2478)         # 37 + ch 11 | 38 + ch 15, 16 | 39 + ch 25, 26
WINDOWS_REST = (2413, 2418, 2438, 2448, 2458, 2468)
PDU = {0: "ADV_IND", 1: "ADV_DIRECT_IND", 2: "ADV_NONCONN_IND", 3: "SCAN_REQ", 4: "SCAN_RSP", 5: "CONNECT_IND", 6: "ADV_SCAN_IND", 7: "ADV_EXT_IND"}


def next_window(i):
    """The i-th window to record: 37, 38, 39, then one of the others."""
    return WINDOWS_ADV[i % 4] if i % 4 < 3 else WINDOWS_REST[i // 4 % len(WINDOWS_REST)]


# ---------------- bits ----------------
def channel_index(mhz):
    """BLE channel index (0-39) of a frequency, or None where BLE has no channel."""
    if mhz in ADV_FREQ: return ADV_FREQ[mhz]
    if mhz % 2 or not 2404 <= mhz <= 2478: return None
    return (mhz - 2404) // 2 if mhz < 2426 else (mhz - 2406) // 2


_WHITE = {}
def whitening(ch, n=2200):
    if ch not in _WHITE:
        reg = [1] + [(ch >> (5 - i)) & 1 for i in range(6)]; out = np.empty(n, np.uint8)
        for i in range(n):
            o = out[i] = reg[6]; reg = [o, reg[0], reg[1], reg[2], reg[3] ^ o, reg[4], reg[5]]
        _WHITE[ch] = out
    return _WHITE[ch]


CRC_POLY = 0xDA6000
def crc_step(state, data):
    for b in data:
        for i in range(8):
            f = (state ^ (b >> i)) & 1; state = (state >> 1) ^ (CRC_POLY if f else 0)
    return state


def crc_back(state, data):
    """The state a CRC began with, from the one it ended with: a connection's CRCInit, out of any one of its packets."""
    for b in reversed(data):
        for i in range(7, -1, -1):
            f = state >> 23; state = (((state ^ (CRC_POLY if f else 0)) << 1) | (f ^ (b >> i & 1))) & 0xFFFFFF
    return state


def rev24(v): return int(f"{v:024b}"[::-1], 2)
ADV_CRC = rev24(0x555555)


def bits_of(v, n): return np.array([(v >> i) & 1 for i in range(n)], np.uint8)
def value(bits): return int("".join(map(str, bits[::-1])), 2)
def to_bytes(bits): return np.packbits(np.asarray(bits, np.uint8), bitorder="little").tobytes()
def addr(b): return ":".join(f"{v:02X}" for v in reversed(b))


_PN = 0x83848D96BBCC54FC
_BCH = int("260534236651", 8)            # generator of the (64,30) code, degree 34
def syncword(lap):
    """The 64 bits a classic Bluetooth packet begins with, for the lower address part of the device that leads the network; bit 0 is sent first."""
    info = lap | ((0b010011 if lap >> 23 else 0b101100) << 24)
    d = (info ^ (_PN >> 34)); r = d << 34
    for i in range(63, 33, -1):          # systematic: the remainder goes in the first 34 bits
        if r >> i & 1: r ^= _BCH << (i - 34)
    return ((d << 34) | r) ^ _PN


def plausible_aa(aa):
    """The rules a connection's access address has to keep (Core spec, vol 6 part B 2.1.2)."""
    b = f"{aa:032b}"
    if "0" * 7 in b or "1" * 7 in b or bin(aa ^ ADV_AA).count("1") <= 1: return False
    if len({aa >> k & 255 for k in (0, 8, 16, 24)}) == 1: return False
    t = [b[i] != b[i + 1] for i in range(31)]
    return sum(t) <= 24 and sum(t[:5]) >= 2


# ---------------- channels ----------------
class Channels:
    """1 MHz channels of one stretch at 4 samples a symbol, through a single FFT."""
    def __init__(self, x, fs):
        self.fs, self.n = fs, len(x); self.k = int(round(fs / RATE))
        if abs(self.k * RATE - fs) > 1: raise ValueError("the sample rate has to be a multiple of 4 MS/s")
        self.N = _good(len(x), self.k); self.X = np.fft.fft(x, self.N).astype(np.complex64)
        self.M = self.N // self.k; f = np.fft.fftfreq(self.M, 1 / RATE)
        W = np.clip((1.5e6 - np.abs(f)) / 0.3e6, 0, 1).astype(np.float32)
        H1 = np.clip((0.82e6 - np.abs(f)) / 0.3e6, 0, 1).astype(np.float32)
        ix = np.round(f * self.N / fs).astype(np.int64); self.sel = [(k, ix[k], H[k]) for H in (H1, W) for k in [np.flatnonzero(H)]]

    def get(self, off_hz, wide=False):
        s = int(round(off_hz * self.N / self.fs)); Y = np.zeros(self.M, np.complex64); keep, idx, H = self.sel[wide]
        Y[keep] = self.X[(idx + s) % self.N] * H
        y = np.fft.ifft(Y)[:self.n // self.k] / self.k
        return y * np.exp(-2j * np.pi * (off_hz - s * self.fs / self.N) / RATE * np.arange(len(y)))


def _good(n, k):
    """A length an FFT is quick at, a multiple of k and 4."""
    n = max(n, 256); best = None
    for m in (1, 3, 5, 9, 15):
        v = m * k * 4
        while v < n: v *= 2
        best = v if best is None else min(best, v)
    return best


def _bursts(p, thr):
    on = np.zeros(len(p) + 2, bool); on[1:-1] = p > thr; e = np.flatnonzero(on[1:] != on[:-1]); a, b = e[::2], e[1::2]
    if not len(a): return []
    join = a[1:] - b[:-1] < 3 * SPS
    a = a[np.r_[True, ~join]]; b = b[np.r_[~join, True]]
    return [(int(i), int(j)) for i, j in zip(a, b) if j - i >= 60 * SPS]


def noise_of(ref, fs, fc, chans):
    """Noise power in each channel from a recording that kept its silence."""
    C = Channels(ref, fs); return {f: float(np.percentile(_smooth(np.abs(C.get((f - fc) * 1e6)) ** 2), 25)) * 1.25 for f in chans}


def _smooth(p):
    c = np.zeros(len(p) + 1); np.cumsum(p, out=c[1:]); out = np.empty(len(p)); out[:-SPS + 1] = (c[SPS:] - c[:-SPS]) / SPS; out[-SPS + 1:] = out[-SPS]
    return out


# ---------------- packets ----------------
_K = 4 * np.arange(72)
_ADV = bits_of(ADV_AA, 32)


def _look(d, a, b, known):
    """Which packet a burst may be, from its first 72 symbols: [(what, who, start, threshold)], what being "aa" (a known access
    address), "lap" (classic) or "aa?" (what could be an unknown connection's: the preamble looks the same a symbol later, so there can be several)."""
    o = np.arange(max(0, a - 6 * SPS), min(a + 10 * SPS, len(d) - _K[-1]))
    if not len(o): return []
    v = d[o[:, None] + _K]; m = v[:, :40]
    mid = m.mean(1, keepdims=True); hi = m > mid; nh = hi.sum(1); ok = (nh > 6) & (nh < 34)
    dc = ((m * hi).sum(1) / np.maximum(nh, 1) + (m * ~hi).sum(1) / np.maximum(40 - nh, 1)) / 2
    B = (v > dc[:, None]).astype(np.uint8); eye = np.abs(m - dc[:, None]).min(1) + 0.3 * np.abs(m - dc[:, None]).mean(1)
    def best(sel): i = np.flatnonzero(sel); return int(i[np.argmax(eye[i])]) if len(i) else None
    for aa, bits in known.items():
        i = best(ok & ((B[:, 8:40] != bits).sum(1) <= (1 if aa != ADV_AA else 2)))
        if i is not None: return [("aa", aa, int(o[i]), float(dc[i]))]
    # classic: 4 symbols of preamble, 34 of parity, 24 of LAP, 6 of Barker code
    bk = B[:, 62:68]; ba = (bk == [0, 0, 1, 1, 0, 1]).all(1) & (B[:, 61] == 0) | (bk == [1, 1, 0, 0, 1, 0]).all(1) & (B[:, 61] == 1)
    hit = [(int((bits_of(syncword(value(B[i, 38:62])), 64) != B[i, 4:68]).sum()), -eye[i], i) for i in np.flatnonzero(ba)]
    if hit and min(hit)[0] <= 1: i = min(hit)[2]; return [("lap", value(B[i, 38:62]), int(o[i]), float(dc[i]))]
    # a connection nobody saw begin: preamble, then an address that keeps the rules
    alt = (B[:, :8] == (B[:, 8:9] ^ (np.arange(8) & 1))).all(1); out = {}
    for i in sorted(np.flatnonzero(ok & alt), key=lambda i: eye[i]): out[value(B[i, 8:40])] = i
    return [("aa?", aa, int(o[i]), float(dc[i])) for aa, i in out.items() if plausible_aa(aa)]


def _pdu(d, s, dc, ch, room, max_len):
    """(PDU, CRC as received) of a packet that starts at sample s: header, length, contents; None if it doesn't fit."""
    p = s + 40 * SPS
    if p + 16 * SPS > len(d): return None
    W = whitening(ch); h = to_bytes((d[p:p + 16 * SPS:SPS] > dc).astype(np.uint8) ^ W[:16]); n = h[1]
    total = 16 + 8 * n + 24
    if n > max_len or p + total * SPS > len(d) + SPS or 40 + total > room + 10: return None
    b = (d[p:p + total * SPS:SPS] > dc).astype(np.uint8)
    if len(b) < total: return None
    b ^= W[:total]
    return to_bytes(b[:-24]), value(b[-24:])


def parse_adv(pdu):
    """The fields of an advertising PDU that say who is talking to whom."""
    t, n, b = pdu[0] & 15, pdu[1], pdu[2:]; r = dict(pdu=PDU.get(t, f"type {t}"), random=bool(pdu[0] & 64))
    if t in (0, 2, 4, 6) and n >= 6: r.update(addr=addr(b[:6]), data=b[6:].hex())
    elif t == 1 and n == 12: r.update(addr=addr(b[:6]), to=addr(b[6:12]))
    elif t == 3 and n == 12: r.update(addr=addr(b[6:12]), by=addr(b[:6]), random=bool(pdu[0] & 128), by_random=bool(pdu[0] & 64))
    elif t == 5 and n == 34:
        L = b[12:]
        r.update(addr=addr(b[6:12]), by=addr(b[:6]), random=bool(pdu[0] & 128), by_random=bool(pdu[0] & 64), aa=int.from_bytes(L[:4], "little"), crc_init=rev24(int.from_bytes(L[4:7], "little")),
                 interval_ms=int.from_bytes(L[10:12], "little") * 1.25, latency=int.from_bytes(L[12:14], "little"), timeout_ms=int.from_bytes(L[14:16], "little") * 10, hop=L[21] & 31)
    elif t == 7 and n >= 1:
        k = b[0] & 63; r["mode"] = ("", "connectable", "scannable", "")[b[0] >> 6]
        if k >= 1 and len(b) >= 1 + k:
            fl, i = b[1], 2
            if fl & 1: r["addr"] = addr(b[i:i + 6]); i += 6
            if fl & 2: r["to"] = addr(b[i:i + 6]); i += 6
            if fl & 4: i += 1
            if fl & 8 and i + 2 <= 1 + k: v = int.from_bytes(b[i:i + 2], "little"); r.update(did=v & 4095, sid=v >> 12); i += 2
            if fl & 16 and i + 3 <= 1 + k: r.update(aux_ch=b[i] & 63, aux_phy=("1M", "2M", "coded")[min(b[i + 2] >> 5, 2)])
    else: return None
    return r


def scan(stretches, fs, fc, noise=None, known=None, z154=True):
    """Every Bluetooth packet and 802.15.4 frame in the stretches (centre fc MHz). noise: noise_of(), else each stretch's own quiet part.
    known: {access address: CRCInit} of connections heard before."""
    half = fs / 2e6; freqs = [f for f in range(2402, 2481) if abs(f - fc) <= half - 0.6]
    aas = {ADV_AA: _ADV, **{a: bits_of(a, 32) for a in known or {}}}; init = dict(known or {})
    ble, links, classic, maybe, z = [], [], [], [], []; nb = 0
    for at, x in stretches:
        if len(x) < 64 * fs / 1e6: continue
        C = Channels(x, fs); us0 = at / fs * 1e6; Y = [C.get((f - fc) * 1e6) for f in freqs]; P = [_smooth(np.abs(y) ** 2) for y in Y]; quiet = {}
        T = np.zeros((len(P), len(P[0]) + 1)); np.cumsum(P, axis=1, out=T[:, 1:])     # power up to each sample, to compare the channels during a burst
        for c, f in enumerate(freqs):
            y, p = Y[c], P[c]; fl = quiet[f] = (noise or {}).get(f) or 1.25 * float(np.percentile(p, 25)) + 1e-9
            B = _bursts(p, fl * BURST_X); d = None; ch = channel_index(f)
            for a, b in B:
                nb += 1
                if nb > MAX_BURSTS: break
                w = T[:, min(b, a + 80 * SPS)] - T[:, a]
                if w[max(0, c - 1):c + 2].max() > 4 * w[c] or len(freqs) >= 5 and w[c] < WIDE_X * np.median(w): continue   # a neighbour's packet, or Wi-Fi
                if d is None: d = np.zeros(len(y), np.float32); d[:-SPS] = np.angle(y[SPS:] * np.conj(y[:-SPS]))
                for what, who, s, dc in _look(d, a, b, aas if ch is not None else {}):
                    room = (b - s) / SPS; lv = float(np.mean(p[s:s + 60 * SPS]))
                    e = dict(t_us=us0 + s / SPS, mhz=f, snr_db=round(10 * float(np.log10(lv / fl)), 1), off_khz=round(dc / (2 * np.pi) * 1e3, 1), us=round(room, 1))
                    if what == "lap": classic.append(dict(e, lap=who)); continue
                    q = _pdu(d, s, dc, ch, room, 255 if who != ADV_AA else 37) if ch is not None else None
                    if not q: continue
                    pdu, crc = q
                    if who == ADV_AA:
                        m = parse_adv(pdu) if ch >= 37 and crc_step(ADV_CRC, pdu) == crc else None
                        if not m: continue
                        ble.append(dict(e, ch=ch, **m))
                        if "aa" in m: aas[m["aa"]] = bits_of(m["aa"], 32); init[m["aa"]] = m["crc_init"]
                    elif ch < 37:
                        c0 = crc_back(crc, pdu); k = dict(e, ch=ch, aa=who, crc_init=c0, bytes=pdu[1], llid=pdu[0] & 3)
                        if init.get(who) == c0: links.append(k)
                        elif what == "aa?" and pdu[0] & 3 and -6 < room - (80 + 8 * pdu[1]) < 14: maybe.append(k)
        if z154 and len(x) >= 300 * fs / 1e6:
            for q in _z154(C, fs, fc, quiet):
                if q["fcs_ok"]:
                    q.update(t_us=us0 + q.pop("at_us"), mhz=q.pop("freq_mhz")); z.append(q)
    # twice the same address with the same CRCInit can't be chance (56 bits)
    n = {}
    for k in maybe: n[k["aa"], k["crc_init"]] = n.get((k["aa"], k["crc_init"]), 0) + 1
    links += [k for k in maybe if n[k["aa"], k["crc_init"]] >= 2 or init.get(k["aa"]) == k["crc_init"]]
    return dict(ble=_once(ble, lambda p: (p.get("addr"), p["pdu"])), links=_once(links, lambda p: p["aa"]), classic=_once(classic, lambda p: p["lap"]), z154=z, bursts=nb)


def _z154(C, fs, fc, quiet):
    """802.15.4 frames of a stretch, on its channels brought down to 4 MS/s."""
    for c in range(11, 27):
        f = 2405 + 5 * (c - 11)
        if abs(f - fc) > fs / 2e6 - 1: continue
        near = [v for g, v in quiet.items() if abs(g - f) <= 1]
        yield from phy154.decode(C.get((f - fc) * 1e6, wide=True), RATE, f, channels=[c], floor=2.1 * min(near) if near else None)   # 2.6 MHz of noise, against 1.24


def _once(L, key):
    """One entry per packet: a strong one is heard in the channels beside its own too."""
    out, last = [], {}
    for p in sorted(L, key=lambda p: p["t_us"]):
        k = key(p); q = last.get(k)
        if q and p["t_us"] - q["t_us"] < 40:
            if p["snr_db"] > q["snr_db"]: q.clear(); q.update(p)
            continue
        out.append(p); last[k] = p
    return out


# ---------------- one entry per device ----------------
def advert_interval(ts):
    """Advertising interval in ms from the times (us) of one device's adverts on one channel. Every advert is late by a random 0-10 ms."""
    d = np.diff(np.unique(np.round(np.asarray(ts) / 1e3, 2))); d = d[d > 15]
    if len(d) < 3: return None
    near = d[d < 1.5 * np.percentile(d, 10)]
    return round(float(np.median(near)) - 5, 0) if len(near) >= 3 else None


def _base(L):
    return dict(n=len(L), snr=round(max(p["snr_db"] for p in L), 1), mhz=max({p["mhz"] for p in L}, key=[p["mhz"] for p in L].count), chans=sorted({p["mhz"] for p in L}),
                off_khz=round(float(np.median([p["off_khz"] for p in L])), 1) if "off_khz" in L[0] else None)


def summarise(F, seconds):
    """{(proto, id): entry} of one recording. proto: ble, link, classic, z154."""
    out = {}; by = {}
    for p in F["ble"]:
        if p.get("addr") and p["pdu"] not in ("SCAN_REQ", "CONNECT_IND"): by.setdefault(p["addr"], []).append(p)
    for a, L in by.items():
        adv = [p for p in L if p["pdu"] != "SCAN_RSP"]; e = _base(L); datas = [p["data"] for p in L if p.get("data")]
        e.update(random=L[0]["random"], pdus=sorted({p["pdu"] for p in L}), every_ms=advert_interval([p["t_us"] for p in adv]), data=max(datas, key=len) if datas else None)
        x = next((p for p in L if p["pdu"] == "ADV_EXT_IND"), None)
        if x: e["extended"] = x.get("aux_phy") or "yes"
        out["ble", a] = e
    ask = {}
    for p in F["ble"]:
        if p["pdu"] == "SCAN_REQ": ask.setdefault(p["by"], []).append(p)
    for a, L in ask.items():                                   # who asks: devices the Pi's chip can't see at all
        e = out.setdefault(("ble", a), dict(_base(L), random=L[0]["by_random"], pdus=[], every_ms=None, data=None)); e["asks"] = sorted({p["addr"] for p in L})[:12]
        for t in e["asks"]:
            if ("ble", t) in out: out["ble", t].setdefault("asked_by", []).append(a)
    for p in F["ble"]:
        if p["pdu"] == "CONNECT_IND":
            out["link", f"{p['aa']:08x}"] = dict(_base([p]), a=p["by"], b=p["addr"], interval_ms=p["interval_ms"], crc_init=p["crc_init"], timeout_ms=p["timeout_ms"], begun=True, packets=0, bytes=0)
    L = {}
    for p in F["links"]: L.setdefault(f"{p['aa']:08x}", []).append(p)
    for k, ps in L.items():
        old = out.get(("link", k), {}); e = {**old, **_base(ps), "crc_init": ps[0]["crc_init"], "packets": len(ps), "bytes": sum(p["bytes"] for p in ps), "per_s": round(len(ps) / seconds, 1)}
        out["link", k] = e
    L = {}
    for p in F["classic"]: L.setdefault(p["lap"], []).append(p)
    for k, ps in L.items(): out["classic", f"{k:06X}"] = dict(_base(ps), longest_us=round(max(p["us"] for p in ps)), per_s=round(len(ps) / seconds, 1))
    for k, e in z_devices(F["z154"]).items(): out["z154", k] = e
    return out


NOBODY = {"0xffff", "0xfffd", "0xfffc", "0xfffe", None}
def z_devices(frames):
    """802.15.4 frames as phy154 parses them -> {"PAN/address": entry}. What each says about itself, unencrypted: who it is, whom it talks to and how it sleeps."""
    out = {}
    def dev(pan, a, p):
        e = out.setdefault(f"{pan}/{a}", dict(n=0, sent=0, pan=pan, addr=a, ch=p["channel"], mhz=p.get("mhz") or 2405 + 5 * (p["channel"] - 11), snr=None, rssi=None, off_khz=None, stack=None, types={}, to=[], polls=[], t=[]))
        e["n"] += 1; e["stack"] = p.get("stack") if p.get("stack") in ("Zigbee",) or str(p.get("stack")).startswith("Thread") else e["stack"]; return e
    for p in frames:
        pan, s, d = p.get("pan"), p.get("src"), p.get("dst")
        if not pan or pan == "0xffff": pan = p.get("src_pan") or pan
        if not pan: continue
        if s and s not in NOBODY:
            e = dev(pan, s, p); e["sent"] += 1; k = p.get("command") or p["type"]; e["types"][k] = e["types"].get(k, 0) + 1
            for a, v in (("snr", p.get("snr_db")), ("rssi", p.get("rssi"))):
                if v is not None: e[a] = v if e[a] is None else max(e[a], v)
            if p.get("offset_khz") is not None: e["off_khz"] = p["offset_khz"]
            if d and d not in NOBODY and d not in e["to"]: e["to"].append(d)
            if p.get("command") == "data request" and d: e["polls"] = [d]; e["t"].append(p.get("t_us", 0))
            for a in ("ieee", "permit_join", "ext_pan", "coordinator"):
                if p.get(a) is not None: e[a] = p[a]
        if d and d not in NOBODY: dev(pan, d, p)
        n = p.get("nwk_src")                                       # further away: others pass its messages on
        if n and n not in NOBODY and n != s: e = dev(pan, n, p); e["via"] = s
    for e in out.values():
        t = np.diff(sorted(e.pop("t"))); e["poll_ms"] = round(float(np.median(t)) / 1e3) if len(t) >= 2 else None
    return out
