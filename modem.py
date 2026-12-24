#!/usr/bin/env python3
"""ESP Air Scanner modem layer: talk to the C5 firmware's SURVEY / SNIFF / CAPSNIFF commands and make sense of the
answers. The C5's own Wi-Fi receiver decodes and checksums frames; that is the highest-assurance evidence we have.

  survey(d, ms, channels)       -> [{channel, totals, bss: [...], addrs: [...]}]   one handover, all channels
  capsniff(d, ch, caps, rate)   -> {captures: [{t0, el, x}], frames: [...]}       raw I/Q while the modem listens
  label_bursts(run, fs)         -> matched / unclaimed bursts (frame <-> burst by time)
"""
import time, zlib, numpy as np

FMT = {0: "11b", 1: "11a/g", 2: "11n", 3: "11ac", 4: "11ax", 5: "11ax MU", 6: "11ax ER", 7: "11ax TB"}
# Channels the C5 accepts with the US country setting (12, 13 and UNII-4 169-177 are refused, error 258)
CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144, 149, 153, 157, 161, 165]
CH24 = list(range(1, 12))
ch_freq = lambda c: 2407 + 5 * c if c <= 14 else 5000 + 5 * c

def _readline(d, timeout):
    end = time.time() + timeout
    while time.time() < end:
        ln = d.s.readline()
        if ln: return ln.decode(errors="replace").strip()
    raise TimeoutError("modem: no reply")

def _parse_T(p):
    v = [int(x) for x in p[1:]]
    return dict(frames=v[0], mgmt=v[1], ctrl=v[2], data=v[3], bad_fcs=v[4], bytes=v[5], noise_floor=v[6],
                formats={FMT[i]: v[7 + i] for i in range(8) if v[7 + i]}, switch_us=v[15] if len(v) > 15 else None)

def _parse_B(p):
    ssid = None if p[13] == "-" else bytes.fromhex(p[13]).decode("utf-8", errors="replace")
    b = dict(bssid=p[1], rssi_max=int(p[2]), rssi=int(p[3]), beacons=int(p[4]), ds_channel=int(p[5]), ht_second=int(p[6]),
             vht_width=int(p[7]), vht_c0=int(p[8]), vht_c1=int(p[9]), he=bool(int(p[10])), color=int(p[11]), interval_tu=int(p[12]),
             ssid=ssid, hidden=ssid is None)
    b["width"], b["block"] = op_width(b)
    return b

def op_width(b):
    """Operating width (MHz) and 20 MHz channel span from the beacon's own HT/VHT operation elements."""
    ch = b["ds_channel"]
    if not ch: return None, None
    if ch > 14 and b["vht_width"] >= 1 and b["vht_c0"]:
        c0, c1 = b["vht_c0"], b["vht_c1"]
        if c1 and abs(c1 - c0) == 8: return 160, (c1 - 14, c1 + 14)            # 160 MHz signalled the newer way
        if b["vht_width"] == 2: return 160, (c0 - 14, c0 + 14)
        if c1: return 160, (c0 - 6, c0 + 6)                                     # 80+80: report the first segment
        return 80, (c0 - 6, c0 + 6)
    if b["ht_second"] == 1: return 40, (ch, ch + 4)
    if b["ht_second"] == 3: return 40, (ch - 4, ch)
    return 20, (ch, ch)

def _parse_A(p):
    return dict(addr=p[1], bssid=None if p[2] == "-" else p[2], frames=int(p[3]), bytes=int(p[4]), rssi_max=int(p[5]), rssi=int(p[6]),
                retries=int(p[7]), formats=[FMT[i] for i in range(8) if int(p[8]) >> i & 1], color=int(p[9]), role=p[10], max_bw=int(p[11]))

def survey(d, ms=250, channels=None):
    """All channels, split into commands that fit the firmware's 127-character line (one 5 ms handover each)."""
    channels = list(channels or (CH24 + CH5)); out, chunk = [], []
    for c in channels:
        if len(f"SURVEY {ms} " + ",".join(map(str, chunk + [c]))) > 120: out += _survey(d, ms, chunk); chunk = []
        chunk.append(c)
    if chunk: out += _survey(d, ms, chunk)
    return out

