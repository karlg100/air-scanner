from espsdr import ESPSDR, spec_run, freq_axis
import numpy as np, time
d = ESPSDR(baud=230400, run_baud=None)
d.cmd("GAIN MANUAL 60"); d.cmd("BANDWIDTH 67")
out = {}
for lo in (1905, 2442, 2521, 2571, 2621, 2671):
    t = time.time(); r = d.cmd(f"FREQ {lo}"); dt = time.time() - t
    fr0 = spec_run(d, 1500, 0, 256, 0)[2]; fr1 = spec_run(d, 1500, 0, 256, 1)[2]
    m = 10*np.log10((10**(np.array([f[3] for f in fr0])/10)).mean(0)); x = np.array([f[3] for f in fr1]).max(0)
    inb = slice(128-80, 128+80)   # +-25 MHz
    print(f"LO {lo}: {r} tune {dt:.2f}s frames {len(fr0)}/{len(fr1)} mean p10 {np.percentile(m[inb],10):.1f} p90 {np.percentile(m[inb],90):.1f} max {x[inb].max():.1f}", flush=True)
    out[f"m{lo}"] = m; out[f"x{lo}"] = x; out[f"f{lo}"] = freq_axis(lo, 80e6, 256)
np.savez("ext.npz", **out); d.close()
