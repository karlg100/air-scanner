#!/usr/bin/env python3
"""DECT decoder (ESP Air Scanner): GFSK 1.152 Mbit/s bursts on the 1.728 MHz carrier grid.

For each carrier inside the capture: FM-discriminate, look for the 32-bit S-field (preamble + sync word:
0xAAAAE98A from a base station (RFP), 0x55551675 from a handset (PP)), read the 64-bit A-field and check its
R-CRC (x^16+x^10+x^8+x^7+x^3+1). A valid A-field proves DECT and says who sent it; when the tail is an
identity (Nt) it carries the base station's RFPI (its unique 40-bit identity).
"""
import numpy as np

BIT_RATE = 1.152e6
EU = [(9 - i, 1881.792 + 1.728 * i) for i in range(10)]          # (channel number, MHz)
US = [(i + 1, 1921.536 + 1.728 * i) for i in range(5)]           # US DECT 6.0 carriers 1..5
SYNC_RFP = 0xAAAAE98A; SYNC_PP = 0x55551675
TA_NAMES = {0: "Ct (data)", 1: "Ct (data)", 2: "Nt (identity, connectionless)", 3: "Nt (identity)", 4: "Qt (system info)",
            5: "escape", 6: "Mt (MAC control)", 7: "Pt (paging)"}

def _bits(v, n): return [(v >> (n - 1 - i)) & 1 for i in range(n)]      # MSB first, as transmitted

def gfsk_mod(bits, fs, bt=0.5, h=0.5):
    spb = fs / BIT_RATE; n = int(np.ceil(len(bits) * spb)) + int(4 * spb)
    nrz = np.repeat(2.0 * np.asarray(bits) - 1, 1)
    up = np.zeros(n); idx = (np.arange(len(bits)) * spb).astype(int)
    for i, v in zip(idx, nrz): up[i:i + int(round(spb))] = v
    sig = bt * BIT_RATE / np.sqrt(np.log(2)); t = np.arange(-2 / BIT_RATE, 2 / BIT_RATE, 1 / fs)
    g = np.exp(-2 * (np.pi * sig * t) ** 2); g /= g.sum()
    f = np.convolve(up, g, "same") * h * BIT_RATE / 2
    return np.exp(2j * np.pi * np.cumsum(f) / fs)

def fcorr(a, t):
    """np.correlate(a, t, "valid") via FFT (fast on the Pi for long templates)."""
    n = len(a) + len(t) - 1; N = 1 << int(np.ceil(np.log2(n)))
    r = np.fft.ifft(np.fft.fft(a, N) * np.conj(np.fft.fft(t, N)))[:len(a) - len(t) + 1]
    return r.real if np.isrealobj(a) and np.isrealobj(t) else r

def lowpass(x, fs, bw):
    X = np.fft.fft(x); f = np.fft.fftfreq(len(x), 1 / fs); X[np.abs(f) > bw / 2] = 0
    return np.fft.ifft(X)

def rcrc(bits48):
    reg = 0
    for b in bits48 + [0] * 16:
        top = (reg >> 15) & 1
        reg = ((reg << 1) | b) & 0xFFFF
        if top: reg ^= 0x0589
    return reg

_TPL = {}
def _sync_template(fs, word):
    key = (fs, word)
    if key not in _TPL:
        w = gfsk_mod(_bits(word, 32), fs)
        f = np.angle(w[1:] * np.conj(w[:-1])); L = int(round(32 * fs / BIT_RATE))
        t = f[:L]; _TPL[key] = (t - t.mean()) / np.linalg.norm(t - t.mean())
    return _TPL[key]

def decode(x, fs, lo_mhz):
    out = []
    n = np.arange(len(x)); spb = fs / BIT_RATE
    for region, grid in (("EU", EU), ("US", US)):
        for ch, fc in grid:
            off = (fc - lo_mhz) * 1e6
            if abs(off) > fs / 2 - 0.8e6: continue
            y = lowpass(x * np.exp(-2j * np.pi * off * n / fs), fs, 1.4e6)
            p = np.abs(y) ** 2; floor = np.percentile(p, 20) + 1e-9
            f = np.angle(y[1:] * np.conj(y[:-1]))
            for word, who in ((SYNC_RFP, "base station"), (SYNC_PP, "handset")):
                t = _sync_template(fs, word); L = len(t)
                if len(f) < L + int(64 * spb): continue
                fz = f - np.convolve(f, np.ones(L) / L, "same")
                c = fcorr(fz, t) / (np.sqrt(np.convolve(fz ** 2, np.ones(L), "valid")) + 1e-9)
                peaks = []
                for i in np.argsort(c)[::-1][:20]:
                    if c[i] < 0.8: break
                    if any(abs(i - q) < L for q in peaks): continue
                    peaks.append(int(i))
                for i in peaks:
                    st = i + L
                    if st + int(64 * spb) > len(f): continue
                    # bit decisions: mean discriminator over the middle half of each bit
                    bits = []
                    for k in range(64):
                        a = int(st + (k + 0.25) * spb); b = int(st + (k + 0.75) * spb)
                        bits.append(1 if f[a:b].mean() > 0 else 0)
                    crc = rcrc(bits[:48]); rx = int("".join(map(str, bits[48:64])), 2)
                    ok = crc == rx or (crc ^ 1) == rx
                    pk = dict(kind="dect", region=region, channel=ch, freq_mhz=round(fc, 3), sender=who, crc_ok=bool(ok),
                              at_us=round(i / fs * 1e6, 1), snr_db=round(float(10 * np.log10(np.mean(p[i:st]) / floor)), 1))
                    if ok:
                        ta = (bits[0] << 2) | (bits[1] << 1) | bits[2]
                        tail = int("".join(map(str, bits[8:48])), 2)
                        pk.update(tail_type=TA_NAMES[ta])
                        if ta in (2, 3): pk["rfpi"] = f"{tail:010X}"
                    out.append(pk)
    return dict(packets=[p for p in out if p["crc_ok"]], sync_hits=len(out))
