"""5 GHz channels that are only used now and then. The main 5 GHz logic compares typical levels, so a network that's
busy in a quarter of the sweeps, or loud for ten seconds, never registers there."""
import numpy as np

ORDER = 40
OVER = 10.0


def applies(c):
    return c.band == "wifi5"


def find(c):
    from classify import CH5, FC5, BLOCKS5, DFS5, _unii
    ref = float(np.percentile(np.median(c.X, 0), 15))
    occ, lvl = {}, {}
    for ch in CH5:
        fc = FC5(ch)
        if not c.g.has(fc - 9, fc + 9): continue
        P = c.X[:, c.g.sl(fc - 8, fc + 8)] - ref
        occ[ch] = (P > OVER).mean(1) >= 0.6                       # most of the channel lit: an OFDM packet, not a narrow signal
        lvl[ch] = np.median(P, 1)
    # a weak channel beside one that is far louder in the same sweep is that one leaking
    for ch in occ:
        for nb in (ch - 4, ch + 4):
            if nb in lvl: occ[ch] = occ[ch] & (lvl[nb] - lvl[ch] < 15)
    need = max(3, int(np.ceil(0.015 * c.n)))
    free = [ch for ch in occ if occ[ch].sum() >= need and not c.is_claimed(FC5(ch) - 9, FC5(ch) + 9)]
    out, used = [], set()
    for width in (160, 80, 40, 20):
        blocks = BLOCKS5[width] if width > 20 else [(ch, ch) for ch in occ]
        for a, b in blocks:
            chs = [ch for ch in CH5 if a <= ch <= b]
            if any(ch not in free or ch in used for ch in chs): continue
            any_ = np.logical_or.reduce([occ[ch] for ch in chs])
            if width > 20:
                # A sweep listens to 40 MHz at a time, so the parts of a wide channel are never caught in the same instant.
                # They should be busy equally often, and equally loud. The primary carries the beacons too: leave it out.
                rate = {ch: float(occ[ch].mean()) for ch in chs}; loud = {ch: float(np.median(lvl[ch][occ[ch]])) for ch in chs}
                rest = sorted(chs, key=rate.get)[:-1] if width > 40 else chs
                if min(rate[ch] for ch in rest) < 0.4 * max(rate[ch] for ch in rest) or np.ptp([loud[ch] for ch in rest]) > 10: continue
            used |= set(chs); prim = max(chs, key=lambda ch: occ[ch].sum()); seen = float(any_.mean()); lv = float(np.median(np.concatenate([lvl[ch][occ[ch]] for ch in chs])))
            lab = f"Wi-Fi {width} MHz · ch {a}–{b}" if width > 20 else f"Wi-Fi ch {a} · 20 MHz"
            dfs = any(ch in DFS5 for ch in chs)
            out.append(c.det("wifi", lab + (" · now and then" if seen < 0.25 else ""), FC5(a) - 10, FC5(b) + 10, "likely" if width == 20 and any_.sum() >= 4 else "possible",
                             f"{width} MHz of packets in {seen * 100:.0f}% of sweeps, about {lv:.0f} dB over the quiet channels when it's there. "
                             f"{_unii(a)}{', DFS' if dfs else ''}. " + (f"Its 20 MHz parts are busy about equally often and equally loud; primary channel probably {prim}. " if width > 20 else "")
                             + "A network that's mostly idle, or a device sending in short spells",
                             channel=prim, width=width, channels=chs, dfs=dfs, level_db=round(lv, 1), seen_pct=round(seen * 100)))
    return out
