#!/usr/bin/env python3
"""Raw I/Q analysis for air-scanner: confirm what a signal is, not just guess from its spectrum.

ofdm_check(x, fs)        802.11 OFDM detector: cyclic-prefix correlation (lag 3.2 us, legacy/HT/VHT,
                         and 12.8 us for 802.11ax data) plus the short-training-field repetition (0.8 us)
                         that starts every 802.11 OFDM packet.
ble_decode(x, fs, f_off, ch)
                         BLE advertising decoder: shift to baseband, low-pass, FM-discriminate, find the
                         advertising access address 0x8E89BED6, de-whiten for the channel, check CRC-24.
                         A CRC pass is proof of a BLE packet and yields the advertiser's address and data.
"""
import numpy as np

# ---------------- helpers ----------------
def lowpass(x, fs, bw):
    """Brick-wall low-pass via FFT (|f| <= bw/2)."""
    X = np.fft.fft(x); f = np.fft.fftfreq(len(x), 1 / fs)
    X[np.abs(f) > bw / 2] = 0
    return np.fft.ifft(X)

def movsum(a, n):
    c = np.cumsum(np.r_[0, a]); return c[n:] - c[:-n]

def segments(p, thr, min_len):
    on = p > thr; out = []; i = 0; n = len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]: j += 1
            if j - i >= min_len: out.append((i, j))
            i = j
        else:
            i += 1
    return out

# ---------------- 802.11 OFDM ----------------
def burst_center(seg_raw, fs, width=16.6e6):
    """Centre frequency offset (Hz) of a ~16.6 MHz OFDM block inside a raw segment: slide a rectangle over the PSD."""
    n = 1 << int(np.ceil(np.log2(max(256, len(seg_raw)))))
    P = np.abs(np.fft.fftshift(np.fft.fft(seg_raw * np.hanning(len(seg_raw)), n))) ** 2
    f = np.fft.fftshift(np.fft.fftfreq(n, 1 / fs))
    w = max(3, int(width / (fs / n)))
    c = np.convolve(P, np.ones(w), "same")
    return float(f[int(np.argmax(c))])

def ofdm_check(x, fs):
    x = np.asarray(x, complex); x = x - x.mean()
    x_raw = x
    x = lowpass(x, fs, 18e6)                                 # keep one 20 MHz channel
    p = np.abs(x) ** 2
    ps = movsum(p, max(4, int(0.4e-6 * fs))) / max(4, int(0.4e-6 * fs))
    floor = np.percentile(ps, 20)
    segs = segments(ps, floor * 10, int(8e-6 * fs))          # bursts >= 8 us and 10 dB over the quiet level
    res = dict(bursts=len(segs), ofdm=0, ofdm_ax=0, stf=0, busy_pct=round(100 * float((ps > floor * 10).mean()), 1),
               floor_db=round(10 * np.log10(floor + 1e-12), 1))
    best = 0.0
    for a, b in segs:
        seg = x[a:b]
        def cp_metric(lag_s, cp_s):
            L, N = int(round(lag_s * fs)), max(2, int(round(cp_s * fs)))
            if len(seg) < L + N + 4: return 0.0
            c = movsum(seg[:-L] * np.conj(seg[L:]), N)
            e1 = movsum(np.abs(seg[:-L]) ** 2, N); e2 = movsum(np.abs(seg[L:]) ** 2, N)
            m = np.abs(c) / np.sqrt(e1 * e2 + 1e-12)
            return float(np.percentile(m, 98))
        m_leg = cp_metric(3.2e-6, 0.8e-6)                     # 802.11a/g/n/ac symbols (and every preamble)
        m_ax = cp_metric(12.8e-6, 0.8e-6)                     # 802.11ax data symbols
        # short training field: 0.8 us periodicity over the first 8 us
        L = int(round(0.8e-6 * fs)); head = seg[:int(8e-6 * fs)]
        stf = 0.0
        if len(head) > 2 * L:
            c = np.abs(np.sum(head[:-L] * np.conj(head[L:]))); e = np.sqrt(np.sum(np.abs(head[:-L]) ** 2) * np.sum(np.abs(head[L:]) ** 2))
            stf = float(c / (e + 1e-12))
        best = max(best, m_leg, m_ax)
        if m_leg >= 0.75 or stf >= 0.8:
            res["ofdm"] += 1
            res.setdefault("offsets_mhz", []).append(round(burst_center(x_raw[a:b], fs) / 1e6, 1))
        if m_ax >= 0.75: res["ofdm_ax"] += 1
        if stf >= 0.8: res["stf"] += 1
    res["best_cp_metric"] = round(best, 2)
    res["verdict"] = ("OFDM confirmed" if res["ofdm"] >= 1 and best >= 0.8 else
                      "bursts, not OFDM" if res["bursts"] and best < 0.5 else
                      "inconclusive" if res["bursts"] else "no packets in window")
    return res

