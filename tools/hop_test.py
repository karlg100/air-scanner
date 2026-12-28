"""Two-frequency recording of an ESP32-C5 (firmware with RECHOP), tried on a link that sends on two 5 GHz frequencies in turn.

    python3 tools/hop_test.py /dev/serial/by-id/... 5731 5787 [--period 4520] [--seconds 10] [--spi]

First it changes over by the clock alone, without a squelch: how long until a carrier stands still, and does the noise jump? Then it follows
the link: how many packets came on each frequency, and how many places for one stayed empty? Stop the scanner first."""
import argparse, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR, rec_join, rec_run


def runs(on, least):
    """(first, past the last) of every stretch of True at least that long."""
    e = np.flatnonzero(np.diff(np.r_[False, on, False].astype(int))).reshape(-1, 2); return e[e[:, 1] - e[:, 0] >= least]


def settling(d, hop, fs, code, seconds):
    """-> medians by time since the change: carrier (kHz, from its end value) and level without a signal (dB, likewise)."""
    B = 64; f, p, n = {}, {}, 0
    for _ in range(max(1, round(seconds / .4))):
        h, fr, e = rec_run(d, 400, code, 0, bits=4, hop=hop)
        if e["status"] != "ok" or e["lost"]: print("  ", json.dumps(e))
        n += e["hops"]; part = []
        for at, x, flags, _ in fr:                                     # one piece for each stay
            if part and (part[-1][1] ^ flags) & 2 == 0: part[-1][2].append(x)
            else: part.append((at, flags, [x]))
        for at, flags, xs in part[1:-1]:
            x = np.concatenate(xs); k = len(x) // B; x = x[:k * B].reshape(k, B); lv = 10 * np.log10((np.abs(x) ** 2).mean(1) + 1e-9); fl = np.percentile(lv, 25)
            y = np.fft.fft(x * np.hanning(B), 512); c = (np.fft.fftfreq(512, 1 / fs) * (np.abs(y) ** 2)).sum(1) / (np.abs(y) ** 2).sum(1)   # middle of the spectrum
            for a, b in runs(lv > fl + 9, 6):
                for i in range(a + 1, b - 1): f.setdefault((flags & 2, i), []).append(c[i])
            for i in np.flatnonzero(lv < fl + 3): p.setdefault((flags & 2, i), []).append(lv[i])
    for two in (0, 2):
        late = np.concatenate([v for (t, i), v in f.items() if t == two and i * B / fs > 1e-3] or [[np.nan]]); quiet = np.concatenate([v for (t, i), v in p.items() if t == two and i * B / fs > 1e-3] or [[np.nan]])
        print(f"  {'second' if two else 'first'} frequency: carrier {np.median(late) / 1e3:.0f} kHz off its middle (blocks spread {np.std(late) / 1e3:.0f}), quiet level {np.median(quiet):.1f} dB")
        print("   us after  carrier kHz (n)   quiet dB (n)")
        for i in [*range(0, 16), 20, 24, 32, 48]:
            a, b = f.get((two, i), []), p.get((two, i), []); print(f"   {i * B / fs * 1e6:7.0f}  {(np.median(a) - np.median(late)) / 1e3 if a else float('nan'):+8.0f} ({len(a):3d})  {np.median(b) - np.median(quiet) if b else float('nan'):+7.1f} ({len(b)})")
    print("  hops:", n, " cycles for one, at most:", e["hop_max"])


def following(d, hop, fs, code, seconds, bits):
    h, fr, e = rec_run(d, round(seconds * 1000), code, 6, bits=bits, hop=hop); print("  ", json.dumps(h)); print("  ", json.dumps(e)); got = {0: [], 2: []}
    for two in got:
        for at, x in rec_join([f for f in fr if f[2] & 2 == two]):
            if len(x) / fs > hop[2] * 1e-6: got[two].append((at / fs, len(x) / fs))
    t = np.array(sorted(a for v in got.values() for a, _ in v)); P = hop[1] * 1e-6
    for two, v in got.items():
        if v: print(f"  {'second' if two else 'first'} frequency: {len(v)} packets, {np.median([n for _, n in v]) * 1e6:.0f} us long (10 to 90 %: {np.percentile([n for _, n in v], 10) * 1e6:.0f} to {np.percentile([n for _, n in v], 90) * 1e6:.0f})")
        else: print("  nothing on the", "second" if two else "first", "frequency")
    if len(t) > 2: gaps = np.diff(t); steps = np.round(gaps / P); print(f"  {len(t)} packets in {t[-1] - t[0]:.2f} s, places for {(t[-1] - t[0]) / P + 1:.0f}; steps of 1, 2, 3, more periods: {[int((steps == k).sum()) for k in (1, 2, 3)] + [int((steps > 3).sum())]}; period {np.median(gaps[steps == 1]) * 1e6 if (steps == 1).any() else float('nan'):.1f} us")


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0]); a.add_argument("port"); a.add_argument("mhz", type=int); a.add_argument("mhz2", type=int)
    a.add_argument("--period", type=int, default=4520); a.add_argument("--packet", type=int, default=300); a.add_argument("--longest", type=int, default=1500); a.add_argument("--settle", type=int, default=200)
    a.add_argument("--seconds", type=float, default=10); a.add_argument("--rate", type=int, default=5, choices=(4, 5), help="5: 4 MS/s, 4: 8 MS/s"); a.add_argument("--gain", type=int); a.add_argument("--spi", action="store_true"); a = a.parse_args()
    d = ESPSDR(a.port); fs = {4: 8e6, 5: 4e6}[a.rate]
    if a.spi: import spilink; d.spi = spilink.find(d, print)
    if " RECHOP" not in d.cmd("CAPS"): sys.exit("this firmware has no RECHOP")
    d.cmd(f"FREQ {a.mhz}")
    if a.gain is not None: print(d.cmd(f"GAIN MANUAL {a.gain}"))
    print("Changing over every 3 ms:"); settling(d, (a.mhz2, 3000, 0, 0, 0), fs, a.rate, 4)
    for bits in (8, 4): print(f"Following the link, {bits} bits:"); following(d, (a.mhz2, a.period, a.packet, a.longest, a.settle), fs, a.rate, a.seconds, bits)
