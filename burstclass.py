#!/usr/bin/env python3
"""Burst inventory and cellular checks for raw captures (ESP Air Scanner).

burst_inventory(x, fs, lo)  every burst in the capture with centre, occupied bandwidth, duration, level, and a
                            shape label: wide OFDM-like / DSSS-like / narrow GFSK (Bluetooth) / ~2 MHz (802.15.4-like) /
                            saturated (a very strong nearby transmitter overloading the receiver). Protocol names are
                            only used at frequencies where the protocol operates (label_at)
cell_check(x, fs)           LTE / 5G NR test: cyclic-prefix correlation at the 15 kHz (LTE, NR) and 30 kHz (NR n41)
                            symbol lengths, plus the on/off pattern of a TDD downlink
"""
import numpy as np

def movsum(a, n):
    c = np.cumsum(np.r_[0, a]); return c[n:] - c[:-n]

def segments(on, min_len, bridge):
    out, i, n = [], 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j < n and (on[j] or on[j:j + bridge].any()): j += 1
            if j - i >= min_len: out.append((i, j))
            i = j
        else: i += 1
    return out

def _label_components(mask):
    """4-connected components of a boolean 2-D mask (pure numpy/python; small masks)."""
    lab = np.zeros(mask.shape, int); n = 0
    T, F = mask.shape
    for t0, f0 in zip(*np.nonzero(mask)):
        if lab[t0, f0]: continue
        n += 1; stack = [(t0, f0)]; lab[t0, f0] = n
        while stack:
            t, f = stack.pop()
            for dt, df in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                u, v = t + dt, f + df
                if 0 <= u < T and 0 <= v < F and mask[u, v] and not lab[u, v]:
                    lab[u, v] = n; stack.append((u, v))
    return lab, n

ISM24 = (2400.0, 2483.5)                                            # Bluetooth, and 802.15.4 as phy154 decodes it
WIFI = ((2400.0, 2495.0), (5150.0, 5895.0), (5925.0, 7125.0))

def label_at(label, mhz):
    """A burst's shape label as it reads at `mhz`. Width and duration alone don't name a protocol: a 1 MHz burst is
    Bluetooth at 2.4 GHz, but on FM or a pager band it's only a narrow burst."""
    if label.startswith(("Bluetooth", "802.15.4")) and not ISM24[0] <= mhz <= ISM24[1]: return "narrow burst"
    if not any(lo <= mhz <= hi for lo, hi in WIFI):
        if label.startswith("Wi-Fi-like"): return "wideband burst"
        if label.startswith("saturated"): return "saturated (very strong signal)"      # the Pi only transmits Wi-Fi and Bluetooth
    return label