# ---------------- BLE advertising ----------------
AA_ADV = 0x8E89BED6

def _bits_lsb(value, n):
    return [(value >> i) & 1 for i in range(n)]

AA_BITS = np.array(_bits_lsb(AA_ADV, 32), np.int8)

def whiten(bits, ch):
    """BLE data whitening (x^7+x^4+1). Register position 0 = 1, positions 1..6 = channel index MSB..LSB."""
    reg = [1] + [(ch >> (5 - i)) & 1 for i in range(6)]
    out = []
    for b in bits:
        o = reg[6]
        out.append(b ^ o)
        reg = [reg[6], reg[0], reg[1], reg[2], reg[3] ^ reg[6], reg[4], reg[5]]
    return out

def crc24(bits, init=0x555555):
    reg = [(init >> i) & 1 for i in range(24)]
    for b in bits:
        fb = b ^ reg[23]
        reg = [fb] + reg[:23]
        for t in (1, 3, 4, 6, 9, 10):
            reg[t] ^= fb
    return [reg[23 - i] for i in range(24)]          # transmitted order: position 23 first

def bits_to_bytes(bits):
    return bytes(sum(int(bits[i * 8 + k]) << k for k in range(8)) for i in range(len(bits) // 8))

PDU_TYPES = {0: "ADV_IND", 1: "ADV_DIRECT_IND", 2: "ADV_NONCONN_IND", 3: "SCAN_REQ", 4: "SCAN_RSP", 5: "CONNECT_IND", 6: "ADV_SCAN_IND", 7: "ADV_EXT_IND"}

def ble_decode(x, fs, f_off, ch):
    """x: raw complex samples; the BLE channel sits at f_off Hz from the LO. Returns list of packets."""
    x = np.asarray(x, complex)
    n = np.arange(len(x))
    y = x * np.exp(-2j * np.pi * f_off * n / fs)                    # channel to 0 Hz
    y = lowpass(y, fs, 1.4e6)
    sps = 4; dec = int(round(fs / (sps * 1e6)))
    if dec < 1: return dict(packets=[], note="sample rate too low")
    y = y[::dec]; sps = fs / dec / 1e6
    pw = np.abs(y) ** 2
    floor = np.percentile(pw, 30)
    fm = np.angle(y[1:] * np.conj(y[:-1]))                           # instantaneous frequency
    sym = int(round(sps)); out, tried = [], 0
    for ph in range(sym):
        b = (fm[ph::sym] > 0).astype(np.int8)
        valid = (pw[1:][ph::sym] > floor * 6)                          # only where a signal is present
        if len(b) < 80: continue
        # sliding match against the access address (allow 1 bit error)
        L = len(b) - 32
        if L <= 0: continue
        win = np.lib.stride_tricks.sliding_window_view(b, 32)
        errs = (win != AA_BITS).sum(1)
        for i in np.where(errs <= 1)[0]:
            if not valid[i:i + 32].mean() > 0.8: continue
            tried += 1
            start = i + 32
            if start + 16 > len(b): continue
            hdr = whiten([int(v) for v in b[start:start + 16]], ch)
            length = bits_to_bytes(hdr)[1] & 0xFF
            if length < 6 or length > 37: continue
            total = 16 + length * 8 + 24
            if start + total > len(b): continue
            raw = whiten([int(v) for v in b[start:start + total]], ch)
            pdu, crc_rx = raw[:16 + length * 8], raw[16 + length * 8:]
            ok = crc24(pdu) == crc_rx
            if not ok: continue
            data = bits_to_bytes(pdu)
            ptype = data[0] & 0x0F
            adva = ":".join(f"{v:02X}" for v in reversed(data[2:8]))
            out.append(dict(pdu=PDU_TYPES.get(ptype, str(ptype)), adv_addr=adva, random=bool(data[0] & 0x40),
                            length=length, adv_data=data[8:].hex(), at_us=round((i * sym + ph) / sps, 1),
                            level_db=round(10 * np.log10(float(np.mean(pw[i * sym:(i + 32) * sym])) / floor + 1e-12), 1)))
    # de-duplicate (same packet found at several phases)
    seen, uniq = set(), []
    for p in out:
        k = (p["adv_addr"], round(p["at_us"] / 20))
        if k not in seen: seen.add(k); uniq.append(p)
    return dict(packets=uniq, aa_candidates=tried, floor_db=round(10 * np.log10(floor + 1e-12), 1),
                busy_pct=round(100 * float((pw > floor * 6).mean()), 1))