def _survey(d, ms, channels):
    d.s.write(f"SURVEY {ms} {','.join(map(str, channels))}\n".encode())
    head = _readline(d, 5)
    if not head.startswith("SURVEY"): raise RuntimeError(f"SURVEY: {head}")
    out, cur = [], None
    t_end = time.time() + len(channels) * (ms / 1000 + 0.2) + 5
    while time.time() < t_end:
        ln = _readline(d, 3); p = ln.split()
        if not p: continue
        if p[0] == "SV": cur = dict(channel=int(p[1]), dwell_ms=int(p[2]), ts=time.time(), bss=[], addrs=[])
        elif p[0] == "T" and cur is not None: cur["totals"] = _parse_T(p)
        elif p[0] == "B" and cur is not None: cur["bss"].append(_parse_B(p))
        elif p[0] == "A" and cur is not None: cur["addrs"].append(_parse_A(p))
        elif p[0] == "SVEND" and cur is not None: cur["dropped"] = [int(p[2]), int(p[3])]; out.append(cur); cur = None
        elif p[0] == "SVERR": out.append(dict(channel=int(p[1]), error=int(p[2]), ts=time.time()))
        elif p[0] == "SURVEYEND": return out
        elif p[0] == "ERR": raise RuntimeError(f"SURVEY: {ln}")
    raise TimeoutError("SURVEY: no SURVEYEND")

def capsniff(d, ch, caps=16, rate=2, samples=16380):
    d.s.write(f"CAPSNIFF {ch} {caps} {rate} {samples}\n".encode())
    head = _readline(d, 5)
    if not head.startswith("CAPSNIFF"): raise RuntimeError(f"CAPSNIFF: {head}")
    run = dict(channel=ch, rate=rate, captures=[], frames=[], ts=time.time())
    while True:
        ln = _readline(d, 10); p = ln.split()
        if not p: continue
        if p[0] == "CS":
            c = dict(i=int(p[1]), t0=int(p[2]), el=int(p[3]), ok=int(p[5]), during=int(p[6]) if len(p) > 6 else None)
            if c["ok"]:
                dh = _readline(d, 5).split(); n, crc = int(dh[1]), int(dh[2], 16)
                raw = d.read_exact(n * 2)
                if zlib.crc32(raw) == crc:
                    a = np.frombuffer(raw, np.int8).astype(np.float32).reshape(-1, 2); c["x"] = (a[:, 0] - 1j * a[:, 1]).astype(np.complex64)
            run["captures"].append(c)
        elif p[0] == "F":
            run["frames"].append(dict(cb=int(p[1]), rx=int(p[2]), rssi=int(p[3]), fmt=int(p[4]), fcs_ok=p[5] == "0", len=int(p[6]),
                                      fc=int(p[7], 16), a1=p[8], a2=p[9]))
        elif p[0] == "CAPSNIFFEND": return run
        elif p[0] == "ERR": raise RuntimeError(f"CAPSNIFF: {ln}")

FTYPE = {0: "mgmt", 1: "ctrl", 2: "data"}
SUBT = {(0, 8): "beacon", (0, 5): "probe resp", (0, 4): "probe req", (0, 11): "auth", (0, 0): "assoc req", (0, 13): "action",
        (1, 13): "ACK", (1, 12): "CTS", (1, 11): "RTS", (1, 9): "block ack", (1, 8): "block ack req", (2, 4): "null", (2, 12): "QoS null",
        (2, 0): "data", (2, 8): "QoS data"}

