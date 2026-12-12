#!/usr/bin/env python3
"""Bands and receivers for ESP Air Scanner: one place that says which band exists, which receiver can hear it, and
how each receiver sweeps it. Used by scanner.py (one instance per receiver), web.py and tft.py.

Band assignment (meta["band_assign"], set from the web page's hardware panel): each band is swept by at most one
receiver. A receiver can only be given bands it can hear ("yes" or "partial" in support()).
"""
import json
import numpy as np

STEP = 0.3125                         # MHz per bin everywhere: 80 MS/s, 256-bin FFT

# Wi-Fi 5 GHz 20 MHz channels (US + UNII-4), centre = 5000 + 5*ch
CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
       149, 153, 157, 161, 165, 169, 173, 177]
CH5_FC = {c: 5000.0 + 5 * c for c in CH5}
DFS5 = set(range(52, 65, 4)) | set(range(100, 145, 4))
UNII = [("UNII-1", 36, 48), ("UNII-2A · DFS", 52, 64), ("UNII-2C · DFS", 100, 144), ("UNII-3", 149, 165), ("UNII-4", 169, 177)]
CH5_CODE = lambda ch: 1000 + ch       # metrics code per 5 GHz channel

BANDS = {
    "wifi":  dict(label="Wi-Fi 2.4 GHz", short="2.4 GHz", f_lo=2398.0, f_hi=2486.0, table="sweeps"),
    "wifi5": dict(label="Wi-Fi 5 GHz", short="5 GHz", f_lo=5150.0, f_hi=5895.0,
                  regions={CH5_CODE(c): (f"5 GHz ch {c}", CH5_FC[c] - 8, CH5_FC[c] + 8) for c in CH5}),
    "dect":  dict(label="DECT cordless phones", short="DECT", f_lo=1876.0, f_hi=1934.0,
                  regions={101: ("EU DECT", 1881, 1899), 102: ("US DECT 6.0", 1921, 1929)}),
    "n41":   dict(label="Cellular band 41 (2.5 GHz LTE/5G)", short="n41", f_lo=2496.0, f_hi=2696.0,
                  regions={141: ("Cell n41", 2500, 2690)}),
}
for _b in BANDS.values():
    _b["freq"] = np.arange(_b["f_lo"], _b["f_hi"] + STEP / 2, STEP)
BAND_ORDER = ["wifi", "wifi5", "dect", "n41"]

# Receivers. rx = where reception was measured to work (ESP-SDR docs/rx-controls.md, Oct 2026), in MHz.
RECEIVERS = {
    "sdr24": dict(name="ESP32 SDR", chip="ESP32", bw_max=67, xtal=40.0, rx=[(1850, 2850)],
                  rates={0: 80e6, 1: 40e6, 6: 16e6}, meta="sdr", cfg="sdr_cfg"),
    "sdr5":  dict(name="ESP32-C5 SDR", chip="ESP32-C5", bw_max=48, xtal=48.0, rx=[(2200, 2650), (5150, 5900)],
                  rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}, meta="sdr5", cfg="sdr5_cfg"),
}
DEFAULT_ASSIGN = {"wifi": "sdr24", "dect": "sdr24", "n41": "sdr24", "wifi5": "sdr5"}

def support(dev, band):
    """'yes' if the receiver hears the whole band, 'partial' if only part of it, 'no' otherwise."""
    R, B = RECEIVERS[dev], BANDS[band]
    cov = sum(max(0.0, min(hi, B["f_hi"]) - max(lo, B["f_lo"])) for lo, hi in R["rx"])
    frac = cov / (B["f_hi"] - B["f_lo"])
    return "yes" if frac >= 0.98 else "partial" if frac >= 0.3 else "no"

def support_note(dev, band):
    s = support(dev, band); R, B = RECEIVERS[dev], BANDS[band]
    if s == "yes": return ""
    if s == "no": return f"the {R['chip']} can't receive {B['f_lo']:.0f}–{B['f_hi']:.0f} MHz"
    parts = [f"{max(lo, B['f_lo']):.0f}–{min(hi, B['f_hi']):.0f}" for lo, hi in R["rx"] if min(hi, B["f_hi"]) > max(lo, B["f_lo"])]
    return f"the {R['chip']} only receives {', '.join(parts)} MHz of this band"

def read_assign(meta):
    """meta: dict of the meta table (or None). Returns {band: device or None}."""
    try: a = json.loads((meta or {}).get("band_assign") or "null")
    except Exception: a = None
    a = dict(DEFAULT_ASSIGN, **(a or {}))
    return {b: (d if d in RECEIVERS and support(d, b) != "no" else None) for b, d in a.items() if b in BANDS}

def plan(dev, band):
    """How `dev` sweeps `band`: LOs (whole MHz), analog bandwidth, and how the tunings are joined."""
    R = RECEIVERS[dev]; B = BANDS[band]
    if dev == "sdr24" and band == "wifi":
        return dict(los=[2425, 2450], bw=67, join="split", split=2437.5, spurs=False)
    if dev == "sdr24" and band == "dect":
        return dict(los=[1905], bw=60, join="nearest", spurs=True)
    if dev == "sdr24" and band == "n41":
        return dict(los=[2521, 2571, 2621, 2671], bw=50, join="nearest", spurs=True)
    if dev == "sdr5" and band == "wifi5":                     # LOs on 20 MHz channel edges, 40 MHz apart
        return dict(los=list(range(5170, 5891, 40)), bw=48, join="nearest", spurs=True)
    if dev == "sdr5" and band == "wifi":
        return dict(los=[2415, 2445, 2475], bw=48, join="nearest", spurs=False)
    # generic: LOs every (usable width) MHz across the part of the band the receiver hears
    use = max(20, int(R["bw_max"] * 0.85) // 5 * 5)           # C5: 48 MHz filter -> 40 MHz per tuning
    lo = max(B["f_lo"], min(l for l, h in R["rx"] if h > B["f_lo"]))
    hi = min(B["f_hi"], max(h for l, h in R["rx"] if l < B["f_hi"]))
    span = hi - lo; n = max(1, int(np.ceil(span / use)))
    start = lo + (span - n * use) / 2 + use / 2
    los = [int(round(start + k * use)) for k in range(n)]
    return dict(los=los, bw=R["bw_max"], join="nearest", spurs=band != "wifi", cover=(lo, hi))

def bands_meta():
    """The 'bands' entry written to meta for the web page / touchscreen."""
    out = {}
    for k in BAND_ORDER:
        b = BANDS[k]
        out[k] = dict(label=b["label"], short=b["short"], f_lo=b["f_lo"], step=STEP, n=len(b["freq"]))
        if b.get("regions"):
            out[k]["regions"] = {str(c): [r[0], r[1], r[2]] for c, r in b["regions"].items()}
    out["wifi5"]["channels"] = {str(c): CH5_FC[c] for c in CH5}
    out["wifi5"]["dfs"] = sorted(DFS5)
    out["wifi5"]["unii"] = UNII
    return out
