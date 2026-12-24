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
    return d


def judge(d, over):
    L.OVER_DB = over; return d.result()


def bars(v):
    v = np.asarray(v, float); return "".join("▁▂▃▄▅▆▇█"[int(7.99 * a / max(v.max(), 1e-9))] for a in v)


def detail(d, f, x, fs):
    """What a cluster is made of: when in the 1 ms USB frame its impulses fall, how long they last, how level their spectrum is."""
    k = d.hit.shape[1]; a = int(round(f["ts"] / (k * d.hop))); h = d.hit[a:a + int(round(f["duration_s"] / (k * d.hop)))]
    at = np.flatnonzero(h.ravel()); runs = np.array([len(g) for g in np.split(at, np.flatnonzero(np.diff(at) > 1) + 1)])
    o = (at + a * k) * (L.N // 2); w = np.stack([x[i:i + L.N] for i in o if i + L.N <= len(x)]) * L._win
    p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(w, axis=1)) ** 2, 0))[L._keep] / np.median(np.stack(d.usual), 0)
    per = h.sum(1); on = np.flatnonzero(per)
    print(f"  at {f['ts']:.3f} s for {f['duration_s']} s, peak {f['peak_db']} dB: {len(on)} ms active, {len(runs)} impulses of median {np.median(runs):.0f}, 90% {np.percentile(runs, 90):.0f} looks")
    print("    moment in the millisecond", bars(h.sum(0).reshape(-1, k // 25 or 1).sum(1) if k % 25 == 0 else h.sum(0)), " spectrum dB", " ".join(f"{10 * np.log10(q.mean()):.0f}" for q in np.array_split(p, 8)))
    print("    first active ms:", " ".join(f"{m}:{','.join(map(str, np.flatnonzero(h[m])[:6]))}" for m in on[:14]))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("file"); ap.add_argument("--fs", type=float, default=2.4e6); ap.add_argument("--turn", type=float, default=10)
    ap.add_argument("--over", default=str(L.OVER_DB), help="margins over the noise to try, dB, comma separated")
    ap.add_argument("--detail", action="store_true", help="describe each cluster taken for a flash in the plain recording")
    a = ap.parse_args(); n = int(a.turn * a.fs); raw = np.memmap(a.file, np.uint8, "r"); r = np.random.default_rng(1); overs = [float(o) for o in a.over.split(",")]
    found, false = {}, {o: 0 for o in overs}
    for k in range(len(raw) // (2 * n)):
        b = np.asarray(raw[2 * k * n:2 * (k + 1) * n], np.float32) - 128; x = b[0::2] + 1j * b[1::2]
        d = run(x, a.fs); base = {o: judge(d, o) for o in overs}
        for o in overs: false[o] += len(base[o]["flashes"])
        res = judge(d, overs[0]); print(f"turn {k}: rms {np.sqrt(np.mean(np.abs(x) ** 2) / 2):.1f}", res, flush=True)
        if a.detail:
            for f in res["flashes"]: detail(d, f, x, a.fs)
        for amp in (6, 10, 16, 25, 40):
            y = x.copy(); t = r.uniform(1, a.turn - 2); flash(y, a.fs, t, amp, r); e = run(y, a.fs)
            for o in overs:                                   # it overlaps the added one, and wasn't there without it
                old = {(f["ts"], f["duration_s"]) for f in base[o]["flashes"]}
                found.setdefault((o, amp), []).append(any(f["ts"] < t + 0.3 and f["ts"] + f["duration_s"] > t and (f["ts"], f["duration_s"]) not in old for f in judge(e, o)["flashes"]))
    for o in overs:
        print(f"margin {o} dB: {false[o]} flashes in the plain recording; added ones found:", ", ".join(f"{amp} steps {sum(v)}/{len(v)}" for (q, amp), v in found.items() if q == o))


if __name__ == "__main__":
    main()
