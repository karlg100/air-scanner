"""Mirror check: correlate on-chip SPEC (256 bins, 80 MS/s) with the PSD of a raw CAP16 capture at the same LO."""
import os
import sys, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR, spec_run
d = ESPSDR(sys.argv[1], run_baud=None); print(d.cmd("INFO")); d.cmd("GAIN MANUAL 40"); d.cmd("BANDWIDTH 0")
for lo in [int(x) for x in sys.argv[2:]] or [2445]:
    d.cmd(f"FREQ {lo}")
    S, R = [], []
    for rep in range(4):
        fr = spec_run(d, 300, 0, 256, 0, mirror=False)[2]
        S.append(np.mean([10 ** (f[3] / 10) for f in fr], axis=0))
        x, _ = d.cap16(16380, 0); x = x - x.mean()
        seg = x[: (len(x) // 256) * 256].reshape(-1, 256) * np.hanning(256)
        R.append(np.fft.fftshift((np.abs(np.fft.fft(seg, axis=1)) ** 2).mean(0)))
    s = 10 * np.log10(np.mean(S, 0)); r = 10 * np.log10(np.mean(R, 0) + 1e-9)
    keep = np.r_[20:120, 137:236]                          # inside the analog filter, away from DC
    s_m = np.roll(s[::-1], 1)                              # ESP32-style flip (k -> N-k)
    c0 = np.corrcoef(s[keep], r[keep])[0, 1]; c1 = np.corrcoef(s_m[keep], r[keep])[0, 1]
    print(f"LO {lo}: corr as-is {c0:+.2f}, flipped {c1:+.2f} ->", "MIRRORED" if c1 > c0 else "not mirrored")
d.close()