def label_bursts(run, fs=20e6, tol_us=15):
    """Match bursts in the I/Q to the frames the modem decoded. The frame rx timestamp (MAC clock) and the capture clock
    differ by a constant per session: estimated from callback latency (the smallest cb - rx), refined by the time offset
    at which burst ends and frame stamps pile up."""
    import burstclass
    caps = [c for c in run["captures"] if c.get("x") is not None]
    fr = list(run["frames"])                 # checksum-failed frames still pin a burst down as Wi-Fi (and when)
    res = dict(channel=run["channel"], captures=len(caps), frames=len(fr), matched=[], unclaimed=[], offset_us=None, offset_quality=None)
    if not caps: return res
    bursts = []
    for c in caps:
        inv = burstclass.burst_inventory(c["x"], fs, 0.0, rf_mhz=ch_freq(run["channel"]))
        # The AGC steps gain inside a frame, which splits one frame into several blobs: merge blobs < 6 us apart.
        merged = []
        for b in sorted(inv["bursts"], key=lambda b: b["at_us"]):
            if merged and b["at_us"] - (merged[-1]["at_us"] + merged[-1]["dur_us"]) < 6:
                m = merged[-1]; end = max(m["at_us"] + m["dur_us"], b["at_us"] + b["dur_us"])
                m.update(dur_us=round(end - m["at_us"], 1), lo_mhz=min(m["lo_mhz"], b["lo_mhz"]), hi_mhz=max(m["hi_mhz"], b["hi_mhz"]),
                         snr_db=max(m["snr_db"], b["snr_db"]), parts=m.get("parts", 1) + 1)
                m["bw_mhz"] = round(m["hi_mhz"] - m["lo_mhz"], 2)
                if b["label"].startswith(("receiver overload", "saturated")) or (m["label"] == "other" and b["label"] != "other"): m["label"] = b["label"]
            else:
                merged.append(dict(b))
        for b in merged:
            if b["dur_us"] >= 8: bursts.append(dict(b, cap=c["i"], t_end=c["t0"] + b["at_us"] + b["dur_us"]))
    res["bursts"] = len(bursts)
    if fr:
        est = float(np.percentile([f["cb"] - f["rx"] for f in run["frames"]], 3))   # offset + small callback latency
        d = np.array([b["t_end"] - f["rx"] for b in bursts for f in fr]) if bursts else np.array([])
        d = d[(d > est - 200) & (d < est + 300)]
        off, q = est + 20, 0.0
        if len(d) >= 3:
            h, e = np.histogram(d, bins=np.arange(est - 200, est + 310, 10))
            k = int(np.argmax(h)); bg = max(float(np.median(h)), 0.3)
            if h[k] >= 3 and h[k] >= 3 * bg: off, q = float(e[k] + 5), float(h[k] / bg)
        res["offset_us"], res["offset_quality"] = round(off, 1), round(q, 1)
    used = set()
    for b in bursts:
        best = None
        if fr and res["offset_us"] is not None:
            for j, f in enumerate(fr):
                dt = b["t_end"] - (f["rx"] + res["offset_us"])
                if abs(dt) <= tol_us and (best is None or abs(dt) < abs(best[1])): best = (j, dt)
        info = dict(dur_us=b["dur_us"], bw_mhz=b["bw_mhz"], snr_db=b["snr_db"], shape=b["label"], lo_mhz=b["lo_mhz"], hi_mhz=b["hi_mhz"])
        if best:
            f = fr[best[0]]; used.add(best[0]); ft = (f["fc"] >> 2) & 3; st = (f["fc"] >> 4) & 15
            res["matched"].append(dict(info, fcs_ok=f["fcs_ok"], addr=(f["a2"] if f["a2"] != "00:00:00:00:00:00" else None) if f["fcs_ok"] else None,
                                       ra=f["a1"] if f["fcs_ok"] else None, rssi=f["rssi"],
                                       phy=FMT.get(f["fmt"], str(f["fmt"])), frame=SUBT.get((ft, st), f"{FTYPE.get(ft, '?')} {st}"), dt_us=round(best[1], 1)))
        elif b["snr_db"] >= 10:
            res["unclaimed"].append(dict(info, kind=burst_kind(b, run["channel"])))
    res["unclaimed_by_kind"] = {}
    for u in res["unclaimed"]: res["unclaimed_by_kind"][u["kind"]] = res["unclaimed_by_kind"].get(u["kind"], 0) + 1
    res["matched_by_frame"] = {}
    for m in res["matched"]: res["matched_by_frame"][m["frame"]] = res["matched_by_frame"].get(m["frame"], 0) + 1
    return res

def kind_on(kind, ch):
    """Bluetooth and 802.15.4 don't exist at 5 GHz: narrow bursts there have no protocol name."""
    return "narrow burst" if ch > 14 and kind.endswith(("(Bluetooth-like)", "(802.15.4-like)")) else kind

def burst_kind(b, ch):
    return kind_on(_burst_kind(b), ch)

def _burst_kind(b):
    """Unclaimed bursts: a Wi-Fi-shaped one is usually a frame the modem couldn't decode (wide 11ax data, a collision,
    a weak or partly captured frame); narrow ones are something else on the channel."""
    lab, bw = b["label"], b["bw_mhz"]
    if lab.startswith("receiver overload") or lab.startswith("saturated"): return "overload"
    if bw >= 10 or (b.get("parts", 1) >= 2 and b["dur_us"] >= 20): return "wifi-shaped (not decoded)"
    if lab.startswith("Bluetooth") or (bw <= 1.6 and b["dur_us"] >= 20): return "narrow ~1 MHz (Bluetooth-like)"
    if lab.startswith("802.15.4") or (bw <= 3 and b["dur_us"] >= 100): return "~2 MHz (802.15.4-like)"
    return "other short burst"

# ---- 802.15.4 (Zigbee / Thread) survey: the C5's own 802.15.4 receiver, promiscuous, receive-only ----
CH154 = list(range(11, 27))