def burst_inventory(x, fs, lo_mhz, raw_int8=None, k_db=10, rf_mhz=None):
    """Time-frequency inventory: every blob of energy with its time span, frequency span and a shape label.
    rf_mhz: the capture's real centre, when lo_mhz is 0 to get frequencies relative to it."""
    rf_mhz = lo_mhz if rf_mhz is None else rf_mhz
    x = np.asarray(x, complex)
    N = 64 if fs <= 20e6 else 128; hop = N // 4
    nseg = (len(x) - N) // hop
    if nseg < 8: return dict(bursts=[], busy_pct=0.0)
    idx = np.arange(N)[None, :] + hop * np.arange(nseg)[:, None]
    S = np.fft.fftshift(np.fft.fft(x[idx] * np.hanning(N), axis=1), axes=1)
    P = np.abs(S) ** 2
    df = fs / N; fax = (np.arange(N) - N // 2) * df
    noise = np.percentile(P, 20, axis=0) + 1e-9                     # per-bin quiet level
    gnoise = np.median(noise)
    on = P > np.maximum(noise, gnoise) * 10 ** (k_db / 10)
    steady = on.mean(0) > 0.8                                       # spurs / continuous carriers
    dc = np.abs(fax) < df * 1.01
    edge = np.abs(fax) > fs * 0.45                                  # filter roll-off bins
    m = on & ~steady[None, :] & ~dc[None, :] & ~edge[None, :]
    ic = np.flatnonzero(dc)
    if len(ic):                                                     # bridge the LO bin so bursts aren't split in two
        l, r = ic.min() - 1, ic.max() + 1
        if l >= 0 and r < N: m[:, ic] = (m[:, l] & m[:, r])[:, None]
    # receiver overload: most of the band lights up at once together with a jump at the LO
    wide = m[:, ~dc & ~edge].mean(1) > 0.85
    lab, n = _label_components(m)
    out = []
    us = hop / fs * 1e6
    flat = lab.ravel(); pos = np.flatnonzero(flat); cl = flat[pos]
    order = np.argsort(cl, kind="stable"); pos, cl = pos[order], cl[order]
    cuts = np.flatnonzero(np.diff(cl)) + 1
    for grp in np.split(pos, cuts):
        if len(grp) < 6: continue
        tt, ff = np.divmod(grp, N)
        t0, t1 = tt.min(), tt.max() + 1
        dur = (t1 - t0) * us
        # occupied bandwidth: bins within 10 dB of the blob's peak in its time-averaged spectrum (immune to leakage)
        sp = P[t0:t1].mean(0); sp[dc] = 0; band = np.zeros(N, bool); band[ff.min():ff.max() + 1] = True
        spb = np.where(band, sp, 0); occ = spb >= spb.max() / 10
        f0, f1 = fax[np.flatnonzero(occ).min()] - df / 2, fax[np.flatnonzero(occ).max()] + df / 2
        bw = f1 - f0
        if dur < 8 or bw <= df / 2: continue
        snr = 10 * np.log10(P[tt, ff].mean() / gnoise)
        rail = 0.0
        if raw_int8 is not None:
            a, b = t0 * hop, t1 * hop + N
            rail = float(np.mean((np.abs(raw_int8[a:b]) >= 127).any(1)))
        ovl = wide[t0:t1].mean() > 0.5
        if ovl and (ff.max() - ff.min()) * df > 0.7 * fs and P[t0:t1][:, dc].mean() > 30 * gnoise:
            lab_s = "receiver overload (strong transmitter nearby, not a real signal here)"
        elif rail > 0.01: lab_s = "saturated (very strong, likely this Pi)"
        elif bw <= 1.6e6 and dur >= 20: lab_s = "Bluetooth / BLE (~1 MHz GFSK)"
        elif bw <= 3.0e6 and dur >= 100: lab_s = "802.15.4-like (~2 MHz)"
        elif bw >= 0.6 * min(fs, 20e6): lab_s = "Wi-Fi-like wideband burst"
        else: lab_s = "other"
        lab_s = label_at(lab_s, rf_mhz + (f0 + f1) / 2e6)
        out.append(dict(at_us=round(t0 * us, 1), dur_us=round(dur, 1), lo_mhz=round(lo_mhz + f0 / 1e6, 2), hi_mhz=round(lo_mhz + f1 / 1e6, 2),
                        bw_mhz=round(bw / 1e6, 2), snr_db=round(float(snr), 1), label=lab_s))
    out.sort(key=lambda b: b["at_us"])
    cont = [dict(center_mhz=round(lo_mhz + fax[i] / 1e6, 2), level_db=round(float(10 * np.log10(np.median(P[:, i]) / gnoise)), 1))
            for i in np.flatnonzero(steady & ~dc & ~edge)]
    return dict(bursts=out, continuous=cont, busy_pct=round(100 * float(m.any(1).mean()), 1),
                overload_pct=round(100 * float(wide.mean()), 1))

def _cp_metric(x, fs, n_sym_s, cp_s):
    L = int(round(n_sym_s * fs)); C = max(4, int(round(cp_s * fs)))
    if len(x) < L + C + 10: return 0.0
    c = movsum(x[:-L] * np.conj(x[L:]), C)
    e = np.sqrt(movsum(np.abs(x[:-L]) ** 2, C) * movsum(np.abs(x[L:]) ** 2, C)) + 1e-12
    return float(np.percentile(np.abs(c) / e, 99))

def cell_check(x, fs):
    """Cyclic-prefix test at LTE/NR numerologies, after removing the strongest narrow components (ESP32 spurs)."""
    x = np.asarray(x, complex); x = x - x.mean()
    X = np.fft.fft(x); mag = np.abs(X); thr = np.median(mag) * 8
    X[mag > thr] = 0                                              # notch spurs / LO leakage
    y = np.fft.ifft(X)
    m15 = _cp_metric(y, fs, 1 / 15e3, 4.69e-6)
    m30 = _cp_metric(y, fs, 1 / 30e3, 2.34e-6)
    ref = np.median([_cp_metric(y, fs, d, 4.69e-6) for d in (51e-6, 59e-6, 73e-6, 81e-6)])   # same test at wrong lags
    p = np.abs(y) ** 2; w = int(20e-6 * fs); ps = movsum(p, w) / w
    floor = np.percentile(ps, 5) + 1e-12; on = ps > floor * 4
    res = dict(cp15=round(m15, 2), cp30=round(m30, 2), cp_ref=round(float(ref), 2), on_pct=round(100 * float(on.mean()), 1),
               level_db=round(float(10 * np.log10(np.mean(p) / floor)), 1))
    best, scs = max((m15, 15), (m30, 30))
    if best > max(0.55, ref + 0.25):
        res["verdict"] = "5G NR (30 kHz subcarriers)" if scs == 30 else "LTE or 5G NR (15 kHz subcarriers)"
        res["scs_khz"] = scs
    else:
        res["verdict"] = "no LTE/NR structure"
    return res
