"""CAPSNIFF experiment: raw I/Q captures while the C5's Wi-Fi modem decodes frames on the same channel. Can bursts be
matched to decoded frames by time?"""
import os
import sys, time, zlib, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from espsdr import ESPSDR
import burstclass
port, ch, caps = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 20
RATE, FS = 2, 20e6
d = ESPSDR(port, run_baud=None); d.s.timeout = 20
d.cmd("GAIN HARDWARE")
d.s.write(f"CAPSNIFF {ch} {caps} {RATE}\n".encode())
head = d.s.readline().decode().strip(); print(head)
if not head.startswith("CAPSNIFF"): sys.exit(1)
cs, frames = [], []
while True:
    ln = d.s.readline().decode(errors="replace").strip()
    if not ln: print("timeout"); break
    if ln.startswith("CS "):
        q = ln.split(); rec = dict(i=int(q[1]), t0=int(q[2]), el=int(q[3]), frames=int(q[4]), ok=int(q[5]), during=int(q[6]) if len(q) > 6 else -1)
        if rec["ok"]:
            dh = d.s.readline().decode().split(); n, crc = int(dh[1]), int(dh[2], 16)
            raw = d.read_exact(n * 2)
            rec["crc_ok"] = zlib.crc32(raw) == crc
            a = np.frombuffer(raw, np.int8).astype(np.float32).reshape(-1, 2); rec["x"] = a[:, 0] - 1j * a[:, 1]
        cs.append(rec)
    elif ln.startswith("F "):
        p = ln.split(); frames.append(dict(cb=int(p[1]), rx=int(p[2]), rssi=int(p[3]), fmt=int(p[4]), st=int(p[5]), len=int(p[6]), fc=int(p[7], 16), a1=p[8], a2=p[9]))
    elif ln.startswith("FEND"): print(ln)
    elif ln.startswith("CAPSNIFFEND") or ln.startswith("ERR"): print(ln); break
d.close()
ok = [c for c in cs if c.get("ok") and c.get("crc_ok")]
print(f"captures: {len(cs)} ({len(ok)} good) · frames decoded by the modem: {len(frames)} ({sum(f['st']==0 for f in frames)} with good FCS)")
# 1) did the modem keep receiving during captures?
el = np.array([c["el"] for c in cs]); print(f"capture duration median {np.median(el):.0f} us (16380 samples @20 MS/s = 819 us of air)")
fr = np.array([c["frames"] for c in cs]); 
if len(fr) > 2: print("frames counted between captures:", np.diff(fr).tolist())
# clock relation: rx timestamp vs callback time
cb = np.array([f["cb"] for f in frames], float); rx = np.array([f["rx"] for f in frames], float)
if len(frames) > 5:
    off = cb - rx; print(f"cb - rx_ts: median {np.median(off):.0f} us, spread (p10..p90) {np.percentile(off,10):.0f}..{np.percentile(off,90):.0f} us")
    rx_off = np.median(off)
else: rx_off = 0
print("frames the modem delivered while each ~0.85 ms capture ran:", [c["during"] for c in cs])
# 2+3) the frame clock (rx_ts, MAC us) and the capture clock (esp_timer us) differ by a constant. For every (frame, burst)
# pair in the same capture, rx_ts - (capture start + burst time) is that constant if the pair is the same packet.
pairs_s, pairs_e, nb, PE = [], [], [], []
for c in ok:
    inv = burstclass.burst_inventory(c["x"], FS, 0.0, rf_mhz=2407 + 5 * ch if ch <= 14 else 5000 + 5 * ch)
    bursts = [b for b in inv["bursts"] if b["dur_us"] >= 10]; nb.append(len(bursts))
    near = [f for f in frames if c["t0"] - 4000 <= f["cb"] <= c["t0"] + c["el"] + 7000]
    for f in near:
        for b in bursts:
            pairs_s.append(f["rx"] - (c["t0"] + b["at_us"])); pairs_e.append(f["rx"] - (c["t0"] + b["at_us"] + b["dur_us"])); PE.append((f, b, c["i"]))
print("bursts per capture:", nb)
for name, pr in (("frame stamp vs burst START", pairs_s), ("frame stamp vs burst END", pairs_e)):
    if len(pr) < 5: print(name, ": too few pairs"); continue
    a = np.array(pr); lo, hi = a.min(), a.max()
    h, e = np.histogram(a, bins=np.arange(lo, hi + 20, 10))
    k = np.argmax(h); bg = max(np.mean(h), 0.5)
    print(f"{name}: {len(a)} pairs; best 10 us bin {e[k]:.0f} holds {h[k]} (mean bin {np.mean(h):.2f}) -> {'MATCH' if h[k] >= max(5, 8 * bg) else 'no clear match'}")
    # how many frames land within 20 us of that offset
    best = e[k] + 5; print("   pairs within ±20 us of it:", int((np.abs(a - best) <= 20).sum()))
    if "END" in name:
        FMT = {0: "11b", 1: "11a/g", 2: "HT", 3: "VHT", 4: "HE-SU", 5: "HE-MU", 6: "HE-ER", 7: "HE-TB"}
        seen = set()
        for (f, b, ci), v in sorted(zip(PE, a), key=lambda t: t[0][2]):
            if abs(v - best) <= 20 and id(f) not in seen:
                seen.add(id(f)); ft = (f["fc"] >> 2) & 3; st = (f["fc"] >> 4) & 15
                kind = {0: "mgmt", 1: "ctrl", 2: "data"}.get(ft, "?") + f"/{st}"
                print(f"   cap {ci:2d}: burst {b['dur_us']:6.1f} us {b['bw_mhz']:4.1f} MHz {b['snr_db']:5.1f} dB '{b['label'][:22]}'  <->  {FMT.get(f['fmt'],f['fmt'])} {kind} {f['len']} B from {f['a2']} rssi {f['rssi']} fcs {'ok' if f['st']==0 else 'BAD'} (off {v-best:+.0f})")
json.dump(dict(cs=[{k: v for k, v in c.items() if k != "x"} for c in cs], frames=frames), open("/tmp/capsniff.json", "w"))
