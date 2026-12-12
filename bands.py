#!/usr/bin/env python3
"""Bands and receivers for ESP Air Scanner: which bands exist, which receiver can hear each one, and how each receiver
sweeps it. Used by scanner.py (one worker per receiver), rxd.py, web.py and tft.py.

Receivers come from the plugins (receivers/): the supervisor (rxd.py) records every receiver it has seen in
meta["rx_caps"], and load_receivers() reads that back. The two original ESP-SDR receivers (sdr24, sdr5) are built in so
everything still works before the supervisor has run.

Band assignment (meta["band_assign"], set from the web page's hardware panel): each band is swept by at most one
receiver. A receiver can only be given bands it can hear ("yes" or "partial" in support()). Plugins can add bands
(add_band); the sub-GHz bands below are for I/Q receivers such as an RTL-SDR.
"""
import json
import numpy as np

STEP = 0.3125                         # MHz per bin on the ESP-SDR bands: 80 MS/s, 256-bin FFT

# Wi-Fi 5 GHz 20 MHz channels (US + UNII-4), centre = 5000 + 5*ch
CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
       149, 153, 157, 161, 165, 169, 173, 177]
CH5_FC = {c: 5000.0 + 5 * c for c in CH5}
DFS5 = set(range(52, 65, 4)) | set(range(100, 145, 4))
UNII = [("UNII-1", 36, 48), ("UNII-2A · DFS", 52, 64), ("UNII-2C · DFS", 100, 144), ("UNII-3", 149, 165), ("UNII-4", 169, 177)]
CH5_CODE = lambda ch: 1000 + ch       # metrics code per 5 GHz channel

BANDS = {}
BAND_ORDER = []


def add_band(key, label, f_lo, f_hi, short=None, step=STEP, regions=None, table=None, about="", known=None, color=None):
    """Define (or redefine) a band. regions: {metrics code: (name, lo, hi)} tracked as noise-floor cards and trends;
    codes must be unique across bands. known: [(lo, hi, label, note)] signals expected there, for the classifier."""
    BANDS[key] = dict(label=label, short=short or label, f_lo=float(f_lo), f_hi=float(f_hi), step=float(step),
                      regions=regions or {}, about=about, known=known or [], color=color)
    if table: BANDS[key]["table"] = table
    BANDS[key]["freq"] = np.arange(BANDS[key]["f_lo"], BANDS[key]["f_hi"] + step / 2, step)
    if key not in BAND_ORDER: BAND_ORDER.append(key)
    return BANDS[key]


add_band("wifi", "Wi-Fi 2.4 GHz", 2398.0, 2486.0, short="2.4 GHz", table="sweeps", color="#2563eb")
add_band("wifi5", "Wi-Fi 5 GHz", 5150.0, 5895.0, short="5 GHz", color="#0d9488",
         regions={CH5_CODE(c): (f"5 GHz ch {c}", CH5_FC[c] - 8, CH5_FC[c] + 8) for c in CH5})
add_band("dect", "DECT cordless phones", 1876.0, 1934.0, short="DECT", color="#9333ea",
         regions={101: ("EU DECT", 1881, 1899), 102: ("US DECT 6.0", 1921, 1929)})
add_band("n41", "Cellular band 41 (2.5 GHz LTE/5G)", 2496.0, 2696.0, short="n41", color="#0369a1",
         regions={141: ("Cell n41", 2500, 2690)})
# Sub-GHz and L-band: for I/Q receivers (RTL-SDR and the like). Finer grids: these signals are kHz wide, not MHz.
add_band("ism433", "433 MHz ISM (sensors, remotes)", 433.05, 434.79, short="433", step=0.005, color="#ea580c",
         regions={4433: ("433 ISM", 433.05, 434.79)},
         about="Weather stations, tyre-pressure sensors, doorbells, garage and car remotes: short OOK/FSK bursts.",
         known=[(433.87, 433.97, "433.92 MHz device (OOK/FSK remote or sensor)", "the most common 433 MHz frequency")])
