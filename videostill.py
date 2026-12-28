"""One still picture from analog video on the air: FPV drones, wireless cameras and video senders at 2.4 and 5.8 GHz. numpy only.

These send plain TV video (NTSC or PAL) as FM, some 16 MHz wide. An ESP32-C5 can't pass that on live, and even its own memory only
takes about 38% of the samples at 20 MS/s: 3072 of every 8192. But each piece comes with its place in the recording to the sample,
and TV repeats the picture 60 (50) times a second. So a quarter second holds about 15 fields, whose gaps fall in different places, and
together they show the whole picture.

  1. FM demodulation of every piece; everything above the brightness signal is filtered off (colour and sound carriers).
  2. Line rate: the pieces are laid over each other at every line length near NTSC's and PAL's. At the right one the sync pulse stands out.
  3. Field rate: the few lines around the vertical sync, where the level stays at the sync's, repeat every 262.5 (312.5) lines.
  4. Every sample then has a row and a column, and the picture is the mean of what falls on each pixel.

Both syncs have to be there, so nothing else on the air turns into a picture. It is black and white.
A piece is (first sample number, int8 array n x 2 of I and Q), as iqrec's stretches.
"""
import time
import numpy as np

RATE = 20.0                   # MS/s asked for: the signal needs about 16 MHz
SECONDS = 0.25                # what fits in the ESP32-C5's memory, about 15 fields
HALF_MHZ = 8.0                # half the width of what is recorded
US = 1e-6

# line (us), picture's start after the sync's edge and its length (us), half-lines in a field, half-lines of vertical sync, first row of the
# picture after the vertical sync's start and rows, sync depth as a share of black to white, (B, C) of the CCIR 405 pre-emphasis, width when shown 4:3
STANDARDS = {
    "NTSC": dict(line=63.5556, start=9.5, active=52.4, fields=(525, 524, 526), vs=6, top=36, rows=480, sync=40 / 100, emph=(1.306, 28.58), width=640),
    "PAL": dict(line=64.0, start=10.5, active=51.7, fields=(625, 624, 626), vs=5, top=45, rows=576, sync=43 / 100, emph=(0.4083, 10.21), width=768)}
OFF_PPM = 1000                # how far a camera's clock and the receiver's may be off together
BINS = 160                    # a line's profile while searching: 0.4 us each
MIN_SHARP = 8.0               # how far the best line length has to stand out from the others
MIN_FIELD = 0.5               # and the vertical sync, as a share of the sync's depth
CUT_MHZ = 3.0                 # brightness detail kept
BLOCK = 65536


def _filtered(x, fs, emph=None):
    """Low-pass a real signal; emph: undo that pre-emphasis too."""
    n = 1 << int(np.ceil(np.log2(len(x) + 64))); f = np.fft.rfftfreq(n, 1 / fs) / 1e6; m = x.mean()
    H = 0.5 + 0.5 * np.cos(np.pi * np.clip((f - CUT_MHZ) / 0.5, 0, 1))
    if emph: H = H * (1 + 1j * f * np.sqrt(emph[0])) / (1 + 1j * f * np.sqrt(emph[1])) * np.sqrt(10)
    return (np.fft.irfft(np.fft.rfft(x - m, n) * H, n)[:len(x)] + m * (np.sqrt(10) if emph else 1)).astype(np.float32)


def demodulate(pieces, fs, emph=None):
    """(sample numbers, frequency in MHz) of everything recorded, in order. Emphasis: see _filtered."""
    pieces = [(at, iq) for at, iq in pieces if len(iq) >= 256]
    if not pieces: return np.zeros(0, np.int64), np.zeros(0, np.float32)
    dc = sum(iq.sum(0, dtype=np.int64) for _, iq in pieces) / sum(len(iq) for _, iq in pieces); dc = np.complex64(dc[0] + 1j * dc[1])
    skip = int((3.0 if emph else 0.8) * US * fs); tail = int(0.8 * US * fs); T, V = [], []
    for at, iq in pieces:
        for o in range(0, max(1, len(iq) - skip - tail), BLOCK - skip - tail):
            p = iq[o:o + BLOCK]
            if len(p) < 2 * (skip + tail): break
            z = p[:, 0].astype(np.float32) + 1j * p[:, 1].astype(np.float32) - dc
            v = _filtered((np.angle(z[1:] * np.conj(z[:-1])) * (fs / 2e6 / np.pi)).astype(np.float32), fs, emph)[skip:-tail]
            T.append(np.arange(len(v), dtype=np.int64) + at + o + skip); V.append(v)
    return np.concatenate(T), np.concatenate(V)


def _fold(t, v, period, bins, t0=0.0):
    b = np.minimum((((t - t0) / period) % 1.0 * bins).astype(np.int64), bins - 1); n = np.bincount(b, minlength=bins)
    return np.bincount(b, v, bins) / np.maximum(n, 1)


