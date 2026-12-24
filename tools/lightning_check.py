#!/usr/bin/env python3
"""Replay a raw recording (cu8) through the lightning detector, as it is and with made-up flashes added to it.

    tools/lightning_check.py recording.cu8 [--fs 2400000] [--turn 10]

Says what the detector takes for lightning in noise that has none, and how strong a flash must be to stand out of it.
"""
import argparse, os, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from receivers import lightning as L


def flash(x, fs, t0, a, r):
    """A leader's impulses, then four return strokes; a: typical size of an impulse in 8-bit steps."""
    T = [t0 + np.sort(r.random(500)) ** 0.6 * 0.04]; A = [a * r.lognormal(-0.7, 0.6, 500)]; t = t0 + 0.04
    for _ in range(4):
        T += [t + np.abs(r.normal(0, 4e-4, 300)), t + r.random(60) * 0.02]; A += [a * r.lognormal(0.3, 0.6, 300), a * r.lognormal(-0.5, 0.6, 60)]
        t += r.uniform(0.03, 0.09)
    m = max(2, int(1.5e-6 * fs))
    for u, v in zip(np.concatenate(T), np.concatenate(A)):
        i = int(u * fs)
        if i + m < len(x): x[i:i + m] += v * (r.standard_normal(m) + 1j * r.standard_normal(m))


def run(x, fs):
    d = L.Detector(fs)
    for i in range(0, len(x), 131072): d.feed((np.clip(np.round(x[i:i + 131072].real), -128, 127) + 1j * np.clip(np.round(x[i:i + 131072].imag), -128, 127)).astype(np.complex64))
    return d.result()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file"); ap.add_argument("--fs", type=float, default=2.4e6); ap.add_argument("--turn", type=float, default=10)
    a = ap.parse_args(); n = int(a.turn * a.fs); raw = np.memmap(a.file, np.uint8, "r"); r = np.random.default_rng(1)
    found = {}
    for k in range(len(raw) // (2 * n)):
        b = np.asarray(raw[2 * k * n:2 * (k + 1) * n], np.float32) - 128; x = b[0::2] + 1j * b[1::2]
        res = run(x, a.fs); print(f"turn {k}: rms {np.sqrt(np.mean(np.abs(x) ** 2) / 2):.1f}", res)
        for amp in (6, 10, 16, 25, 40):
            y = x.copy(); t = r.uniform(1, a.turn - 2); flash(y, a.fs, t, amp, r)
            found.setdefault(amp, []).append(any(abs(f["ts"] - t) < 0.5 for f in run(y, a.fs)["flashes"]))
    for amp, v in found.items(): print(f"added flashes of {amp} steps: {sum(v)} of {len(v)} found")


if __name__ == "__main__":
    main()