def zsurvey(d, ms=400, channels=None):
    """ZSURVEY: listen on each 802.15.4 channel in turn. Returns per-channel dicts with energy detect and frames."""
    channels = list(channels or CH154)
    d.s.write(f"ZSURVEY {ms} {','.join(map(str, channels))}\n".encode())
    head = _readline(d, 5)
    if not head.startswith("ZSURVEY"): raise RuntimeError(f"ZSURVEY: {head}")
    out, cur = [], None
    t_end = time.time() + len(channels) * (ms / 1000 + 0.3) + 5
    while time.time() < t_end:
        ln = _readline(d, 3); p = ln.split()
        if not p: continue
        if p[0] == "ZC":
            cur = dict(channel=int(p[1]), dwell_ms=int(p[2]), ed_dbm=int(p[3]), n=int(p[4]), dropped=int(p[5]), ts=time.time(), frames=[])
        elif p[0] == "Z" and cur is not None and len(p) >= 6:
            cur["frames"].append(dict(t=int(p[1]), rssi=int(p[2]), lqi=int(p[3]), len=int(p[4]), psdu=p[5] if p[5] != "-" else ""))
        elif p[0] == "ZCEND" and cur is not None: out.append(cur); cur = None
        elif p[0] == "ZCERR": out.append(dict(channel=int(p[1]), error=int(p[2]), ts=time.time()))
        elif p[0] == "ZSURVEYEND": return out
        elif p[0] == "ERR": raise RuntimeError(f"ZSURVEY: {ln}")
    raise TimeoutError("ZSURVEY: no ZSURVEYEND")

def _stack(m, psdu):
    """Which stack a frame belongs to, from the MAC header and the first payload bytes (Thread MLE runs on UDP 19788)."""
    if "4d4c" in psdu[20:] and m.get("type") == "data": return "Thread"
    s = m.get("stack") or ""
    if s.startswith("Thread"): return "Thread"
    if s == "Zigbee": return "Zigbee"
    if m.get("type") == "data" and m.get("secured") and m.get("version", 0) >= 2: return "Thread"
    return None

def z_networks(rows):
    """Aggregate ZSURVEY channel results (possibly from several surveys) into PANs: channel, stack, devices, levels."""
    import phy154
    nets, chans = {}, {}
    for c in rows:
        if "error" in c: continue
        ch = c["channel"]; cs = chans.setdefault(ch, dict(channel=ch, ed=[], frames=0, dwell_ms=0))
        cs["ed"].append(c["ed_dbm"]); cs["frames"] += c["n"]; cs["dwell_ms"] += c["dwell_ms"]
        for f in c["frames"]:
            try: b = bytes.fromhex(f["psdu"])
            except ValueError: continue
            if len(b) < 3: continue
            if (b[0] & 7) == 2:                                          # ACKs carry no addresses: count them on the channel
                cs["acks"] = cs.get("acks", 0) + 1; continue
            m = phy154.parse_mac(b + b"\0\0")
            pan = m.get("pan") or "?"
            n = nets.setdefault((ch, pan), dict(channel=ch, pan=pan, stack=None, frames=0, rssi=[], lqi=[], devices=set(), types={}))
            n["frames"] += 1; n["rssi"].append(f["rssi"]); n["lqi"].append(f["lqi"])
            n["types"][m.get("type", "?")] = n["types"].get(m.get("type", "?"), 0) + 1
            for a in (m.get("src"), m.get("dst")):
                if a and a not in ("0xffff", "0xfffd", "0xfffc"): n["devices"].add(a)
            st = _stack(m, f["psdu"])
            if st and not n["stack"]: n["stack"] = st
    out = []
    for n in nets.values():
        r = np.array(n["rssi"])
        out.append(dict(channel=n["channel"], pan=n["pan"], stack=n["stack"] or "802.15.4", frames=n["frames"],
                        rssi_max=int(r.max()), rssi_avg=round(float(r.mean()), 1), lqi_avg=round(float(np.mean(n["lqi"])), 1),
                        devices=len(n["devices"]), addresses=sorted(n["devices"])[:20], types=n["types"]))
    out.sort(key=lambda n: -n["frames"])
    ch_out = [dict(channel=c["channel"], ed_max=max(c["ed"]), ed_med=float(np.median(c["ed"])), frames=c["frames"], acks=c.get("acks", 0),
                   dwell_ms=c["dwell_ms"]) for c in sorted(chans.values(), key=lambda c: c["channel"])]
    return dict(networks=out, channels=ch_out)
