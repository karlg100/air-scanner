#!/usr/bin/env python3
"""IEEE 802.15.4 (2.4 GHz O-QPSK) decoder: Zigbee, Thread, Matter-over-Thread (ESP Air Scanner).

O-QPSK with half-sine pulses is MSK, so an FM discriminator recovers it. We synthesise the discriminator
waveform of each of the 16 chip sequences, find the preamble + SFD (0x00000000 A7), read the PHR length,
correlate each 16 us symbol against the 16 templates, and accept a frame only when its FCS (CRC-16) checks.
Channels 11-26 sit at 2405 + 5*(k-11) MHz.
"""
import numpy as np

S0 = [1,1,0,1,1,0,0,1,1,1,0,0,0,0,1,1,0,1,0,1,0,0,1,0,0,0,1,0,1,1,1,0]
CHIPS = []
for s in range(8):
    CHIPS.append(np.roll(S0, 4 * s))
for s in range(8):
    c = np.array(CHIPS[s]).copy(); c[1::2] ^= 1; CHIPS.append(c)
CHIPS = np.array(CHIPS, np.int8)
CHIP_RATE = 2e6

def oqpsk_mod(chips, fs):
    """Baseband O-QPSK half-sine waveform for a chip stream (even chips on I, odd on Q, Q delayed by Tc)."""
    spc = fs / CHIP_RATE                     # samples per chip
    n = int(np.ceil((len(chips) + 2) * spc))
    t = np.arange(n) / fs
    I = np.zeros(n); Q = np.zeros(n)
    Tc = 1 / CHIP_RATE
    for k, c in enumerate(chips):
        v = 1.0 if c else -1.0
        t0 = k * Tc                          # pulse of length 2Tc starting at chip k
        m = (t >= t0) & (t < t0 + 2 * Tc)
        p = np.sin(np.pi * (t[m] - t0) / (2 * Tc))
        if k % 2 == 0: I[m] += v * p
        else: Q[m] += v * p
    return I + 1j * Q

def fm(y):
    return np.angle(y[1:] * np.conj(y[:-1]))

def _templates(fs):
    T = []
    for s in range(16):
        prev = CHIPS[0]                       # context: preceded by symbol 0 (only the first chips depend on it)
        w = oqpsk_mod(np.concatenate([prev[-4:], CHIPS[s], CHIPS[0][:4]]), fs)
        f = fm(w)
        spc = fs / CHIP_RATE; a = int(round(4 * spc)); L = int(round(32 * spc))
        T.append(f[a:a + L])
    T = np.array(T); return T / np.linalg.norm(T, axis=1, keepdims=True)
_TCACHE = {}

def crc16_kermit(data):
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc

def fcorr(a, t):
    """np.correlate(a, t, "valid") via FFT (fast on the Pi for long templates)."""
    n = len(a) + len(t) - 1; N = 1 << int(np.ceil(np.log2(n)))
    r = np.fft.ifft(np.fft.fft(a, N) * np.conj(np.fft.fft(t, N)))[:len(a) - len(t) + 1]
    return r.real if np.isrealobj(a) and np.isrealobj(t) else r

def lowpass(x, fs, bw):
    X = np.fft.fft(x); f = np.fft.fftfreq(len(x), 1 / fs); X[np.abs(f) > bw / 2] = 0
    return np.fft.ifft(X)

FT = {0: "beacon", 1: "data", 2: "ack", 3: "MAC command"}

MAC_CMD = {1: "association request", 2: "association response", 3: "disassociation", 4: "data request", 5: "PAN ID conflict", 6: "orphan", 7: "beacon request", 8: "coordinator realignment"}

def _nwk(p):
    """What a Zigbee network header says in the clear: who sent the message first, and the sender's own 64-bit address where
    the message is secured (the address is part of the header, the contents stay encrypted)."""
    r = {}
    if len(p) < 8: return r
    fc = p[0] | p[1] << 8; r["nwk_src"] = f"0x{p[4] | p[5] << 8:04x}"; r["nwk_dst"] = f"0x{p[2] | p[3] << 8:04x}"; r["radius"] = p[6]
    i = 8 + (8 if fc >> 11 & 1 else 0) + (8 if fc >> 12 & 1 else 0) + (1 if fc >> 8 & 1 else 0)
    if fc >> 10 & 1:                                           # source route: count, index, relays
        if len(p) <= i: return r
        i += 2 + 2 * p[i]
    if fc >> 9 & 1 and len(p) >= i + 14 and p[i] >> 5 & 1:     # security header with the "extended nonce" bit
        r["ieee"] = ":".join(f"{b:02x}" for b in p[i + 5:i + 13][::-1])
    return r

def _beacon(p):
    """A Zigbee beacon: is the network open to new devices, and its 64-bit name."""
    if len(p) < 4: return {}
    r = dict(coordinator=bool(p[1] >> 6 & 1), permit_join=bool(p[1] >> 7 & 1)); q = p[4:]
    if p[2] & 7 == 0 and p[3] == 0 and len(q) >= 11 and q[0] == 0 and (q[1] >> 4) == 2:
        r.update(stack="Zigbee", ext_pan=":".join(f"{b:02x}" for b in q[3:11][::-1]))
    return r

