"""Bench test for the C5 SNIFF command: SDR before, sniff 2.4 + 5 GHz channels, SDR after."""
import os
import sys, time, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR, spec_run
port = sys.argv[1]; chans = [int(c) for c in sys.argv[2:]] or [6, 36, 149]
d = ESPSDR(port, run_baud=None); d.s.timeout = 15
print(d.cmd("INFO")); print(d.cmd("CAPS"))
d.cmd("GAIN MANUAL 65"); d.cmd("BANDWIDTH 48")
def spec(lo):
    d.cmd(f"FREQ {lo}"); fr = spec_run(d, 300, 0, 256, 0)[2]; m = np.mean([f[3] for f in fr], 0)
    return np.percentile(m[10:246], 10), np.median(m[10:246])
print("SDR before: 5210 floor/median %.1f/%.1f   2445 %.1f/%.1f" % (*spec(5210), *spec(2445)))
for ch in chans:
    t = time.time(); d.s.write(f"SNIFF {ch} 1500\n".encode()); lines = []
    while True:
        ln = d.s.readline().decode(errors="replace").strip()
        if not ln: print("  (timeout)"); break
        lines.append(ln)
        if ln.startswith("SNIFFEND") or ln.startswith("ERR"): break
    print(f"--- SNIFF {ch}: {len(lines)} lines in {time.time()-t:.1f} s")
    for ln in lines:
        if ln[0] in "TS" or ln.startswith("ERR") or ln.startswith("SNIFFEND"): print("  ", ln)
    bs = [l for l in lines if l.startswith("B ")]; ad = sorted([l for l in lines if l.startswith("A ")], key=lambda l: -int(l.split()[3]))
    for l in bs[:8]:
        p = l.split(); ssid = bytes.fromhex(p[13]).decode(errors="replace") if p[13] != "-" else "-"
        print(f"   BSS {p[1]} rssi {p[2]}/{p[3]} beacons {p[4]} ch {p[5]} ht2 {p[6]} vht w{p[7]} c{p[8]}/{p[9]} he {p[10]} color {p[11]} ssid {ssid!r}")
    for l in ad[:8]: print("   ", l)
print("SDR after:  5210 floor/median %.1f/%.1f   2445 %.1f/%.1f" % (*spec(5210), *spec(2445)))
x, us = d.cap16(16380, 2); print("CAP16 after sniff ok:", len(x), "samples,", us, "us")
d.close()
