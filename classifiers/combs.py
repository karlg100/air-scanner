"""Evenly spaced steady lines: the harmonics of a switching supply, or of a clock. One finding for the whole comb, so
its teeth aren't listed as a dozen separate carriers and what's left over is worth reading."""
import numpy as np

ORDER = 20
MIN_TEETH = 6


def applies(c):
    return len(c.f) >= 64 and c.f[-1] > 65          # HF has its own detector (classify.hf_comb), which knows broadcast grids


def teeth(f, lev, step, smin, smax):
    """The spacing that puts the most lines on one grid: (spacing, indices of the lines on it) or None. A denser grid
    catches lines by luck, so a spacing is scored on lines caught beyond what chance would give, and on how many of
    its slots are filled."""
    best = None
    n = len(f)
    if n < MIN_TEETH: return None
    order = np.argsort(-lev)[:12]                    # start from the strongest lines: weak ones may be ripple
    cands = set()
    for i in order:
        d = np.abs(f - f[i])
        for m in (1, 2, 3):
            cands |= {round(float(x) / m, 5) for x in d if smin <= x / m <= smax}
    for sp0 in cands:
        for i in order[:4]:
            sp, f0 = sp0, f[i]
            for _ in range(3):
                k = np.round((f - f0) / sp); on = np.abs(f - f0 - k * sp) <= step * 0.8
                if len(np.unique(k[on])) < 4: break
                A = np.vstack([k[on], np.ones(on.sum())]).T
                sp, f0 = np.linalg.lstsq(A, f[on], rcond=None)[0]
                if not smin <= sp <= smax: break
            else:
                k = np.round((f - f0) / sp); on = np.abs(f - f0 - k * sp) <= step * 0.8
                u = np.unique(k[on])
                if len(u) < MIN_TEETH: continue
                fill = len(u) / (u[-1] - u[0] + 1)
                luck = n * min(1.0, 1.6 * step / sp)
                score = len(u) - 2 * luck
                if fill >= 0.6 and score >= 4 and (best is None or score * fill > best[0]): best = (score * fill, float(sp), np.flatnonzero(on))
    return best and best[1:]


def find(c):
    S = c.stats; out = []; used = np.zeros(len(c.f), bool)
    lev = S.level
    pk = [i for i in range(1, len(lev) - 1) if lev[i] >= max(1.0, 5 * S.sigma) and lev[i] == lev[max(0, i - 2):i + 3].max()
          and S.quiet[i] >= lev[i] - 4]
    for _ in range(3):                               # up to three different supplies in one band
        p = np.array([i for i in pk if not used[i] and not c.lines[i] and not c.is_claimed(c.f[i] - c.step / 2, c.f[i] + c.step / 2)], int)
        if len(p) < MIN_TEETH: break
        r = teeth(c.f[p], lev[p], c.step, max(6 * c.step, 0.003 if c.step < 0.05 else 0), (c.f[-1] - c.f[0]) / (MIN_TEETH - 1))
        if not r: break
        sp, on = r
        if c.chan and abs(sp / c.chan - round(sp / c.chan)) < 0.02: break    # stations on their channel grid
        t = p[on]
        for i in t:
            a = b = i
            while a > 0 and lev[a - 1] < lev[a] and lev[a - 1] > 1: a -= 1
            while b < len(lev) - 1 and lev[b + 1] < lev[b] and lev[b + 1] > 1: b += 1
            used[a:b + 1] = True
            c.lines[max(0, a - 1):b + 2] = True
        unit = f"{sp * 1000:.1f} kHz" if sp < 1 else f"{sp:.2f} MHz"
        top = t[np.argmax(lev[t])]
        out.append(c.det("comb", f"Interference: lines every {unit}", c.f[t[0]], c.f[t[-1]], "likely" if len(t) >= 10 else "possible",
                         f"{len(t)} steady lines {unit} apart, strongest {lev[top]:.0f} dB over its surroundings at {c.f[top]:.3f} MHz. "
                         + ("Harmonics of a switching power supply or a digital clock near the antenna: unplug chargers, LED drivers and "
                            "displays one at a time and watch it go" if sp < 1 else "Transmitters aren't spaced like this: it's a clock in the "
                            "receiver or in something beside it"),
                         claims=False, teeth=[round(float(c.f[i]), 4) for i in t]))
    return out
