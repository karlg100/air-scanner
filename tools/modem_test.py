import os
import sys, time, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR
import modem
d = ESPSDR(sys.argv[1], run_baud=None); d.s.timeout = 5
print(d.cmd("INFO"))
t = time.time(); sv = modem.survey(d, 250); print(f"survey: {len(sv)} channels in {time.time()-t:.1f} s")
for c in sv:
    if c.get("error"): print("  ch", c["channel"], "ERR", c["error"]); continue
    T = c["totals"]
    if not T["frames"]: continue
    nets = ", ".join(f"{b['ssid'] or '(hidden)'} {b['width']}MHz/{b['block']} {b['rssi']}dBm c{b['color']}" for b in c["bss"])[:200]
    print(f"  ch {c['channel']:3d}: {T['frames']:4d} frames, {len(c['bss'])} BSS, {len(c['addrs'])} addrs, nf {T['noise_floor']} | {nets}")
d.cmd("GAIN HARDWARE")
t = time.time(); run = modem.capsniff(d, int(sys.argv[2]) if len(sys.argv) > 2 else 6, 16); t1 = time.time() - t
t = time.time(); L = modem.label_bursts(run); t2 = time.time() - t
print(f"capsniff: {len(run['captures'])} captures, {len(run['frames'])} frames in {t1:.1f} s; labelling {t2:.1f} s")
print(f"  bursts {L['bursts']}, matched {len(L['matched'])}, unclaimed {len(L['unclaimed'])}, offset {L['offset_us']} (quality {L['offset_quality']})")
for m in L["matched"][:10]: print("   M", m["frame"], m["phy"], m["addr"], m["rssi"], "dBm |", m["dur_us"], "us", m["bw_mhz"], "MHz", m["shape"][:20])
for u in L["unclaimed"][:8]: print("   U", u["dur_us"], "us", u["bw_mhz"], "MHz", u["snr_db"], "dB", u["shape"][:30])
d.cmd("GAIN MANUAL 65"); d.close()
