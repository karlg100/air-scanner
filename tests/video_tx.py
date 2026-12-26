"""An analog video transmitter for the tests: NTSC or PAL composite video, FM, as an ESP32-C5 records it."""
import numpy as np


def scene(h, w, shift=0):
    """0..1: a sky with a sun, a house, stripes and a dark frame marker top left."""
    y, x = np.mgrid[0:h, 0:w] / np.array([h, w]).reshape(2, 1, 1); x = (x + shift) % 1.0
    p = 0.75 - 0.35 * y
    p[(x - 0.8) ** 2 * 1.8 + (y - 0.2) ** 2 < 0.008] = 1.0
    p[(x > 0.2) & (x < 0.5) & (y > 0.5) & (y < 0.85)] = 0.25
    p[(y > 0.3) & (y < 0.5) & (np.abs(x - 0.35) < (y - 0.3) * 0.95)] = 0.1
    p[(x > 0.3) & (x < 0.36) & (y > 0.6) & (y < 0.7)] = 0.95
    s = (x > 0.6) & (x < 0.95) & (y > 0.6) & (y < 0.8); p[s] = (np.floor((x[s] - 0.6) * 40) % 2) * 0.8 + 0.1
    p[(x > 0.02) & (x < 0.1) & (y > 0.03) & (y < 0.1)] = 0.0
    return p


def composite(standard="NTSC", seconds=0.26, fs=20e6, ppm=0.0, moving=0.0, interlaced=True, t0=0.0131, colour=True):
    """Volts by sample: sync -0.4 (-0.43), black 0, white 1."""
    ntsc = standard == "NTSC"; line = (63.5556 if ntsc else 64.0) * (1 + ppm * 1e-6); F = (525 if ntsc else 625) - (0 if interlaced else 1); vs, eq = (6, 6) if ntsc else (5, 5)
    top, rows, start, act = (36, 480, 9.4, 52.66) if ntsc else (45, 576, 10.4, 51.95); syn = -0.4 if ntsc else -0.43
    t = (np.arange(int(seconds * fs)) / fs + t0) * 1e6; hl = np.floor(t / (line / 2)).astype(np.int64); in_half = t - hl * line / 2
    h = hl % F; field = hl // F; L = (hl // 2).astype(np.int64); us = t - L * line; r = 2 * L - field * F
    v = np.zeros(len(t), np.float32)
    broad = h < vs; near = (h >= vs) & (h < vs + eq) | (h >= F - eq)
    v[broad & (in_half < line / 2 - 4.7)] = syn; v[near & (in_half < 2.35)] = syn; plain = ~(broad | near); v[plain & (us < 4.7)] = syn
    fsc = (3.579545 if ntsc else 4.43361875); c = np.sin(2 * np.pi * fsc * t)
    if colour: b = plain & (us > 5.5) & (us < 7.9); v[b] = 0.2 * c[b]
    on = (r >= top) & (r < top + rows) & (us >= start) & (us < start + act) & plain
    for f in np.unique(field):
        m = on & (field == f); p = scene(rows, 720, moving * f)
        v[m] = p[r[m] - top, np.minimum(((us[m] - start) / act * 720).astype(int), 719)]
    if colour: v[on] += 0.12 * c[on]
    return v


def emphasised(v, fs, standard):
    B, C = (1.306, 28.58) if standard == "NTSC" else (0.4083, 10.21); f = np.fft.rfftfreq(len(v), 1 / fs) / 1e6
    return np.fft.irfft(np.fft.rfft(v) * (1 + 1j * f * np.sqrt(C)) / (1 + 1j * f * np.sqrt(B)) / np.sqrt(10), len(v))


def on_air(v, fs=20e6, snr_db=20, dev=6.0, off=0.3, inverted=False, sound=True, amp=40, seed=1):
    """FM with `dev` MHz from sync to white, a sound carrier at 6.5 MHz, noise and the receiver's DC offset. int8 pairs."""
    r = np.random.default_rng(seed); t = np.arange(len(v)) / fs; m = np.asarray(v, float) - 0.3
    if sound: m = m + 0.08 * np.sin(2 * np.pi * 6.5e6 * t + 3 * np.sin(2 * np.pi * 800 * t))
    x = amp * np.exp(2j * np.pi * np.cumsum((-1 if inverted else 1) * m * dev / 1.4 + off) * 1e6 / fs)
    s = amp * 10 ** (-snr_db / 20) / np.sqrt(2); x = x + s * (r.standard_normal(len(v)) + 1j * r.standard_normal(len(v))) + 3 - 2j
    return np.clip(np.round(np.stack([x.real, x.imag], 1)), -127, 127).astype(np.int8)


def pieces(iq, keep=3072, of=8192):
    """What an ESP32-C5 has room for at 20 MS/s: the end of every half of its buffer."""
    return [(a, iq[a:a + keep]) for a in range(0, len(iq) - keep, of)]
