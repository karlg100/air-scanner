import os
import sqlite3, numpy as np, time
c = sqlite3.connect(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "airscan.db"))
rows = c.execute("SELECT ts, mean, max FROM band_sweeps WHERE band='wifi5' ORDER BY ts DESC LIMIT 20").fetchall()
M = np.stack([np.frombuffer(r[1], np.float16).astype(float) for r in rows]); X = np.stack([np.frombuffer(r[2], np.float16).astype(float) for r in rows])
f = 5150 + np.arange(M.shape[1]) * 0.3125; los = np.arange(5170, 5891, 40)
off = f - los[np.abs(f[:, None] - los[None]).argmin(1)]
m10 = np.percentile(M, 10, 0); x50 = np.median(X, 0)
print(len(rows), "sweeps")
print("offset from LO  -> 10th-pct mean level (quietest sweeps) / median peak-hold, averaged over all 19 tunings")
for a in np.arange(-20, 20, 2.5):
    sel = (off >= a) & (off < a + 2.5)
    print(f"  {a:+5.1f}..{a+2.5:+5.1f} MHz: {np.median(m10[sel]):5.1f} / {np.median(x50[sel]):5.1f}")
print("per channel: quiet mean / median peak-hold")
for ch in [36,40,44,48,52,56,60,64,100,104,108,112,116,120,124,128,132,136,140,144,149,153,157,161,165,169,173,177]:
    sel = np.abs(f - (5000 + 5 * ch)) <= 8
    print(f"  ch {ch:3d}: {np.median(m10[sel]):5.1f} / {np.median(x50[sel]):5.1f}")