def parse_mac(psdu):
    if len(psdu) < 5: return {}
    fc = psdu[0] | (psdu[1] << 8)
    ft, sec, pend, ackr, panc = fc & 7, (fc >> 3) & 1, (fc >> 4) & 1, (fc >> 5) & 1, (fc >> 6) & 1
    dam, ver, sam = (fc >> 10) & 3, (fc >> 12) & 3, (fc >> 14) & 3
    r = dict(type=FT.get(ft, f"type {ft}"), seq=psdu[2], secured=bool(sec), ack_req=bool(ackr), version=ver)
    i = 3
    def addr(mode):
        nonlocal i
        if mode == 2: v = f"0x{psdu[i] | (psdu[i + 1] << 8):04x}"; i += 2; return v
        if mode == 3: v = ":".join(f"{b:02x}" for b in psdu[i:i + 8][::-1]); i += 8; return v
        return None
    try:
        if dam:
            r["dst_pan"] = f"0x{psdu[i] | (psdu[i + 1] << 8):04x}"; i += 2; r["dst"] = addr(dam)
        if sam:
            if not (panc and dam):
                r["src_pan"] = f"0x{psdu[i] | (psdu[i + 1] << 8):04x}"; i += 2
            r["src"] = addr(sam)
        pay = psdu[i:-2]
        if ft == 1 and pay and not sec:
            b0 = pay[0]
            if (b0 & 0xE0) == 0x60 or (b0 & 0xC0) == 0x80 or b0 in (0x41,): r["stack"] = "Thread / 6LoWPAN"
            elif (b0 & 0x3C) == 0x08: r["stack"] = "Zigbee"; r.update(_nwk(pay))
        elif ft == 1 and sec and ver >= 2: r["stack"] = "Thread (MAC-secured, 2015 frame)"
        elif ft == 0: r["stack"] = "beacon"; r.update(_beacon(pay))
        elif ft == 3 and pay and not sec: r["command"] = MAC_CMD.get(pay[0], f"command {pay[0]}")
    except IndexError:
        pass
    r["pan"] = r.get("dst_pan") or r.get("src_pan")
    return r

def decode(x, fs, lo_mhz, channels=None, floor=None):
    """Find and decode 802.15.4 frames on every channel inside the capture. floor: noise power in a channel, else the capture's own quiet part."""
    if fs not in _TCACHE: _TCACHE[fs] = _templates(fs)
    T = _TCACHE[fs]
    spc = fs / CHIP_RATE; L = int(round(32 * spc))
    span = fs / 2e6 - 1.0                      # the channel is 2 MHz wide
    chans = channels or [k for k in range(11, 27) if abs(2405 + 5 * (k - 11) - lo_mhz) <= span]
    out = []
    n = np.arange(len(x))
    for ch in chans:
        fc = 2405 + 5 * (ch - 11)
        y = x if channels and fc == lo_mhz and floor else lowpass(x * np.exp(-2j * np.pi * (fc - lo_mhz) * 1e6 * n / fs), fs, 2.6e6)
        p = np.abs(y) ** 2
        base = floor or np.percentile(p, 10) + 1e-9
        f = fm(y)
        # symbol-0 correlation stream (preamble) — sliding normalised correlation at every sample
        t0 = T[0]
        c0 = fcorr(f, t0) / (np.sqrt(np.convolve(f ** 2, np.ones(L), "valid")) + 1e-9)
        cand = np.flatnonzero(c0 > 0.75)
        next_ok = 0
        for i in cand:
            # walk forward over preamble symbols to the SFD (symbols 7, A)
            if i < next_ok: continue
            next_ok = i + L // 2
            j = i; npre = 0
            while j + L <= len(f) and np.argmax(T @ f[j:j + L]) == 0: j += L; npre += 1
            if npre < 2 or j + 2 * L > len(f): continue
            s1, s2 = np.argmax(T @ f[j:j + L]), np.argmax(T @ f[j + L:j + 2 * L])
            if (s1, s2) != (7, 10): continue
            k = j + 2 * L
            if k + 2 * L > len(f): continue
            syms = [int(np.argmax(T @ f[k + m * L:k + (m + 1) * L])) for m in range(2)]
            length = (syms[0] | (syms[1] << 4)) & 0x7F
            k += 2 * L
            need = 2 * length
            avail = (len(f) - k) // L
            syms = [int(np.argmax(T @ f[k + m * L:k + (m + 1) * L])) for m in range(min(need, avail))]
            data = bytes(syms[2 * m] | (syms[2 * m + 1] << 4) for m in range(len(syms) // 2))
            complete = len(data) == length
            next_ok = k + need * L
            ok = complete and length >= 5 and crc16_kermit(data[:-2]) == (data[-2] | (data[-1] << 8))
            snr = 10 * np.log10(np.mean(p[i:k]) / base)
            pk = dict(kind="802.15.4", channel=ch, freq_mhz=fc, length=length, fcs_ok=bool(ok), complete=complete,
                      at_us=round(i / fs * 1e6, 1), offset_khz=round(float(np.mean(f[i:j])) * fs / (2 * np.pi) / 1e3, 1), snr_db=round(float(snr), 1), preamble_syms=npre)
            if ok or (not complete and len(data) >= 9): pk.update(parse_mac(data if ok else data + b"\0\0"))
            out.append(pk)
    return out