add_band("ism868", "868 MHz ISM (EU: LoRa, Z-Wave, sensors)", 863.0, 870.0, short="868", step=0.0125, color="#ca8a04",
         regions={4868: ("868 ISM", 863.0, 870.0)},
         about="EU short-range devices: LoRaWAN (868.1/868.3/868.5), Z-Wave EU (868.42), alarm and smart-meter sensors.",
         known=[(868.0, 868.6, "LoRaWAN EU uplink channels", "868.1, 868.3 and 868.5 MHz, 125 kHz chirps"),
                (868.37, 868.47, "Z-Wave (EU)", "868.42 MHz")])
add_band("ism915", "915 MHz ISM (US: LoRa, Z-Wave, meters)", 902.0, 928.0, short="915", step=0.025, color="#65a30d",
         regions={4915: ("915 ISM", 902.0, 928.0)},
         about="US: LoRaWAN, Z-Wave (908.42/916), utility meters (AMR/ERT, hopping), Meshtastic, wireless sensors.",
         known=[(908.37, 908.47, "Z-Wave (US)", "908.42 MHz"), (916.0, 916.1, "Z-Wave (US, 100k)", "916 MHz"),
                (902.3, 914.9, "LoRaWAN US uplink channels", "125 kHz chirps every 200 kHz")])
add_band("adsb", "1090 MHz ADS-B (aircraft)", 1086.0, 1094.0, short="1090", step=0.01, color="#475569",
         regions={5090: ("ADS-B 1090", 1088.0, 1092.0)},
         about="Aircraft transponders (Mode S / ADS-B): 1 Mbit/s pulse bursts on 1090 MHz.",
         known=[(1089.0, 1091.0, "Aircraft transponder (ADS-B / Mode S)", "1090 MHz pulse bursts")])

# ---- receivers ----
# The built-in two keep the ids and meta keys they had before plugins. Everything else comes from meta["rx_caps"].
RECEIVERS = {
    "sdr24": dict(name="ESP32 SDR", chip="ESP32", bw_max=67, xtal=40.0, rx=[(1850, 2850)],
                  rates={0: 80e6, 1: 40e6, 6: 16e6}, meta="sdr", cfg="sdr_cfg", driver="esp_sdr", profile="esp32", spectrum="onboard"),
    "sdr5":  dict(name="ESP32-C5 SDR", chip="ESP32-C5", bw_max=48, xtal=48.0, rx=[(2200, 2650), (5150, 5900)],
                  rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}, meta="sdr5", cfg="sdr5_cfg", driver="esp_sdr",
                  profile="esp32c5", spectrum="onboard", features=["wifi_survey", "capsniff", "z154_survey"]),
}
BUILTIN_RX = set(RECEIVERS)
DEFAULT_ASSIGN = {"wifi": "sdr24", "dect": "sdr24", "n41": "sdr24", "wifi5": "sdr5"}


def meta_keys(dev):
    """(status key, settings key) in the meta table for a receiver id."""
    R = RECEIVERS.get(dev) or {}
    return R.get("meta") or f"rx:{dev}", R.get("cfg") or f"rx_cfg:{dev}"


def receiver_entry(dev, caps, name, driver, profile=""):
    """A RECEIVERS entry from a plugin's Caps (or its JSON)."""
    c = caps if isinstance(caps, dict) else caps.to_json()
    st, cf = meta_keys(dev) if dev in BUILTIN_RX else (f"rx:{dev}", f"rx_cfg:{dev}")
    return dict(name=name, chip=c.get("chip") or name, bw_max=c["bw_max"], xtal=c.get("xtal") or 0.0,
                rx=[tuple(r) for r in c["ranges"]], rates={(int(k) if str(k).lstrip("-").isdigit() else k): v for k, v in c["rates"].items()},
                meta=st, cfg=cf, driver=driver, profile=profile, spectrum=c.get("spectrum", "host"),
                features=list(c.get("features") or []))


def load_receivers(meta):
    """Refresh RECEIVERS from meta["rx_caps"] ({id: entry}) written by the supervisor. Returns RECEIVERS."""
    try: extra = json.loads((meta or {}).get("rx_caps") or "{}")
    except Exception: extra = {}
    for k in [k for k in RECEIVERS if k not in BUILTIN_RX and k not in extra]: RECEIVERS.pop(k)
    for dev, e in extra.items():
        e = dict(e); e["rx"] = [tuple(r) for r in e.get("rx", [])]
        e["rates"] = {(int(k) if str(k).lstrip("-").isdigit() else k): v for k, v in (e.get("rates") or {}).items()}
        RECEIVERS[dev] = dict(RECEIVERS.get(dev, {}), **e)
    return RECEIVERS


