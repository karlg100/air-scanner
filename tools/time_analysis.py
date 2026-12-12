import sys, time, json, numpy as np, importlib.util
sys.path.insert(0, ".")
spec = importlib.util.spec_from_file_location("scn", "/tmp/scanner_new.py"); scn = importlib.util.module_from_spec(spec); spec.loader.exec_module(scn)
import phydect, burstclass, rawiq
meta = json.load(open("data/iq/meta.json"))
for k in ["wifi11_16_3", "wifi6_16_4", "wifi1_16_9", "zb2420_16_9", "dectUS_16_3", "n41_2600_16_2"]:
    x = np.load("data/iq/%s.npy" % k); m = meta[k + ".npy"]; fs = m["fs"]; lo = m["lo_mhz"]
    raw8 = np.stack([np.round(x.real), np.round(-x.imag)], 1).astype(np.int16)
    t = time.time()
    what = "wifi" if k.startswith("wifi") else "iot" if k.startswith("zb") else "dect" if k.startswith("dect") else "cell"
    r = rawiq.ofdm_check(x, fs) if what == "wifi" else {}
    r.update(scn.analyse_capture(x, fs, lo, raw8, what))
    if what == "dect": r["dect"] = phydect.decode(x, fs, lo)
    if what == "cell": r["cell"] = burstclass.cell_check(x, fs)
    js = json.dumps(r, default=scn._jsonable)
    inv = r.get("inventory", {}).get("by_label")
    errs = [e for e in r if e.endswith("error")]
    print("%-14s %5.2fs json %6dB wifi_pk %d 154 %d inv %s errs %s" % (k, time.time() - t, len(js), len(r.get("wifi_packets", [])), len(r.get("ieee154", [])), inv, errs))
