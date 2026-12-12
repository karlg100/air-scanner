import os
import sys, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR, spec_run
d = ESPSDR(sys.argv[1], run_baud=None); d.cmd("BANDWIDTH 48")
for lo in (5210, 5530, 5770, 2445):
    d.cmd(f"FREQ {lo}")
    for g in (20, 35, 50, 65, 80):
        d.cmd(f"GAIN MANUAL {g}")
        m = np.mean([f[3] for f in spec_run(d, 300, 0, 256, 0)[2]], 0)
        x = np.max([f[3] for f in spec_run(d, 300, 0, 256, 1)[2]], 0)
        inb = np.r_[10:118, 139:246]
        print(f"LO {lo} gain {g}: floor {np.percentile(m[inb],10):5.1f}  mean {np.median(m[inb]):5.1f}  peak {x[inb].max():5.1f}  (max value {x.max():.1f})")
d.close()
