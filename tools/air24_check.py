#!/usr/bin/env python3
"""Read a 2.4 GHz recording without gaps (SigMF, from "Record without gaps") for Bluetooth and Zigbee, off the Pi.

  python3 tools/air24_check.py RECORDING.sigmf-data [...] [--chip ble_dev.json] [--seconds 2] [--addresses]

Prints counts, how long it took, and with --chip (rows of ble_dev as JSON) how the addresses compare with what the Pi's Bluetooth chip
heard. Addresses are left out unless asked for.
"""
import argparse, collections, json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import air24, iqrec


def load(path, seconds=None):
    m = json.load(open(path.replace(".sigmf-data", ".sigmf-meta"))); fs = m["global"]["core:sample_rate"]; C = m["captures"]
    q = np.fromfile(path, np.int8).reshape(-1, 2); e = [c["core:sample_start"] for c in C] + [len(q)]
    S = [(c["core:global_index"], q[e[i]:e[i + 1]]) for i, c in enumerate(C)]
    return [s for s in S if not seconds or s[0] < seconds * fs], fs, C[0]["core:frequency"] / 1e6


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+"); ap.add_argument("--chip"); ap.add_argument("--seconds", type=float); ap.add_argument("--addresses", action="store_true"); a = ap.parse_args()
    chip = {r["addr"]: r for r in json.load(open(a.chip))} if a.chip else {}
    for f in a.files:
        S, fs, fc = load(f, a.seconds); t0 = time.time(); D = iqrec.dc_of(S, 0)
        X = [(at, iqrec.cplx(q) - D[i]) for i, (at, q) in enumerate(S)]; heads = np.concatenate([x[:112] for _, x in X])
        N = air24.noise_of(heads, fs, fc, [c for c in range(2402, 2481) if abs(c - fc) <= fs / 2e6 - 0.6]); secs = (S[-1][0] + len(S[-1][1])) / fs
        F = air24.scan(X, fs, fc, N); R = air24.summarise(F, secs)
        print(f"\n{os.path.basename(f)}: {fc:g} MHz, {secs:.2f} s, {len(S)} stretches, {sum(len(q) for _, q in S) / fs:.2f} s of signal, {F['bursts']} bursts, read in {time.time() - t0:.1f} s")
        print(" noise", {k: round(10 * float(np.log10(v)), 1) for k, v in N.items()})
        print(" adverts", dict(collections.Counter(p["pdu"] for p in F["ble"])), "| connection packets", len(F["links"]), "| classic", len(F["classic"]), "| 802.15.4", len(F["z154"]))
        print(" one entry each:", dict(collections.Counter(p for p, _ in R)))
        B = {i for p, i in R if p == "ble"}
        if chip: print(f" addresses also heard by the chip: {len(B & set(chip))} of {len(B)}")
        hide = lambda v: "[64-bit]" if isinstance(v, str) and v.count(":") == 7 else v
        for (p, i), e in sorted(R.items(), key=lambda kv: (kv[0][0], -kv[1]["n"]))[:200]:
            e = {k: v for k, v in e.items() if v not in (None, [], {}) and k not in ("data", "crc_init")}
            if not a.addresses: e = {k: (len(v) if isinstance(v, list) else "..") if k in ("a", "b", "asks", "asked_by", "ieee", "ext_pan", "to", "polls", "via") else hide(v) for k, v in e.items()}
            print("  ", p, i if a.addresses else "/".join(map(hide, i.split("/"))) if p == "z154" else "", {k: v for k, v in e.items()}, (chip.get(i) or {}).get("name") or "" if a.addresses else "in chip list" if i in chip else "")


if __name__ == "__main__": main()