def _coarse(t, v, k):
    """Means of k samples in a row, where all k are there."""
    i = np.arange(0, len(t) - k + 1, k); ok = t[i + k - 1] - t[i] == k - 1
    c = np.concatenate([[0.0], np.cumsum(v, dtype=np.float64)])
    return (t[i] + (k - 1) / 2)[ok], ((c[i + k] - c[i]) / k)[ok]


def line_period(t, v, fs):
    """(sharpness, standard, samples a line). The sharpness is how far the best line length stands out from all others, in their spread."""
    span = t[-1] - t[0]; best = (0.0, None, None); step = max(2.0, 2e-6 * fs / span * 1e6)          # between two tries the ends shift by 2 us, against a pulse of 4.7
    v = v - v.mean(); lim = 4 * v.std(); v = np.clip(v, -lim, lim)
    for name, S in STANDARDS.items():
        P = S["line"] * US * fs * (1 + np.arange(-OFF_PPM, OFF_PPM + step, step) * 1e-6)
        s = np.array([_fold(t, v, p, BINS).var() for p in P]); m = np.median(s)
        z = float((s.max() - m) / max(1.5 * np.median(np.abs(s - m)), 1e-12)); i = int(s.argmax())
        if z > best[0]: best = (z, name, P[i], s[i])
    if not best[1]: return 0.0, None, None
    fine = best[2] * (1 + np.linspace(-step, step, 41) * 1e-6); s = [_fold(t, v, p, BINS * 2).var() for p in fine]
    return best[0], best[1], float(fine[int(np.argmax(s))])


def _circ(p, w):
    """Mean of the w values from each place on, round the corner."""
    c = np.cumsum(np.concatenate([[0.0], p, p[:w]])); return (c[w:w + len(p)] - c[:len(p)]) / w


def find_sync(t, v, period, fs, sign):
    """The horizontal sync, when a higher frequency is brighter (sign 1) or darker (-1): dict(t0 (sample of its edge), sync, blank (levels), emph)."""
    n = int(round(period)); us = 1 / US / fs; at = lambda x: int(round(x / us)); p = sign * _fold(t, v, period, n)
    i = int(_circ(p, at(4.4)).argmin()); q = np.roll(p, at(3) - i)                   # the sync now starts about 3 us in
    sync, blank = float(q[at(4.5):at(7)].mean()), float(q[at(8.7):at(11.7)].mean())
    if blank <= sync: return None
    below = np.flatnonzero(q[:at(6)] > (sync + blank) / 2); edge = (below[-1] + 1) if len(below) else at(3)
    q = np.roll(q, -edge); sync, blank = float(q[at(1.5):at(4)].mean()), float(q[at(5.6):at(8.8)].mean())
    # pre-emphasis lets the pulse start deep and climb back
    return dict(t0=(i - at(3) + edge) % n, sync=sync, blank=blank, emph=bool(blank - q[:at(0.8)].min() > 1.3 * (blank - q[at(2.5):at(4)].mean())))


