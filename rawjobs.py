"""Raw I/Q captures for the packet decoders: what to capture in each band, and how to analyse it.

The scanner worker asks next_job() for the next capture among its receiver's assigned bands, captures it with any
receiver that can tune it, and hands the samples to worker_store() in the low-priority decoder process. Plugins add
their own decoders (receivers.DECODERS, by job kind) and capture schedules for new bands (receivers.RAW_JOBS).

Job kinds:
  wifi   2.4 GHz channel centre -> 802.11 OFDM headers, 802.11b DSSS, 802.15.4, burst inventory
  ble    a BLE advertising channel -> BLE packets (CRC-checked); decoded on the spot (cheap)
  iot    802.15.4 channel groups (Zigbee / Thread / Matter) + burst inventory
  wifi5  a 5 GHz channel (busy ones first) -> 802.11 OFDM headers
  dect   DECT EU / US (40 MS/s) -> DECT S-field sync, A-field CRC, RFPI
  cell   an n41 slice -> LTE/NR cyclic-prefix test
  band   any other band: burst inventory, plus plugin decoders for that band
"""
import time, json, sqlite3
import numpy as np
import bands as BD

RAW_JOBS = [("ble", 37), ("wifi", 1), ("ble", 38), ("wifi", 6), ("ble", 39), ("wifi", 11), ("wifi", None), ("iot", None), ("extra", None)]
EXTRA_OFDM = [2, 3, 4, 5, 7, 8, 9, 10, 12, 13]
IOT_LOS = [2410, 2425, 2440, 2455, 2470, 2480]
DECT_LOS = [1890, 1925]
BLE_FC = {37: 2402, 38: 2426, 39: 2480}


class Scheduler:
    """Per-receiver rotation state."""
    def __init__(self):
        self.s = dict(i=0, x=0, iot=0, dect=0, cell=0, g=0, rr=0, band={})
        self.busy5 = []; self.busy5_i = 0; self.quiet5_i = 0; self.mix = 0

    def update_busy5(self, x):
        """Remember which 5 GHz channels look busy in the latest sweep (peak-hold vs the quietest channels)."""
        f = BD.BANDS["wifi5"]["freq"]
        lv = {c: float(np.median(x[np.abs(f - BD.CH5_FC[c]) <= 8])) for c in BD.CH5}
        ref = float(np.percentile(list(lv.values()), 15))
        self.busy5 = sorted((c for c, v in lv.items() if v - ref >= 6), key=lambda c: -lv[c])

    def _wifi5(self):
        """Mostly the busy channels, round-robin; every 4th capture a different quiet channel, so all get checked."""
        self.mix += 1
        if self.busy5 and self.mix % 4:
            c = self.busy5[self.busy5_i % len(self.busy5)]; self.busy5_i += 1; return c
        quiet = [c for c in BD.CH5 if c not in self.busy5] or BD.CH5
        c = quiet[self.quiet5_i % len(quiet)]; self.quiet5_i += 1; return c

    def _band_job(self, band, rx, plans):
        """One capture for `band`. Returns a job dict or None."""
        S = self.s
        if band == "wifi":
            kind, tgt = RAW_JOBS[S["i"] % len(RAW_JOBS)]; S["i"] += 1
            if kind == "extra":
                for b in ("dect", "n41"):                 # the slot the original ESP32 used for its extra bands
                    if b in plans:
                        j = self._band_job(b, rx, plans)
                        if j: return j
                kind, tgt = "wifi", None
            if kind == "wifi" and tgt is None: tgt = EXTRA_OFDM[S["x"] % len(EXTRA_OFDM)]; S["x"] += 1
            if kind == "iot": tgt = IOT_LOS[S["iot"] % len(IOT_LOS)]; S["iot"] += 1
            if kind == "ble": return dict(kind="ble", target=tgt, fc=BLE_FC[tgt] + 3, need=16e6, bw=12, sync=True)
            fc = 2407 + 5 * tgt if kind == "wifi" else tgt
            return dict(kind=kind, target=tgt, fc=fc, need=16e6, bw=None, gain_drop=True)
        if band == "wifi5":
            c = self._wifi5(); return dict(kind="wifi5", target=c, fc=BD.CH5_FC[c], need=16e6, bw=None, gain_drop=True)
        if band == "dect":
            fc = DECT_LOS[S["dect"] % 2]; S["dect"] += 1
            return dict(kind="dect", target=fc, fc=fc, need=40e6, bw=20)
        if band == "n41":
            los = plans["n41"]["los"]; lo = los[S["cell"] % len(los)]; S["cell"] += 1
            return dict(kind="cell", target=lo, fc=lo, need=16e6, bw=None)
        import receivers
        fn = receivers.RAW_JOBS.get(band)
        if fn:
            r = fn(S["band"].setdefault(band, {}))
            if r: kind, tgt, fc, need = r; return dict(kind=kind, target=tgt, fc=fc, need=need, bw=None)
        # any other band: walk the band in receiver-wide steps
        B = BD.BANDS[band]; los = plans[band]["los"]; k = S["band"].setdefault(band, {"i": 0})
        fc = los[k["i"] % len(los)]; k["i"] += 1
        return dict(kind="band", target=band, fc=fc, need=min(B["f_hi"] - B["f_lo"], rx.caps.bw_max) * 1.25e6, bw=None)

    def next_jobs(self, rx, bands, plans, count):
        """Up to `count` captures across the assigned bands (round-robin). The extra bands (DECT, n41) ride in the 2.4 GHz
        rotation's spare slot when 2.4 GHz is assigned here, as on the original ESP32."""
        srcs = [b for b in bands if not (b in ("dect", "n41") and "wifi" in bands)]
        out = []
        for _ in range(count):
            if not srcs: break
            b = srcs[self.s["rr"] % len(srcs)]; self.s["rr"] += 1
            j = self._band_job(b, rx, plans)
            if j:
                code, fs = pick_rate(rx.caps.rates, j["need"])
                j.update(rate=code, fs=fs, bw=j["bw"] or min(rx.caps.bw_max, fs / 1e6))
                out.append(j)
        return out


