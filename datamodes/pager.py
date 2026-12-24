"""Pager transmitters: POCSAG (512, 1200, 2400 baud) and FLEX (1600 to 6400 bit/s).

Pages go out unencrypted and are often about patients or alarms, and US law protects them, so this deliberately reports only
the transmitter: its system, speed, and for POCSAG which pager numbers were called. The message words are checked for
errors and thrown away; nothing here returns their content."""
import numpy as np
from . import dsp
from .sonde import carriers

RANGES = [(152.0, 159.0), (454.0, 460.0), (929.0, 932.0)]
BW = 16e3
SYNC, IDLE = 0x7CD215D8, 0x7A89C197
FLEX_MARK = 0xA6C6AAAA
FLEX_MODES = {0x870C: (1600, 2), 0xB068: (1600, 4), 0x7B18: (3200, 2), 0xDEA0: (3200, 4), 0x4C7C: (3200, 4)}       # (symbols/s, levels)


def decode(x, fs, fc_mhz):
    C = dsp.Channeliser(x, fs); out = []
    for lo, hi in RANGES:
        if hi < fc_mhz - fs / 2e6 or lo > fc_mhz + fs / 2e6: continue
        for df in carriers(C, fc_mhz, lo, hi, 11e3, top=8):
            y, fo = C.channel(df, BW, 48e3); d = dsp.discriminate(y, fo); f = round(fc_mhz + df / 1e6, 4)
            ch = round(f / 0.0125) * 0.0125
            if abs(ch - f) < 0.004: f = round(ch, 4)                # licensed channels are 12.5 kHz apart
            for r in (pocsag(d, fo), flex(d, fo)):
                if r: out.append(dict(r, id=f"{f:.4f} MHz", freq=f))
    return out


def _words(bits, at, n):
    w = bits[at:at + 32 * n]; w = w[:len(w) // 32 * 32].reshape(-1, 32)
    return [int.from_bytes(np.packbits(r).tobytes(), "big") for r in w]


def pocsag(d, fs):
    """What a POCSAG transmitter sent in this stretch of FM: speed, pager numbers, counts."""
    best = None
    for baud in (512.0, 1200.0, 2400.0):
        s = dsp.movavg(d, fs / baud); lo, hi = np.percentile(s, [5, 95]); s = s - (lo + hi) / 2
        for bits, t0 in dsp.slices(s, fs, baud):
            for inv in (0, 1):
                b = bits ^ (1 - inv)                             # a 1 is the lower frequency
                called, words, bad, first = {}, 0, 0, None
                for i in dsp.find(b, dsp.bits_of(SYNC, 32), 1):
                    if first is None: first = i / baud + t0
                    for k, w in enumerate(_words(b, i + 32, 16)):
                        r = dsp.bch_fix(w, 1)
                        if r is None: bad += 1; continue
                        words += 1; w = r[0]
                        if w == IDLE or w >> 31: continue           # idle, or part of a message: counted, not kept
                        n = (w >> 13 & 0x3FFFF) << 3 | k // 2; called[n] = called.get(n, 0) + 1
                if words >= 12 and bad <= words / 4 and (best is None or words - bad > best[0]):
                    best = (words - bad, dict(model=f"POCSAG pager transmitter ({baud:.0f} baud)", t=round(first, 3), pagers=sorted(called)[:50], calls=sum(called.values()),
                                              summary=f"{sum(called.values())} page{'' if sum(called.values()) == 1 else 's'} to {len(called)} pager{'' if len(called) == 1 else 's'}" if called else "idle, no pages"))
    return best and best[1]


def flex(d, fs):
    """A FLEX frame's sync and frame information word: speed, and which of the 128 frames in the 4-minute cycle it is."""
    s = dsp.movavg(d, fs / 1600); got = {}
    for bits, t0 in dsp.slices(s - np.median(s), fs, 1600.0):
        for inv in (0, 1):
            b = bits ^ inv
            for i in dsp.find(b, dsp.bits_of(FLEX_MARK, 32), 1):
                if i < 16: continue
                a = int("".join(map(str, b[i - 16:i])), 2); m = next((v for k, v in FLEX_MODES.items() if bin(k ^ a).count("1") <= 1), None)
                w = _words(b ^ 1, i + 32 + 16 + 16, 1)                         # the inverted code, 16 dotting bits, then the word
                r = m and w and dsp.bch_fix(w[0], 1)
                if not r: continue
                v = int(dsp.bits_of(r[0] >> 11, 21)[::-1], 2)                # least significant bit first
                if (sum(v >> k & 15 for k in (0, 4, 8, 12, 16)) + (v >> 20)) & 15 != 15: continue
                got[(v >> 4 & 15, v >> 8 & 127)] = (m, i / 1600 + t0)
    if not got: return None
    (cyc, frm), (m, t) = sorted(got.items(), key=lambda e: e[1][1])[0]; rate = m[0] * (2 if m[1] == 4 else 1)
    return dict(model=f"FLEX pager transmitter ({rate} bit/s)", t=round(t, 3), cycle=cyc, frame=frm, frames=len(got),
                summary=f"{rate} bit/s, frame {frm} of 128 in cycle {cyc}")