def find_field(t, v, period, S, y, sign):
    """The vertical sync: (how clear, half-lines in a field, half-line it starts at)."""
    u = (t - y["t0"]) / period * 2; k = np.floor(u).astype(np.int64); f = u - k; half = S["line"] / 2
    on = (f > 6 / half) & (f < 26 / half) & (k >= 0); k, w = k[on], sign * v[on]; best = (0.0, None, None)
    if not len(k): return best
    n = np.bincount(k); lv = np.bincount(k, w) / np.maximum(n, 1); have = np.flatnonzero(n)
    for F in S["fields"]:
        c = np.bincount(have % F, minlength=F); m = np.where(c > 0, np.bincount(have % F, lv[have], F) / np.maximum(c, 1), y["blank"])
        d = (y["blank"] - _circ(m, S["vs"])) / (y["blank"] - y["sync"]); j = int(d.argmax()); away = np.abs((np.arange(F) - j + F // 2) % F - F // 2) > S["vs"] + 1
        clear = float(min(d[j], 1.0) - max(d[away].max(), 0.0))
        if clear > best[0]: best = (clear, F, j)
    return best


def _stack(row, col, w, rows, cols):
    """(mean of what falls on each pixel, how many samples did)"""
    i = row * cols + col; n = np.bincount(i, minlength=rows * cols); return (np.bincount(i, w, rows * cols) / np.maximum(n, 1)).reshape(rows, cols), n.reshape(rows, cols)


def _fill(a, n):
    """Pixels nothing fell on, from the rows above and below."""
    a = np.where(n > 0, a, 0.0); have = (n > 0).astype(float)
    for _ in range(12):
        if have.all(): break
        s = np.zeros_like(a); c = np.zeros_like(a)
        for d in (1, 2):
            s[d:] += (a * have)[:-d] / d; c[d:] += have[:-d] / d; s[:-d] += (a * have)[d:] / d; c[:-d] += have[d:] / d
        new = (have == 0) & (c > 0); a[new] = s[new] / c[new]; have[new] = 1
    return a


def _blocks(a, k=8):
    h, w = a.shape[0] // k * k, a.shape[1] // k * k; return a[:h, :w].reshape(h // k, k, w // k, k).mean((1, 3))


def _wide(a, width):
    if a.shape[1] == width: return a
    x = (np.arange(width) + 0.5) * a.shape[1] / width - 0.5; i = np.clip(np.floor(x).astype(int), 0, a.shape[1] - 2); f = np.clip(x - i, 0, 1)
    return a[:, i] * (1 - f) + a[:, i + 1] * f


def decode(pieces, fs):
    """dict(found, why) and, when there is a picture: picture (uint8, rows x columns), standard, line_hz, field_hz, interlaced, inverted, emphasis,
    snr_db (black to white over the noise in one sample), fields (that went into it), covered_pct, moving."""
    t_start = time.time(); t, v = demodulate(pieces, fs); no = lambda why, **kw: dict(found=False, why=why, decode_s=round(time.time() - t_start, 1), **kw)
    if len(t) < 0.04 * fs * 0.3 or t[-1] - t[0] < 0.035 * fs: return no("the recording is too short: it takes at least two fields, 35 ms")
    tc, vc = _coarse(t, v, max(1, int(0.4 * US * fs)))
    sharp, name, period = line_period(tc, vc, fs)
    if sharp < MIN_SHARP: return no("no TV lines: nothing repeats 15,625 or 15,734 times a second", sharp=round(sharp, 1))
    S = STANDARDS[name]; best = (0.0,)
    for sign in (1, -1):
        y = find_sync(t, v, period, fs, sign)
        if y and (c := find_field(tc, vc, period, S, y, sign))[0] > best[0]: best = (c[0], c[1], c[2], y, sign)
    if best[0] < MIN_FIELD: return no(f"something repeats at {name}'s line rate, but there is no vertical sync, so it can't be put together", sharp=round(sharp, 1), field=round(best[0], 2))
    clear, F, j, y, sign = best; emph = y["emph"]
    if emph:
        t, v = demodulate(pieces, fs, S["emph"]); y = find_sync(t, v, period, fs, sign) or y
    # every sample's place: half-lines since the vertical sync are rows, since the second field's lines lie between the first one's
    u = (t - y["t0"]) / period; L = np.floor(u).astype(np.int64); us = (u - L) * S["line"]; h = 2 * L - j; field = h // F; row = h % F - S["top"]
    cols = int(min(S["width"], S["active"] * US * fs * 0.8)); col = np.floor((us - S["start"]) / S["active"] * cols).astype(np.int64)
    on = (row >= 0) & (row < S["rows"]) & (col >= 0) & (col < cols); porch = (us > 6) & (us < 8.6) & (row >= 0) & (row < S["rows"])
    white = (y["blank"] - y["sync"]) / S["sync"]; lv = (sign * v - y["blank"]) / white; noise = float(lv[porch].std()) or 1e-6
    row, col, lv, field = row[on], col[on], lv[on], field[on]; lvl, n = _stack(row, col, lv, S["rows"], cols); full = _fill(lvl, n); used = len(np.unique(field)); moving = False
    # if the scene moved meanwhile, the fewest fields that cover it are sharper than all of them, both kinds of line sharing a row
    ids = np.unique(field); mid = ids[len(ids) // 2]; covered = float((n > 0).mean()) * (1 if F % 2 else 2)
    for k in range(2, len(ids) - 1):
        near = (field >= mid - k // 2) & (field < mid - k // 2 + k); a, m = _stack(row[near] // 2, col[near], lv[near], S["rows"] // 2, cols); part = float((m > 0).mean())
        if part < 0.9 * min(1.0, covered): continue
        a = np.repeat(_fill(a, m), 2, 0); d = np.abs(_blocks(a) - _blocks(full))
        if (d > max(0.08, 2 * noise)).mean() > 0.03: full, used, moving, covered = a, k, True, part
        break
    top = float(np.clip(np.percentile(full, 99.5), 0.4, 1.3))
    return dict(found=True, why="", picture=np.clip(_wide(full, S["width"]) / top * 255, 0, 255).astype(np.uint8), standard=name, line_hz=round(fs / period, 1), field_hz=round(2 * fs / period / F, 2),
                interlaced=bool(F % 2), inverted=sign < 0, emphasis=emph, snr_db=round(-20 * float(np.log10(noise)), 1), fields=int(used), moving=moving,
                covered_pct=round(100 * min(1.0, covered), 1),
                sharp=round(sharp, 1), field=round(clear, 2), decode_s=round(time.time() - t_start, 1))
