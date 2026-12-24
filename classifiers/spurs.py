"""Steady lines made by crystals, not transmitters: harmonics of the receiver's own reference, and of the other
receivers' boards sitting next to it."""
import numpy as np

ORDER = 10


def applies(c):
    return bool(c.xtals) and c.step <= 0.05


def find(c):
    S = c.stats; out = []
    for i, x in enumerate(c.xtals):
        for k in range(max(1, int(np.ceil(c.f[0] / x))), int(c.f[-1] // x) + 1):
            f = k * x; tol = max(1.5 * c.step, f * 8e-6)
            s = c.g.sl(f - tol, f + tol)
            if s.stop <= s.start: continue
            j = s.start + int(np.argmax(S.level[s]))
            if S.level[j] < S.level_thr or S.quiet[j] < S.level[j] - 4: continue
            a = b = j
            while a > 0 and S.level[a - 1] > S.level[j] - 10 and S.level[a - 1] > S.level_thr: a -= 1
            while b < len(c.f) - 1 and S.level[b + 1] > S.level[j] - 10 and S.level[b + 1] > S.level_thr: b += 1
            if (b - a + 1) * c.step > max(0.06, 5 * c.step): continue           # too wide for a crystal line
            if c.lines[j]: continue                                  # two crystals can share a harmonic
            c.lines[max(0, a - 1):b + 2] = True
            own = i == 0
            out.append(c.det("spur", "Receiver's own spur (ignore)" if own else f"Spur from a {x:g} MHz crystal nearby (ignore)",
                             c.f[a] - c.step / 2, c.f[b] + c.step / 2, "high" if own else "likely",
                             f"steady narrow line {S.level[j]:.0f} dB over its surroundings at {c.f[j]:.3f} MHz, {k} x {x:g} MHz: a harmonic of "
                             + ("this receiver's own crystal" if own else "another receiver board's crystal"), claims=False))
    return out
