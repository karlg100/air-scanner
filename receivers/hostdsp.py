"""Spectrum from raw I/Q, for receivers without an on-chip FFT (RTL-SDR and other I/Q-only devices), and the small
spectrum fix-ups every receiver needs (DC notch, crystal spurs)."""
import numpy as np

_WIN = {}


def _window(n):
    w = _WIN.get(n)
    if w is None:
        w = _WIN[n] = np.hanning(n).astype(np.float32)
    return w


def psd_frames(x, bins):
    """Power spectra (linear, fftshifted, centre = LO) of consecutive non-overlapping frames of `x`."""
    n = len(x) // bins
    if n == 0: raise ValueError(f"need at least {bins} samples, got {len(x)}")
    w = _window(bins)
    f = np.fft.fft(x[:n * bins].reshape(n, bins) * w, axis=1)
    p = (f.real ** 2 + f.imag ** 2) / (w ** 2).sum()
    return np.fft.fftshift(p, axes=1)


def spectrum_from_iq(chunks, fs, fc, bins, dc_khz=None):
    """Mean and peak-hold spectra in dB from a list of I/Q chunks. Returns (axis_mhz, mean_db, max_db, n_ffts)."""
    P = np.concatenate([psd_frames(np.asarray(c, np.complex64), bins) for c in chunks])
    mean = 10 * np.log10(P.mean(0) + 1e-12); mx = 10 * np.log10(P.max(0) + 1e-12)
    ax = fc + (np.arange(bins) - bins // 2) * (fs / 1e6 / bins)
    k = 1 if not dc_khz else max(1, int(dc_khz / 1e3 / (fs / 1e6 / bins)))
    return ax, patch_dc(mean, k), patch_dc(mx, k), len(P)


def patch_dc(p, k=1):
    """Interpolate over the LO's DC bin (and `k` bins either side)."""
    c = len(p) // 2; p = np.array(p, dtype=np.float32, copy=True)
    if c - k - 1 < 0 or c + k + 1 >= len(p): return p
    p[c - k:c + k + 1] = np.linspace(p[c - k - 1], p[c + k + 1], 2 * k + 3)[1:-1]
    return p


def patch_spurs(p, ax, lo, xtal, width=0.35):
    """Interpolate over a receiver's own spurs: the LO itself and crystal harmonics (n x xtal MHz)."""
    p = np.array(p, dtype=np.float32, copy=True)
    bad = np.abs(ax - lo) <= width
    if xtal:
        h = np.round(ax / xtal) * xtal
        bad |= np.abs(ax - h) <= width
    good = ~bad
    if bad.any() and good.sum() >= 2:
        p[bad] = np.interp(ax[bad], ax[good], p[good])
    return p


def db_mean(frames_db):
    """Average of dB spectra, done in linear power."""
    lin = 10 ** (np.asarray(frames_db) / 10)
    return 10 * np.log10(lin.mean(0))


def stitch(freq, plan, per_lo):
    """Join per-LO spectra {lo: (axis, values)} onto a band grid. join="split": the first LO below plan["split"], the
    second above; otherwise each bin comes from the nearest LO (seams midway between LOs)."""
    los = list(plan["los"])
    out = np.empty_like(freq, dtype=np.float32)
    if plan.get("join") == "split" and len(los) == 2:
        sels = [freq < plan["split"], freq >= plan["split"]]
    else:
        L = np.array(los, dtype=float); order = np.argsort(L); Ls = L[order]
        pick = order[np.searchsorted((Ls[1:] + Ls[:-1]) / 2, freq)]    # nearest LO; no grid x LO matrix (the survey has 1000+ LOs)
        sels = [pick == k for k in range(len(los))]
    step = float(freq[1] - freq[0]) if len(freq) > 1 else 0.0
    for lo, sel in zip(los, sels):
        ax, v = per_lo[lo]
        if not sel.any() or not len(ax): continue
        dax = float(np.median(np.diff(ax))) if len(ax) > 1 else step
        if step > 1.5 * dax:                              # grid coarser than the FFT bins: keep each cell's strongest bin,
            f = freq[sel]                                 # so a narrow carrier between grid points isn't lost
            a = np.searchsorted(ax, f - step / 2); b = np.searchsorted(ax, f + step / 2)
            out_sel = np.empty(len(f), np.float32)
            for i, (s0, s1) in enumerate(zip(a, b)):
                s0 = min(s0, len(v) - 1); s1 = min(max(s1, s0 + 1), len(v))
                out_sel[i] = v[s0:s1].max()
            out[sel] = out_sel
        else:
            out[sel] = np.interp(freq[sel], ax, v)
    return out
