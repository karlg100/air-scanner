"""Wide flat blocks with steep sides: cell towers' LTE and 5G downlinks. Looks at the whole band at once, because
measured against its own surroundings the middle of a wide block is just floor."""
import numpy as np
from . import runs

ORDER = 30
MIN_W = 0.6                                          # MHz: narrower than this is a channel, not a block
CELL = ("Cellular", "LTE", "downlink")


def applies(c):
    return c.f[-1] - c.f[0] >= 3 and c.chan < 1 and c.band not in ("wifi", "wifi5", "dect", "n41") and c.f[0] > 400


def find(c):
    k = max(3, int(round(0.1 / c.step)) | 1)
    sm = np.convolve(np.pad(np.median(c.X, 0), k // 2, mode="edge"), np.ones(k) / k, "valid")
    ref = np.percentile(sm, 20); out = []
    for r in runs(np.flatnonzero(sm - ref >= 4), max(2, int(0.05 / c.step))):
        w = len(r) * c.step
        if w < MIN_W: continue
        h = float(np.median(sm[r]) - ref); e = max(k, int(round(0.15 / c.step)))
        # a step up at each side that isn't the band's edge; a slope is the antenna or a filter, not a transmitter
        sides = [None if r[0] <= e else sm[min(r[0] + e, len(sm) - 1)] - sm[r[0] - e],
                 None if r[-1] >= len(sm) - 1 - e else sm[max(r[-1] - e, 0)] - sm[r[-1] + e]]
        seen = [s for s in sides if s is not None]
        inner = sm[r[e:-e]] if len(r) > 3 * e else sm[r]
        if not seen or min(seen) < 0.6 * h or np.std(inner) > max(1.5, 0.2 * h): continue
        lo, hi = c.f[r[0]], c.f[r[-1]]; mid = (lo + hi) / 2
        hit = next((x for x in c.expected if x[0] <= mid <= x[1] and any(t in x[2] for t in CELL)), None)
        cut = " It runs past the edge of this band, so the carrier is wider than shown." if None in sides else ""
        out.append(c.det("cell", f"{hit[2]}" if hit else f"Wide flat signal · {w:.1f} MHz", lo, hi, "likely" if hit else "possible",
                         (f"{hit[3]}; " if hit and hit[3] else "") + f"flat block {w:.1f} MHz wide, {h:.0f} dB over the rest of the band, with steep sides.{cut}",
                         level_db=round(h, 1)))
    return out
