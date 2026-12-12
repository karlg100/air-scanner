"""Prototype: relative sweep dB -> approx dBm, from (1) beacon RSSI of APs vs sweep peak level on their primary channel,
(2) the modem's noise floor vs the sweep's quiet level. Both per 0.3125 MHz bin (80 MS/s / 256)."""
import os
import sys, time, json, sqlite3, numpy as np, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bands as BD
c = sqlite3.connect(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "airscan.db")); now = time.time(); t0 = now - 1800
M = json.loads(urllib.request.urlopen("http://localhost:8080/api/modem?seconds=1800").read())
BIN = 10 * np.log10(52 * 1.0)          # a 20 MHz OFDM frame's power spread over ~52 bins of 0.3125 MHz
NBIN = 10 * np.log10(20 / 0.3125)      # the noise floor (reported for 20 MHz) per bin
for band, tab in (("wifi", "sweeps"), ("wifi5", "band_sweeps")):
    q = f"SELECT ts, mean, max FROM {tab} WHERE ts > ?" + (" AND band = 'wifi5'" if band == "wifi5" else "")
    rows = c.execute(q, (t0,)).fetchall()
    if not rows: print(band, "no sweeps"); continue
    f = BD.BANDS[band]["freq"]
    Mn = np.stack([np.frombuffer(r[1], np.float16).astype(float) for r in rows]); X = np.stack([np.frombuffer(r[2], np.float16).astype(float) for r in rows])
    nets = [n for n in M["networks"] if n["band"] == ("5" if band == "wifi5" else "2.4") and n.get("ap") and n.get("rssi") is not None]
    ks = []
    per_ch = {}
    for n in nets:
        fc = 2407 + 5 * n["channel"] if n["channel"] <= 14 else 5000 + 5 * n["channel"]
        sel = np.abs(f - fc) <= 8
        lvl = float(np.percentile(np.median(X[:, sel], 1), 90))           # typical peak of the channel's strongest frames
        if n["channel"] not in per_ch or n["rssi"] > per_ch[n["channel"]][0]: per_ch[n["channel"]] = (n["rssi"], lvl, n["ap"])
    for ch, (rssi, lvl, ap) in sorted(per_ch.items()):
        k = (rssi - BIN) - lvl; ks.append(k); print(f"  {band} ch {ch:3d} {ap:10s}: beacon {rssi} dBm, sweep peak {lvl:.1f} dB/bin -> offset {k:+.1f}")
    nfs = [ch_["noise_floor"] for ch_ in M["channels"] if (ch_["channel"] > 14) == (band == "wifi5") and ch_["noise_floor"]]
    floor = float(np.percentile(Mn, 10))
    k_nf = (np.median(nfs) - NBIN) - floor if nfs else None
    print(f"{band}: beacon offset median {np.median(ks):+.1f} dB (n={len(ks)}, spread {np.ptp(ks) if ks else 0:.1f}) · noise-floor offset {k_nf:+.1f} dB (modem nf {np.median(nfs)} dBm, sweep floor {floor:.1f})")
