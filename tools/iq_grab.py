#!/usr/bin/env python3
"""Grab raw I/Q captures for decoder development (stop airscan-capture first)."""
import os, sys, time, json, numpy as np
sys.path.insert(0, os.path.expanduser("~/air-scanner"))
from espsdr import ESPSDR
OUT = os.path.expanduser("~/air-scanner/data/iq"); os.makedirs(OUT, exist_ok=True)
RATE = {0: 80e6, 1: 40e6, 6: 16e6}
PLAN = [  # label, MHz, rate code, analog BW (MHz), count
    *[(f"wifi{c}_40", 2407 + 5 * c, 1, 22, 6) for c in (1, 6, 11)],
    *[(f"wifi{c}_16", 2407 + 5 * c, 6, 16, 10) for c in (1, 6, 11)],
    ("zb2420_16", 2420, 6, 12, 12), ("zb2450_16", 2450, 6, 12, 4), ("zb2475_16", 2475, 6, 12, 4),
    ("dectEU_16", 1889.5, 6, 16, 6), ("dectUS_16", 1925, 6, 16, 6),
    *[(f"n41_{f}_16", f, 6, 16, 3) for f in (2506, 2550, 2600, 2650)],
]
plan = [p for p in PLAN if len(sys.argv) < 2 or any(p[0].startswith(a) for a in sys.argv[1:])]
d = ESPSDR(os.environ.get("AIRSCAN_PORT", "/dev/ttyUSB0"), baud=230400, run_baud=None)
print(d.cmd("INFO")); d.cmd("GAIN MANUAL 60")
mp = os.path.join(OUT, "meta.json"); meta = json.load(open(mp)) if os.path.exists(mp) else {}
for lab, f, rc, bw, n in plan:
    d.cmd(f"BANDWIDTH {bw}"); d.cmd(f"FREQ {int(round(f))}") if float(f).is_integer() else d.cmd(f"FREQ {int(f)}")
    lo = int(f)
    for i in range(n):
        for _ in range(3):
            try:
                x, us = d.cap16(16380, rc); break
            except Exception as e:
                print("retry", lab, e); time.sleep(0.3); x = None
        if x is None: continue
        fn = f"{lab}_{i}.npy"; np.save(os.path.join(OUT, fn), x.astype(np.complex64))
        meta[fn] = dict(lo_mhz=lo, fs=RATE[rc], bw=bw, ts=time.time(), us=us)
        print(fn, lo, RATE[rc] / 1e6, "MS/s", f"rms {np.sqrt(np.mean(np.abs(x)**2)):.1f}", flush=True)
json.dump(meta, open(os.path.join(OUT, "meta.json"), "w"), indent=1)
d.cmd("BANDWIDTH 67")
