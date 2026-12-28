"""Reading DQPSK bursts: two bits per symbol, sent as phase steps of 45, 135, 225 or 315 degrees (pi/4-DQPSK: wireless speakers,
Bluetooth EDR, TETRA) or 0, 90, 180, 270 (plain DQPSK).

read(y, fs, bw) finds the bursts, each one's symbol rate (a line in the spectrum of its power) and exact carrier, samples it in the
middle of the symbols and slices the phase steps. Nothing is reported unless the steps really fall into four tight groups, so
FSK, OOK, OFDM and noise come back as None. Bits are Gray coded, first step in turn from the smallest: 00, 01, 11, 10.
"""
import numpy as np

MIN_SYMBOLS = 40                 # fewer can fall into four groups by chance
MAX_SPREAD = 13.0                # degrees rms around the four steps; random phases give 26
MAX_BURSTS = 12
MAX_SAMPLES = 32768              # of a burst: plenty of symbols, and longer ones would need clock tracking
GRAY = np.array(["00", "01", "11", "10"])


def _smooth(p, n):
    return np.convolve(p, np.ones(n) / n, "same") if n > 1 else p


def bursts(y, fs, bw):
    """[(first, end)] of the stretches with a signal. PSK dips between symbols, so short gaps are bridged."""
    p = _smooth(np.abs(y) ** 2, max(1, int(4 * fs / bw))); top = np.percentile(p, 99.5); floor = np.percentile(p, 10)
    if floor * 8 > top: return [(0, len(y))]                             # on all the time
    d = np.diff(np.concatenate([[0], (p > max(8 * floor, top / 1000)).astype(np.int8), [0]])); out = []
    for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        if out and a - out[-1][1] < 6 * fs / bw: out[-1][1] = int(b)
        else: out.append([int(a), int(b)])
    return [(a, b) for a, b in out if (b - a) * bw / fs >= MIN_SYMBOLS]


def _band(z, fs):
    """Centre and 99% width of a burst's spectrum, Hz."""
    S = np.fft.fftshift(np.abs(np.fft.fft(z * np.hanning(len(z)))) ** 2); f = np.fft.fftshift(np.fft.fftfreq(len(z), 1 / fs))
    S = np.clip(S - 2 * np.percentile(S, 20), 0, None)
    if not S.any(): return 0.0, 0.0
    c = np.cumsum(S) / S.sum()
    return float((S * f).sum() / S.sum()), float(f[np.searchsorted(c, 0.995)] - f[np.searchsorted(c, 0.005)])


def _rates(z, fs, width):
    """Symbol rates to try, most likely first: peaks in the spectrum of the power. A repeating preamble gives half the rate too."""
    p = np.abs(z) ** 2; N = 1 << int(np.ceil(np.log2(len(z) * 8)))
    S = np.abs(np.fft.rfft((p - p.mean()) * np.hanning(len(p)), N)); f = np.fft.rfftfreq(N, 1 / fs); keep = (f > 0.25 * width) & (f < 1.15 * width); out = []
    S = np.where(keep, S, 0)
    for _ in range(4):
        k = int(S.argmax())
        if S[k] <= 0 or k + 1 >= len(S): break
        a, b, c = S[k - 1], S[k], S[k + 1]; den = a - 2 * b + c
        r = (k + (0.5 * (a - c) / den if den else 0)) * fs / N
        out += [r] + ([2 * r] if 2 * r < 1.15 * width else [])
        S[np.abs(f - f[k]) < 4 * fs / len(z)] = 0
    return out


def _slice(z, fs, rate):
    """Sample a burst (carrier near 0 Hz) at this rate: the sampling moment whose phase steps group best. -> dict or None"""
    n = np.arange(len(z)); level = np.median(np.abs(z)); best = None
    for ph in np.linspace(0, 1, 16, endpoint=False):
        t = np.arange(ph * fs / rate, len(z) - 1, fs / rate)
        s = np.interp(t, n, z.real) + 1j * np.interp(t, n, z.imag); on = np.flatnonzero(np.abs(s) > 0.4 * level)
        if len(on) < MIN_SYMBOLS: continue
        s = s[on[0]:on[-1] + 1]; d = s[1:] * np.conj(s[:-1]); a = np.abs(d); a[a == 0] = 1
        q = d ** 4 / a ** 3; tight = abs(q.sum()) / a.sum()
        if best is None or tight > best[0]: best = (tight, float(np.angle(-q.sum())) / 4, d, s, float(t[on[0]] / fs))
    if best is None: return None
    _, turn, d, s, t0 = best
    step = (np.degrees(np.angle(d)) - np.degrees(turn)) % 360; k = (step // 90).astype(int); off = step - 90 * k - 45
    share = np.bincount(k, minlength=4) / len(k)
    return dict(turn=turn, steps=k, spread=float(np.sqrt(np.mean(off ** 2))), share=share, wobble=float(np.std(np.abs(s)) / np.mean(np.abs(s))), t0=t0)


def read_burst(z, fs):
    """One burst -> dict(rate, offset_hz, pi4, bits, symbols, spread) or None if it isn't DQPSK."""
    z = z[:MAX_SAMPLES]; c, width = _band(z, fs)
    if width <= 0: return None
    n = np.arange(len(z)); Z = np.fft.fft(z * np.exp(-2j * np.pi * c * n / fs)); f = np.abs(np.fft.fftfreq(len(z), 1 / fs))
    z = np.fft.ifft(Z * np.clip((0.75 * width - f) / (0.2 * width), 0, 1))
    env = np.abs(z); on = env > 0.1 * np.median(env)
    if np.std(env[on]) < 0.1 * np.mean(env[on]): return None             # constant level: FSK, not PSK
    best = None; Z = np.fft.fft(z)
    for r in _rates(z, fs, width):                                       # the usual receive filter: root raised cosine, roll-off 0.4
        q = _slice(np.fft.ifft(Z * np.cos(np.pi / 2 * np.clip((f / r - 0.3) / 0.4, 0, 1))), fs, r)
        # half the true rate also gives four groups (every other symbol), so the fastest rate that fits is the right one
        if q and q["spread"] < MAX_SPREAD and q["wobble"] < 0.25 and q["share"].min() > 0.08 and \
           (best is None or r > 1.2 * best[0] or (r > 0.8 * best[0] and q["spread"] < best[1]["spread"])): best = (r, q)
    if not best: return None
    r, q = best; pi4 = abs(np.degrees(q["turn"])) <= 22.5                 # which of the two it is follows from the carrier, which sits mid-spectrum
    turn, k = q["turn"], q["steps"]
    if not pi4: turn, k = (turn - np.pi / 4, (k + 1) % 4) if turn > 0 else (turn + np.pi / 4, k)
    return dict(rate=float(r), offset_hz=float(c + turn / (2 * np.pi) * r), pi4=bool(pi4), bits="".join(GRAY[k]), symbols=len(k) + 1, spread=round(q["spread"], 1), t0=q["t0"])


def read(y, fs, bw):
    """All DQPSK bursts in a stretch of samples: [dict(read_burst()..., start, n, cut)]; None if there are none."""
    B = sorted(bursts(y, fs, bw), key=lambda ab: ab[0] - ab[1])[:MAX_BURSTS]; out = []
    for a, b in sorted(B):
        r = read_burst(y[a:b], fs)
        if r: out.append(dict(r, start=a, n=b - a, cut=a < 4 * fs / bw or b > len(y) - 4 * fs / bw))
    return out or None
