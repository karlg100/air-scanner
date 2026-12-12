"""Is the C5's on-chip FFT mirrored? Tune near the Pi's own Wi-Fi channel, make the Pi transmit, see which side lights up."""
import os
import sys, time, json, sqlite3, subprocess, threading, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR, spec_run
db = sqlite3.connect(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "airscan.db"))
L = json.loads(db.execute("SELECT value FROM meta WHERE key='pi_link_now'").fetchone()[0]); fc = L["freq"]
print("Pi Wi-Fi on", L.get("channel"), fc, "MHz")
gw = subprocess.run("ip route | awk '/default/{print $3; exit}'", shell=True, capture_output=True, text=True).stdout.strip()
d = ESPSDR(sys.argv[1], run_baud=None); print(d.cmd("INFO")); d.cmd("GAIN MANUAL 45"); d.cmd("BANDWIDTH 0")
lo = int(fc) + int(sys.argv[2]) if len(sys.argv) > 2 else int(fc) - 15
d.cmd(f"FREQ {lo}")
res = {}
for label in ("quiet", "pi transmitting"):
    th = None
    if label != "quiet":
        th = threading.Thread(target=lambda: subprocess.run(f"sudo ping -f -s 1400 -c 4000 {gw}", shell=True, capture_output=True)); th.start(); time.sleep(0.3)
    fr = spec_run(d, 800, 0, 256, 1, mirror=False)[2]
    res[label] = np.max([f[3] for f in fr], axis=0)
    if th: th.join()
diff = res["pi transmitting"] - res["quiet"]
ax = (np.arange(256) - 128) * 80 / 256
def side(x):
    pos = x[(ax > 5) & (ax < 25)].mean(); neg = x[(ax < -5) & (ax > -25)].mean(); return pos, neg
p, n = side(diff)
print(f"LO {lo} MHz; Pi signal expected at {fc - lo:+.0f} MHz offset")
print(f"increase while Pi transmits: +side {p:.1f} dB, -side {n:.1f} dB")
print("UNMIRRORED (as FFT gives it) puts the Pi on the", "+" if p > n else "-", "side ->", "no mirror needed" if (p > n) == (fc > lo) else "MIRRORED, flip like the ESP32")
d.close()