def support(dev, band):
    """'yes' if the receiver hears the whole band, 'partial' if only part of it, 'no' otherwise."""
    R, B = RECEIVERS[dev], BANDS[band]
    cov = sum(max(0.0, min(hi, B["f_hi"]) - max(lo, B["f_lo"])) for lo, hi in R["rx"])
    frac = cov / (B["f_hi"] - B["f_lo"])
    return "yes" if frac >= 0.98 else "partial" if frac >= 0.3 else "no"


def support_note(dev, band):
    s = support(dev, band); R, B = RECEIVERS[dev], BANDS[band]
    if s == "yes": return ""
    if s == "no": return f"the {R['chip']} can't receive {B['f_lo']:g}–{B['f_hi']:g} MHz"
    parts = [f"{max(lo, B['f_lo']):.0f}–{min(hi, B['f_hi']):.0f}" for lo, hi in R["rx"] if min(hi, B["f_hi"]) > max(lo, B["f_lo"])]
    return f"the {R['chip']} only receives {', '.join(parts)} MHz of this band"


def read_assign(meta):
    """meta: dict of the meta table (or None). Returns {band: device or None}."""
    try: a = json.loads((meta or {}).get("band_assign") or "null")
    except Exception: a = None
    a = dict(DEFAULT_ASSIGN, **(a or {}))
    out = {b: (d if d in RECEIVERS and support(d, b) != "no" else None) for b, d in a.items() if b in BANDS}
    for b in BANDS: out.setdefault(b, None)
    return out


def _caps_of(dev):
    from receivers.base import Caps
    R = RECEIVERS[dev]
    return Caps(ranges=R["rx"], rates=R["rates"], bw_max=R["bw_max"], xtal=R.get("xtal") or 0.0, chip=R.get("chip", ""))


def plan(dev, band):
    """How `dev` sweeps `band`: LOs (MHz), analog bandwidth, and how the tunings are joined. The plugin's own plan for
    receivers with hand-tuned sweeps (ESP-SDR); a generic one otherwise."""
    R = RECEIVERS[dev]
    if R.get("driver") == "esp_sdr":
        from receivers.esp_sdr import esp_plan
        return esp_plan(R.get("profile"), band, BANDS[band], _caps_of(dev))
    from receivers.base import generic_plan
    return generic_plan(_caps_of(dev), BANDS[band])


def covering(lo, hi):
    """Receivers that can tune all of lo..hi."""
    return [d for d, R in RECEIVERS.items() if any(a <= lo and hi <= b for a, b in R["rx"])]


def focus_owner(lo, hi, meta=None):
    """Which receiver runs a focus range: below 3 GHz the original ESP32 if it can (on-chip FFT, wide), above it the C5;
    otherwise any switched-on receiver that covers it, on-chip FFT first."""
    try: en = json.loads((meta or {}).get("rx_enabled") or "{}")
    except Exception: en = {}
    pref = ["sdr24", "sdr5"] if hi < 3000 else ["sdr5", "sdr24"]
    ok = [d for d in covering(lo, hi) if en.get(d, True) is not False]
    ok.sort(key=lambda d: (pref.index(d) if d in pref else 9, RECEIVERS[d].get("spectrum") != "onboard", d))
    return ok[0] if ok else None


def bands_meta():
    """The 'bands' entry written to meta for the web page / touchscreen."""
    out = {}
    for k in BAND_ORDER:
        b = BANDS[k]
        out[k] = dict(label=b["label"], short=b["short"], f_lo=b["f_lo"], step=b["step"], n=len(b["freq"]),
                      f_hi=b["f_hi"], about=b.get("about", ""), color=b.get("color"))
        if b.get("regions"):
            out[k]["regions"] = {str(c): [r[0], r[1], r[2]] for c, r in b["regions"].items()}
        if b.get("known"): out[k]["known"] = b["known"]
    out["wifi5"]["channels"] = {str(c): CH5_FC[c] for c in CH5}
    out["wifi5"]["dfs"] = sorted(DFS5)
    out["wifi5"]["unii"] = UNII
    return out