def pick_rate(rates, need):
    """The slowest sample rate at or above `need` Hz (the fastest if none is)."""
    r = sorted(rates.items(), key=lambda kv: kv[1])
    return next(((k, v) for k, v in r if v >= need), r[-1])


def _jsonable(o):
    if isinstance(o, np.integer): return int(o)
    if isinstance(o, np.floating): return float(o)
    if isinstance(o, np.bool_): return bool(o)
    if isinstance(o, (bytes, bytearray)): return o.hex()
    return str(o)


def analyse_capture(x, fs, lo, raw8, what):
    import phy80211, phy154, burstclass
    res = {}
    try:
        inv = burstclass.burst_inventory(x, fs, lo, raw8)
        lab = {}
        for b in inv["bursts"]: lab[b["label"]] = lab.get(b["label"], 0) + 1
        res["inventory"] = dict(by_label=lab, busy_pct=inv["busy_pct"], overload_pct=inv["overload_pct"],
                                continuous=inv["continuous"][:6], bursts=inv["bursts"][:40])
    except Exception as e:
        res["inventory_error"] = str(e)
    if what == "wifi5":
        try: res["wifi_packets"] = phy80211.decode_ofdm_capture(x, fs, (0.0,))[:40]
        except Exception as e: res["wifi_error"] = str(e)
    if what == "wifi":
        try:
            pk = phy80211.decode_ofdm_capture(x, fs, (0.0,)) + phy80211.decode_dsss_capture(x, fs)
            res["wifi_packets"] = pk[:40]
        except Exception as e:
            res["wifi_error"] = str(e)
    if what in ("wifi", "iot"):
        try: res["ieee154"] = phy154.decode(x, fs, lo)[:20]
        except Exception as e: res["ieee154_error"] = str(e)
    return res


def analyse(kind, fc, x, raw8, fs, target=None):
    import rawiq
    if kind == "wifi":
        res = rawiq.ofdm_check(x, fs)
        offs = res.get("offsets_mhz") or []
        res["seen_channels"] = sorted({int(round((fc + o - 2407) / 5)) for o in offs if 1 <= round((fc + o - 2407) / 5) <= 13})
        res.update(analyse_capture(x, fs, fc, raw8, "wifi"))
    elif kind == "wifi5":
        res = rawiq.ofdm_check(x, fs); res.update(analyse_capture(x, fs, fc, raw8, "wifi5"))
    elif kind == "iot":
        res = analyse_capture(x, fs, fc, raw8, "iot")
    elif kind == "dect":
        import phydect
        res = dict(dect=phydect.decode(x, fs, fc)); res.update(analyse_capture(x, fs, fc, raw8, "dect"))
    elif kind == "cell":
        import burstclass
        res = dict(cell=burstclass.cell_check(x, fs)); res.update(analyse_capture(x, fs, fc, raw8, "cell"))
    else:
        res = analyse_capture(x, fs, fc, raw8, kind)
        if kind == "band": res["band"] = target
    import receivers
    for fn in receivers.DECODERS.get(kind, []) + (receivers.DECODERS.get(target, []) if kind == "band" else []):
        try: res.update(fn(x, fs, fc, raw8) or {})
        except Exception as e: res.setdefault("plugin_errors", []).append(f"{getattr(fn, '__name__', fn)}: {e}")
    return res


def worker_store(kind, tgt, fc, ts, x, raw8, fs, gain, device, db_path):
    """Runs in the decoder process: analyse one capture and store it."""
    t0 = time.time()
    try: res = analyse(kind, fc, x, raw8, fs, tgt)
    except Exception as e: res = {"error": f"decode failed: {e}"}
    res.update(gain=gain, fs=fs, decode_s=round(time.time() - t0, 2), device=device)
    c = sqlite3.connect(db_path, timeout=30)
    try:
        c.execute("INSERT OR REPLACE INTO rawcap VALUES (?,?,?,?,?)",
                  (ts, kind, tgt if not isinstance(tgt, str) else None, fc, json.dumps(res, default=_jsonable))); c.commit()
    finally:
        c.close()
