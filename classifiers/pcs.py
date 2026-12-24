"""US phones in the DECT band: the PCS uplink (band 2/25, 1850-1915 MHz) and the bottom of its downlink (1930 MHz up)."""
import numpy as np

ORDER = 60


def applies(c):
    return c.region == "US" and c.inside(1850, 1995) and c.step > 0.1


def find(c):
    out = []
    xm = np.median(c.X, 0); ref = float(np.percentile(xm, 10))
    hi90 = np.percentile(c.X, 90, 0)
    s = c.g.sl(1880, 1915)
    if s.stop - s.start > 20:
        up = np.convolve(xm[s] - ref, np.ones(16) / 16, "same") >= 5
        if up.mean() >= 0.2:
            i = np.flatnonzero(up); lo, hi = c.f[s][i[0]], c.f[s][i[-1]]
            out.append(c.det("cell", "Phones transmitting (PCS band 2/25 uplink)", lo, hi, "possible",
                             f"bursts across {lo:.0f}–{hi:.0f} MHz, typically {float(np.median(xm[s][i]) - ref):.0f} dB over the quiet part of the band and "
                             f"{float(np.median(hi90[s][i]) - ref):.0f} dB in the busiest sweeps. In the US these frequencies are phones sending to a tower, not DECT", claims=False))
    return out
