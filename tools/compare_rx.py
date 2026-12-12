import os
import sqlite3, numpy as np, time
c = sqlite3.connect(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "airscan.db"))
switch = c.execute("SELECT ts FROM events WHERE text LIKE '2.4 GHz now swept by ESP32-C5%' ORDER BY ts DESC LIMIT 1").fetchone()[0]
def stats(rows, label, tunings, dwell_ms):
    ts = np.array([r[0] for r in rows]); ff = np.array([r[1] for r in rows], float)
    gaps = np.diff(ts); gaps = gaps[gaps < 60]
    per_tune = ff / (tunings * 2)                      # each tuning runs a mean and a peak-hold SPEC
    rate = per_tune / (dwell_ms / 1000)
    print(f"{label}: {len(rows)} sweeps · median {np.median(ff):.0f} FFTs per 2.4 GHz sweep · {np.median(per_tune):.0f} FFTs per {dwell_ms} ms dwell "
          f"= {np.median(rate):.0f} FFTs/s while tuned · sweep every {np.median(gaps):.1f} s")
esp = c.execute("SELECT ts, ffts FROM sweeps WHERE ts BETWEEN ? AND ? AND ffts > 0 ORDER BY ts", (switch - 6 * 3600, switch - 60)).fetchall()
c5 = c.execute("SELECT ts, ffts FROM sweeps WHERE ts > ? AND ffts > 0 ORDER BY ts", (switch + 30,)).fetchall()
stats(esp, "ESP32 (CH340, 230 kbaud)", 2, 400)
stats(c5, "ESP32-C5 (native USB)   ", 3, 250)
