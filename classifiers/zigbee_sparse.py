"""Zigbee and Thread networks that a sweep catches only sometimes: 2 MHz wide bursts centred on an 802.15.4 channel.
Counted sweep by sweep, and against the gaps between channels, where Bluetooth and Wi-Fi land just as often."""
import numpy as np

ORDER = 40
OVER = 8.0


def applies(c):
    return c.inside(2405, 2480) and c.step <= 0.4 and c.f[-1] - c.f[0] >= 10


def _seen(c, fc):
    s = c.g.sl(fc - 0.9, fc + 0.9)
    ring = np.concatenate([c.X[:, c.g.sl(fc - 4.5, fc - 2.2)], c.X[:, c.g.sl(fc + 2.2, fc + 4.5)]], 1)
    return (c.X[:, s] - np.median(ring, 1)[:, None] >= OVER).mean(1) >= 0.8          # wider than a 1 MHz Bluetooth hop


def find(c):
    from classify import ZIGBEE_CH, BLE_ADV
    out = []
    for k, fc in ZIGBEE_CH.items():
        if not c.g.has(fc - 4.5, fc + 4.5) or any(abs(fc - b) < 1.5 for b in BLE_ADV.values()): continue
        if c.is_claimed(fc - 1, fc + 1) and any(d["kind"] == "zigbee" and d["lo"] <= fc <= d["hi"] for d in c.dets): continue
        beside = [fc + d for d in (-2.5, 2.5) if c.g.has(fc + d - 4.5, fc + d + 4.5)]
        if not beside: continue                                      # the range ends too close to tell it from Bluetooth
        on = _seen(c, fc); off = max(_seen(c, x).mean() for x in beside)
        seen = float(on.mean())
        if on.sum() < 3 or seen < 0.04 or seen < 3 * off: continue
        out.append(c.det("zigbee", f"Zigbee / Thread ch {k}?", fc - 1, fc + 1, "likely" if seen >= 0.15 else "possible",
                         f"2 MHz wide bursts centred on {fc:.0f} MHz (802.15.4 ch {k}) in {seen * 100:.0f}% of sweeps, and only {off * 100:.0f}% beside it",
                         seen_pct=round(seen * 100)))
    return out
