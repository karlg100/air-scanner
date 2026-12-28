#!/usr/bin/env python3
"""MCP server for ESP Air Scanner: lets an AI assistant query and control everything the web page can.

Two ways to connect (see docs/mcp.md):
  - stdio, e.g. from Claude Desktop through SSH:   ssh pi@air-scanner.local ~/venv/bin/python ~/air-scanner/mcp_server.py
  - Streamable HTTP, served by the web server:     http://air-scanner.local:8080/mcp

Every tool calls the same HTTP API the web page uses (AIRSCAN_URL, default http://127.0.0.1:8080), so the AI sees and
does exactly what a person at the page can, through the same checks. Responses are trimmed for an AI: spectra are
summarised (floor, peaks, a downsampled trace) instead of sent as encoded arrays, and times come with ISO strings.

No dependencies beyond the standard library and numpy. Protocol: MCP 2025-06-18 (tools), JSON-RPC 2.0.
"""
import os, sys, json, threading, time, base64, urllib.request, urllib.parse, urllib.error
import decoded

VERSION = "1.0"
PROTOCOL = "2025-06-18"
BASE = os.environ.get("AIRSCAN_URL", "http://127.0.0.1:%s" % os.environ.get("AIRSCAN_HTTP_PORT", "8080"))

INSTRUCTIONS = """ESP Air Scanner: a Raspberry Pi watching the radio spectrum with receiver plugins (ESP32 / ESP32-C5 running ESP-SDR,
RTL-SDR dongles). Bands: Wi-Fi 2.4 GHz (wifi), Wi-Fi 5 GHz (wifi5), DECT, cellular n41, 433/868/915 MHz ISM, 1090 MHz ADS-B,
plus a focus range. Levels are relative dB at fixed gain unless a band shows a dBm calibration.
Start with get_status, then whats_on_the_air for a band. To identify an unknown signal: focus on it (set_scan_mode), capture_iq,
then demodulate its bursts (and get_iq_samples for custom analysis). The scanner also does this by itself: signals it can't
name are captured and tried on every decoder, and those nothing decodes wait for you in list_unknown_signals (state needs_ai).
Work one out from get_unknown_signal, then test_classifier and save_classifier so the scanner knows it from then on. Detections carry a confidence: decoded / radio (confirmed from
packets) > high > likely > possible (spectral shape only). Times are Unix seconds; most tools take `seconds` (a window
ending now) or `t0`/`t1`. Actions change the live system: ask the user before flashing firmware, power-cycling USB,
turning radios off or relabelling their networks."""


# ---------------- HTTP client to the web API ----------------
def api(method, path, params=None, body=None, timeout=60):
    url = BASE + path + ("?" + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None}) if params else "")
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: msg = json.loads(e.read()).get("error")
        except Exception: msg = None
        raise ToolError(msg or f"{e.code} {e.reason}")
    except urllib.error.URLError as e:
        raise ToolError(f"the air-scanner web server isn't reachable at {BASE} ({e.reason})")


class ToolError(Exception):
    pass


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t)) if t else None


def win(a, default=None):
    """Window params for the web API from tool arguments."""
    if a.get("t0") is not None and a.get("t1") is not None: return dict(t0=a["t0"], t1=a["t1"])
    s = a.get("seconds", default)
    return dict(seconds=s) if s is not None else {}


def dec(s):
    """The web API's spectra: base64 uint8 at 0.5 dB steps."""
    import numpy as np
    return np.frombuffer(base64.b64decode(s), dtype=np.uint8).astype(np.float32) / 2.0


def band_grid(band):
    m = api("GET", "/api/meta")
    if band == "focus":
        g = (api("GET", "/api/scan").get("grid")) or {}
        if not g: raise ToolError("focus mode isn't on")
        return g["f_lo"], g["step"], m
    b = (m.get("bands") or {}).get(band)
    if not b: raise ToolError(f"unknown band {band}; bands: {', '.join(m.get('bands') or {})}")
    return b["f_lo"], b["step"], m


def summarise_spectrum(mean, mx, f_lo, step, points, offset=0.0):
    import numpy as np
    n = len(mx); f = f_lo + np.arange(n) * step
    floor = float(np.percentile(mean, 10))
    # peaks: local maxima of peak-hold 6 dB or more above the floor, merged within ~1% of the band
    hot = np.where(mx - floor >= 6)[0]; peaks = []
    if len(hot):
        runs = np.split(hot, np.where(np.diff(hot) > max(1, n // 100))[0] + 1)
        for r in runs:
            k = r[np.argmax(mx[r])]
            peaks.append(dict(freq_mhz=round(float(f[k]), 4), from_mhz=round(float(f[r[0]]), 4), to_mhz=round(float(f[r[-1]]), 4),
                              peak_db=round(float(mx[k]) + offset, 1), avg_db=round(float(mean[r].max()) + offset, 1),
                              over_floor_db=round(float(mx[k] - floor), 1)))
        peaks.sort(key=lambda p: -p["over_floor_db"])
    m = max(8, min(int(points), n)); idx = np.array_split(np.arange(n), m)
    trace = [[round(float(f[i].mean()), 4), round(float(mean[i].mean()) + offset, 1), round(float(mx[i].max()) + offset, 1)] for i in idx]
    return dict(floor_db=round(floor + offset, 1), peaks=peaks[:20], trace_columns=["freq_mhz", "mean_db", "max_db"], trace=trace,
                f_lo=f_lo, f_hi=round(float(f[-1]), 4), bin_mhz=step)


# ---------------- tools ----------------
TOOLS = {}


def tool(name, title, description, props=None, required=(), read_only=True, destructive=False, idempotent=None):
    def wrap(fn):
        TOOLS[name] = dict(fn=fn, spec=dict(
            name=name, title=title, description=description,
            inputSchema=dict(type="object", properties=props or {}, required=list(required), additionalProperties=False),
            annotations=dict(title=title, readOnlyHint=read_only, destructiveHint=destructive,
                             idempotentHint=read_only if idempotent is None else idempotent, openWorldHint=False)))
        return fn
    return wrap


BAND = dict(type="string", description="Band key, e.g. wifi, wifi5, dect, n41, ism433, ism915, adsb, focus; a wide-range receiver "
                                       "(RTL-SDR) can also sweep catalogue bands such as survey, fm, airband, marine, noaawx, "
                                       "ism315, sec345, ham2m, frs, pager, tvuhf, lte700, gpsl1 once assigned. list_bands has them all")
SECONDS = dict(type="number", description="Window length in seconds, ending now")
T0 = dict(type="number", description="Window start (Unix seconds); use with t1 instead of seconds")
T1 = dict(type="number", description="Window end (Unix seconds)")
WIN = dict(seconds=SECONDS, t0=T0, t1=T1)


@tool("get_status", "Scanner status", "Overview: receivers and their health, which receiver sweeps which band, last sweep, scan mode, "
      "dBm calibration, Pi power warnings, your APs' 5 GHz channels, and how many unknown signals wait for analysis (needs_ai).")
def t_status(a):
    m = api("GET", "/api/meta")
    rx = {"sdr24": m.get("sdr"), "sdr5": m.get("sdr5"), **(m.get("rx") or {})}
    recv = {}
    for k, v in (m.get("receivers") or {}).items():
        st = rx.get(k) or {}
        recv[k] = dict(name=v.get("name"), chip=v.get("chip"), driver=v.get("driver"), tunes_mhz=v.get("rx"), state=st.get("state"),
                       last_ok=iso(st.get("last_ok")), error=st.get("err"), bands=[b for b, d in (m.get("assign") or {}).items() if d == k])
    try: unknown = api("GET", "/api/unknowns")["counts"]
    except ToolError: unknown = None
    return dict(now=iso(m.get("now")), unknown_signals=unknown, last_sweep=iso(m.get("last_ts")), seconds_since_sweep=round(m["now"] - m["last_ts"]) if m.get("last_ts") else None,
                scan=m.get("scan"), band_assignment=m.get("assign"), receivers=recv, dbm_calibration=m.get("dbm_cal"),
                power=m.get("power") or (m.get("sdr") or {}).get("power"), your_ap_5ghz_blocks=m.get("my_ap5"), units=m.get("units"))


@tool("list_bands", "Bands", "Every band: frequency range, bin width, which receiver sweeps it, which receivers could, its named "
      "regions, group and region (US/EU). Opt-in catalogue bands (FM, airband, marine/AIS, NOAA weather, pagers, TV, LTE, "
      "satellites, a whole-range survey...) are only swept once assigned with assign_band.")
def t_bands(a):
    m = api("GET", "/api/meta"); hw = api("GET", "/api/hw")
    out = {}
    for k, b in (m.get("bands") or {}).items():
        out[k] = dict(label=b.get("label"), f_lo=b.get("f_lo"), f_hi=b.get("f_hi") or round(b["f_lo"] + b["step"] * (b["n"] - 1), 3),
                      bin_mhz=b.get("step"), swept_by=(m.get("assign") or {}).get(k), about=b.get("about") or None,
                      regions={c: r[0] for c, r in (b.get("regions") or {}).items()} or None,
                      group=b.get("group"), region=b.get("region"), opt_in=not b.get("auto", True) or None, custom=b.get("custom") or None,
                      sweep_every_s=b.get("every_s"))
    can = {}
    for d in hw.get("devices", []):
        for c in d.get("config", []):
            if c.get("type") == "pills":
                for o in c.get("options", []):
                    if o.get("supported") != "no": can.setdefault(o["id"], []).append(f"{d['id']}" + (" (partial)" if o.get("supported") == "partial" else ""))
    for k in out: out[k]["receivers_that_can"] = can.get(k, [])
    return out


@tool("get_hardware", "Hardware", "Every hardware item the page shows (receivers, devices found but not set up yet, Bluetooth, the Pi's Wi-Fi, "
      "touchscreen, power, USB): state, details, current settings with their limits, and available actions.",
      dict(refresh=dict(type="boolean", description="Re-check now instead of using the last few seconds' result")))
def t_hw(a):
    hw = api("GET", "/api/hw", dict(force="1" if a.get("refresh") else None))
    out = []
    for d in hw.get("devices", []):
        cfg = []
        for c in d.get("config", []):
            e = {k: c.get(k) for k in ("key", "label", "type", "value", "min", "max", "step", "help") if c.get(k) is not None}
            if c.get("type") == "pills": e["options"] = [dict(band=o["id"], on=o["on"], supported=o["supported"], note=o.get("note") or None) for o in c["options"]]
            cfg.append(e)
        out.append(dict(id=d["id"], name=d.get("name"), state=d.get("state"), summary=d.get("summary"), receiver=d.get("receiver", False),
                        **({"can_scan_mhz": d["ranges"]} if d.get("ranges") else {}),
                        candidate=d.get("candidate", False), details=d.get("details"), settings=cfg,
                        actions=[dict(id=x["id"], label=x["label"], needs_confirm=bool(x.get("confirm"))) for x in d.get("actions", [])],
                        job=d.get("job")))
    return dict(devices=out)


@tool("whats_on_the_air", "What's on the air", "Signals identified in a band over a recent window: label, frequency range, confidence "
      "(decoded/radio = confirmed from packets; high/likely/possible = from the spectrum), evidence. For longer than 30 minutes, or when each was seen: detection_timeline.",
      dict(band=BAND, seconds=dict(type="number", description="How far back to look, 20-1800 s (default 120)")), ["band"])
def t_air(a):
    r = api("GET", "/api/classify", dict(band=a["band"], seconds=a.get("seconds", 120)), timeout=120)
    dets = [dict(label=d.get("label"), from_mhz=round(d["lo"], 4), to_mhz=round(d["hi"], 4), confidence=d.get("confidence"), kind=d.get("kind"),
                 evidence=d.get("evidence"),
                 **({"decoded": [dict(model=e.get("model"), id=e.get("id"), readings=e.get("brief"), packets=e.get("n")) for e in d["decoded"]]}
                    if isinstance(d.get("decoded"), list) else {"packet_confirmed": d["decoded"]} if isinstance(d.get("decoded"), bool) else {}),
                 **({"media": d["media"]} if d.get("media") else {}), **({"unknown_signal": d["case"]} if d.get("case") else {}))
            for d in r.get("detections", [])]
    return dict(band=a["band"], floor_db=r.get("floor"), sweeps=r.get("sweeps"), window=[iso(r.get("t0")), iso(r.get("t1"))], detections=dets,
                **({"note": "only the last 30 minutes: use detection_timeline for a longer window"} if float(a.get("seconds") or 0) > 1800 else {}))


@tool("detection_timeline", "Detection timeline", "When each kind of signal was present in a band over a longer window (the page's "
      "'on the air' timeline): per label, the spans it was seen.", dict(band=BAND, **WIN), ["band"])
def t_timeline(a):
    r = api("GET", "/api/classify_timeline", dict(band=a["band"], **win(a, 3600)), timeout=180)
    return r


@tool("get_spectrum", "Spectrum", "A band's spectrum, summarised: noise floor, the strongest peaks, and a downsampled trace of average and "
      "peak-hold levels. Latest sweeps by default, or averaged over t0..t1.",
      dict(band=BAND, t0=T0, t1=T1, points=dict(type="integer", description="Trace points (default 120, max 1000)")), ["band"])
def t_spectrum(a):
    f_lo, step, m = band_grid(a["band"])
    if a.get("t0") is not None and a.get("t1") is not None:
        r = api("GET", "/api/spectrum_at", dict(band=a["band"], t0=a["t0"], t1=a["t1"]))
        if not r: raise ToolError("no sweeps in that window")
        mean, mx, when = dec(r["mean_avg"]), dec(r["max_hold"]), dict(t0=iso(r["t0"]), t1=iso(r["t1"]), sweeps=r["sweeps"])
    else:
        r = api("GET", "/api/latest", dict(band=a["band"]))
        if not r: raise ToolError(f"no sweeps of {a['band']} yet (is a receiver assigned to it?)")
        mean, mx, when = dec(r["mean_avg"]), dec(r["max_hold"]), dict(latest=iso(r["ts"]), over_seconds=round(r.get("window_s") or 0))
    cal = ((m.get("dbm_cal") or {}).get(a["band"]) or {}).get("offset") if isinstance(m.get("dbm_cal"), dict) else None
    out = summarise_spectrum(mean, mx, f_lo, step, min(int(a.get("points") or 120), 1000), offset=cal or 0.0)
    out.update(band=a["band"], units="dBm (approx.)" if cal else m.get("units"), **when)
    return out


@tool("get_channel_metrics", "Noise floor and levels", "Per-channel / per-region noise floor (10th percentile), average level and peak "
      "over time: 2.4 GHz channels 1-13, 5 GHz channels (1000+ch), DECT EU/US (101/102), n41 (141), sub-GHz bands (4433, 4868, 4915, 5090), "
      "focus (900). Returns a summary per channel and, if asked, the time series.",
      dict(**WIN, channels=dict(type="array", items=dict(type="string"), description="Codes to include (default all)"),
           series=dict(type="boolean", description="Include the bucketed time series"), buckets=dict(type="integer", description="Time buckets (default 48)")))
def t_metrics(a):
    r = api("GET", "/api/metrics", dict(**win(a, 86400), buckets=a.get("buckets", 48)))
    want = set(map(str, a.get("channels") or [])) or None
    out = {}
    for ch, rows in (r.get("series") or {}).items():
        if want and ch not in want or not rows: continue
        fl = [x[1] for x in rows]; lv = [x[2] for x in rows]; pk = [x[3] for x in rows]
        e = dict(floor_now=fl[-1], floor_min=min(fl), floor_max=max(fl), level_avg=round(sum(lv) / len(lv), 1), peak_max=max(pk), last=iso(rows[-1][0]))
        if a.get("series"): e["series"] = [[iso(x[0]), x[1], x[2], x[3]] for x in rows]
        out[ch] = e
    return dict(window=[iso(r.get("t0")), iso(r.get("t1"))], columns=["time", "floor", "level", "peak"] if a.get("series") else None, channels=out)


@tool("list_wifi_networks", "Wi-Fi networks", "Wi-Fi networks the receiver's own radio heard (ESP32-C5 survey): SSID, BSSID, AP name, "
      "yours or a neighbour's (and why), channel and width, signal in dBm, clients, BSS colour. Plus the grouped access points and SSIDs.",
      dict(seconds=dict(type="number", description="Window (default 1800)"), band=dict(type="string", enum=["2.4", "5"], description="Only this band"),
           owner=dict(type="string", enum=["mine", "neighbour"], description="Only yours or only neighbours'")))
def t_wifi(a):
    m = api("GET", "/api/modem", dict(seconds=a.get("seconds", 1800)))
    nets = [dict(ssid=n.get("ssid"), ssid_label=n.get("ssid_name"), bssid=n["bssid"], ap=n.get("ap_name"), ap_id=n.get("ap_id"), owner=n.get("owner"),
                 why=n.get("owner_why"), band=n.get("band"), channel=n.get("channel"), width_mhz=n.get("width"), rssi_dbm=n.get("rssi"),
                 clients=n.get("clients"), bss_color=n.get("color"), last_heard=iso(n.get("last")))
            for n in m.get("networks", []) if (not a.get("band") or n.get("band") == a["band"]) and (not a.get("owner") or n.get("owner") == a["owner"])]
    o = m.get("owners") or {}
    return dict(last_survey=iso(m.get("last_survey")), pi_connected_to=o.get("pi"), networks=nets, access_points=o.get("aps"), ssids=o.get("ssids"))


@tool("list_zigbee_networks", "Zigbee / Thread networks", "802.15.4 networks (Zigbee, Thread, Matter) the receiver's own 802.15.4 radio "
      "heard in the last 6 hours: PAN IDs, channel, devices, frames, signal.")
def t_zigbee(a):
    return api("GET", "/api/modem", dict(seconds=1800)).get("zigbee")


@tool("list_bluetooth_devices", "Bluetooth devices", "BLE devices the Pi's Bluetooth adapter heard (passive scan): address, name, maker, kind, "
      "signal. Phones rotate addresses every ~15 min, so counts over long windows run high.", dict(**WIN))
def t_ble(a):
    return api("GET", "/api/ble", win(a, 300))


@tool("list_decoded", "What signals said", "Decoded data from every band, one entry per thing: aircraft (call sign, altitude, speed, position), radio stations "
      "(call sign, what's playing), lightning, sensors and meters, cars by their tire pressure sensors (which sensors are one car is a guess; with id, the log of its visits), and with kind nearby one merged list of Bluetooth and Zigbee devices, connections and networks (data.heard: chip, raw, radio). fields are for reading, data holds raw numbers, line_ts and at say how old a value is.",
      dict(seconds=dict(type="number", description="Window (default 3600)"), kind=dict(type="string", enum=list(decoded.KINDS)), band=BAND,
           id=dict(type="string", description="With kind: how this one thing changed (the songs a station played), newest first"),
           model=dict(type="string", description="With id, for a sensor: its model")))
def t_list_decoded(a):
    if a.get("id"):
        if not a.get("kind"): raise ValueError("id needs kind")
        r = api("GET", "/api/decoded/history", {k: a[k] for k in ("kind", "id", "model") if a.get(k)} | dict(seconds=a.get("seconds", 86400)))
        return dict(rows=[dict(e, ts=iso(e["ts"])) for e in r["rows"]])
    r = api("GET", "/api/decoded", {k: a[k] for k in ("kind", "band") if a.get(k)} | dict(seconds=a.get("seconds", 3600)))
    keep = lambda e: {k: iso(v) if k in ("first", "last", "line_ts", "pos_ts") else {f: iso(t) for f, t in v.items()} if k == "at" else v
                      for k, v in e.items() if v not in (None, {}, "")}
    return dict(counts={k["id"]: k["n"] for k in r["kinds"]}, items=[keep(e) for e in r["items"][:150]], lightning_strikes=len(r["strikes"]))


@tool("get_decoded_packets", "Decoded from raw captures", "What the packet decoders found in raw I/Q captures: 802.11 headers and rates, "
      "BLE, 802.15.4 frames, DECT base stations, LTE/NR checks, burst inventory per band, and devices rtl_433 decoded on the ISM bands.",
      dict(seconds=dict(type="number", description="Window (default 900, max 86400)")))
def t_decoded(a):
    r = api("GET", "/api/rawcap", dict(seconds=a.get("seconds", 900)))
    return dict(decoded=r.get("decoded"), ble_packets=r.get("ble"), ofdm=r.get("ofdm"), recent_packets=(r.get("packets") or [])[:20])


@tool("get_pi_wifi_link", "The Pi's Wi-Fi link", "The scanner Pi's own Wi-Fi connection over time (it transmits right next to the receivers), "
      "and periods when its radio was turned off ('quiet').", dict(seconds=dict(type="number", description="Window (default 86400)")))
def t_pilink(a):
    s = a.get("seconds", 86400)
    return dict(link=api("GET", "/api/pilink", dict(seconds=s)), quiet=api("GET", "/api/quiet", dict(seconds=s)))


@tool("list_events", "Event tags", "Event tags on the timeline (e.g. 'microwave on'), and recently used texts.", dict(**WIN))
def t_events(a):
    r = api("GET", "/api/events", win(a, 86400))
    for e in r.get("events", []): e["time"] = iso(e.get("ts"))
    return r


@tool("add_event", "Add or edit an event tag", "Tag a moment on the timeline (shown on every waterfall). Without id: adds a tag "
      "(ts defaults to now). With id: changes that tag's text and/or time.",
      dict(text=dict(type="string", description="What happened (max 200 characters)"), ts=dict(type="number", description="When (Unix seconds)"),
           id=dict(type="integer", description="An existing tag to edit")), read_only=False, idempotent=False)
def t_event_add(a):
    body = {k: a[k] for k in ("text", "ts", "id") if a.get(k) is not None}; body["source"] = "ai"
    return api("POST", "/api/events", body=body)


@tool("delete_event", "Delete an event tag", "Remove an event tag by id.", dict(id=dict(type="integer")), ["id"], read_only=False, destructive=True)
def t_event_del(a):
    return api("POST", "/api/events/delete", body=dict(id=a["id"]))


@tool("get_scan_mode", "Scan mode", "Full scan (every assigned band) or focus mode (one range at fine resolution), and the focus grid.")
def t_scan_get(a):
    return api("GET", "/api/scan")


@tool("set_scan_mode", "Set scan mode", "Switch to focus mode on lo..hi MHz (0.05-300 MHz wide; the receiver that covers it sweeps only that, "
      "at fine resolution), or back to full scan.",
      dict(mode=dict(type="string", enum=["full", "focus"]), lo=dict(type="number", description="MHz"), hi=dict(type="number", description="MHz")),
      ["mode"], read_only=False, idempotent=True)
def t_scan_set(a):
    return api("POST", "/api/scan", {k: a[k] for k in ("mode", "lo", "hi") if a.get(k) is not None})


@tool("capture_iq", "Capture I/Q", "Take raw I/Q captures of lo..hi MHz with the receiver that covers it, analyse them (bursts, modulation, "
      "decoded frames) and save SigMF files. With wait (default true) it returns the analysis when done (up to ~2 min). The newest 20 captures made this way are kept; they never "
      "replace those made on the web page.",
      dict(lo=dict(type="number", description="MHz"), hi=dict(type="number", description="MHz"),
           n=dict(type="integer", description="Active captures wanted (2-60, default 24)"), seconds=dict(type="number", description="Capture time limit (3-120, default 20)"),
           msps=dict(type="number", description="Sample rate in million samples a second (default: the receiver's choice). An ESP32 records 16,380 samples at a "
                     "time, so a lower rate, such as 8 or 4, records longer without a break; signals just outside the range can then fold in"),
           gapfree=dict(type="boolean", description="Record `seconds` (default 5, at most 60) without a break instead of separate captures, leaving silence out. "
                        "Finds rare bursts and gives exact times: the result's `recording` lists the kinds of burst and how regularly each repeats. A busy signal fills the board's memory after "
                        "about 2 s: from `complete_s` on, parts are missing, and the kinds cover only the time before. "
                        "Needs an ESP32-C5 with the current firmware (2.4 and 5 GHz). msps defaults to 8, at most 20; 2 or 1 for narrow signals with newer firmware"),
           squelch_db=dict(type="number", description="With gapfree: keep what is this far over the noise (default 6). 0 keeps everything, for about 4 million samples"),
           bits=dict(type="integer", enum=[4, 8], description="With gapfree: 4 records samples in half the room, so a busy signal lasts two to three times as long before parts "
                     "go missing, but each sample is coarser (about 20 dB of range within 64 samples; msps at most 8). Default 8. Use it when `complete_s` came out short"),
           wait=dict(type="boolean", description="Wait for the analysis (default true)")), ["lo", "hi"], read_only=False, idempotent=False)
def t_iq(a):
    return _wait_iq(api("POST", "/api/iq", {k: int(a[k]) if k in ("gapfree", "bits") else a[k] for k in ("lo", "hi", "n", "seconds", "msps", "gapfree", "squelch_db", "bits")
                                            if a.get(k) is not None}), a.get("wait"),
                    lambda i: t_iq_get(dict(id=i)))


def _wait_iq(req, wait, result):
    """Wait for a capture to be taken and analysed, then return result(id)."""
    if wait is False: return dict(request=req, note="poll list_iq_captures, then get_iq_capture with this id")
    end = time.time() + float(req.get("seconds", 20)) + 90
    while time.time() < end:
        time.sleep(2)
        st = (api("GET", "/api/iq").get("request") or {})
        if st.get("id") == req["id"] and st.get("state") in ("done", "failed"):
            if st["state"] == "failed": raise ToolError("capture failed: " + str(st.get("error")))
            return result(req["id"])
    return dict(request=req, note="still running; call get_iq_capture later")


@tool("get_video_still", "Still picture from analog video", "Try to make one black-and-white picture of an analog video signal at 2.4 or 5 GHz (FPV drone, wireless "
      "camera, video sender): records a quarter second, about 16 MHz wide, and looks for NTSC or PAL lines. Returns the picture, or why there is "
      "none and what the signal looks like instead. Digital video (Wi-Fi cameras, most drones sold today) can't be shown. Needs an ESP32-C5 with the current firmware.",
      dict(mhz=dict(type="number", description="Middle of the signal, within 2 MHz or so, e.g. 5865 (a drone video channel)")), ["mhz"], read_only=False, idempotent=False)
def t_video_still(a):
    import base64
    r = _wait_iq(api("POST", "/api/video/still", body=dict(mhz=a["mhz"])), True, lambda i: api("GET", "/api/iq/result", dict(id=i)))
    if "still" not in r: return dict(error=r.get("error"), id=r.get("id")) if r.get("error") else r
    out = dict(id=r["id"], mhz=a["mhz"], still=r["still"], verdict=r.get("verdict"), note="more about the signal: get_iq_capture with this id")
    if r["still"].get("file"):
        with urllib.request.urlopen(BASE + "/api/picture?" + urllib.parse.urlencode(dict(file=r["still"]["file"])), timeout=60) as f: out["_image"] = dict(data=base64.b64encode(f.read()).decode(), mimeType="image/png")
    return out


@tool("list_iq_captures", "I/Q captures", "Saved I/Q capture sessions (newest first) and the state of the one in progress.")
def t_iq_list(a):
    r = api("GET", "/api/iq")
    for s in r.get("sessions", []): s["time"] = iso(s.get("ts"))
    return r


@tool("get_iq_capture", "I/Q capture result", "The analysis of one I/Q capture: verdict, groups of similar bursts (label, centre, width, "
      "modulation guess, examples), decoded frames, and the SigMF file names.", dict(id=dict(type="string")), ["id"])
def t_iq_get(a):
    r = api("GET", "/api/iq/result", dict(id=a["id"]))
    def slim(x, depth=0):
        if isinstance(x, dict): return {k: slim(v, depth + 1) for k, v in x.items()
                                        if not k.startswith("img") and k not in ("spectrogram", "psd", "png", "trace", "mag")}
        if isinstance(x, list): return [slim(v, depth + 1) for v in x[:30]] if not (x and isinstance(x[0], (int, float)) and len(x) > 64) else f"[{len(x)} values]"
        return x
    out = slim(r); out["files_url"] = {e: f"{getattr(PUBLIC, 'url', None) or BASE}/api/iq/file?id={a['id']}&ext={e}" for e in ("sigmf-meta", "sigmf-data")}
    return out


SEL = dict(id=dict(type="string", description="Capture id from capture_iq / list_iq_captures"),
           group=dict(type="integer", description="Burst group index in get_iq_capture's groups (default 0)"),
           example=dict(type="integer", description="Example burst within the group (default 0)"),
           cap=dict(type="integer", description="Or: capture segment index (per_capture.i), instead of group"),
           start=dict(type="integer", description="With cap: first sample of the burst in that segment"),
           n=dict(type="integer", description="With cap: burst length in samples"),
           center_mhz=dict(type="number", description="Tune to this frequency (default: the group's centre)"),
           bw_khz=dict(type="number", description="Filter bandwidth (default: 1.5x the group's width, at least 50 kHz)"),
           burst_only=dict(type="boolean", description="Only the example burst, not its whole capture segment (default false: "
                                                       "an on-off keyed packet is many short bursts, so the segment is what demodulates)"))


def _sel(a):
    return {k: (("1" if a[k] else None) if isinstance(a[k], bool) else a[k]) for k in SEL if a.get(k) is not None}


@tool("demodulate", "Demodulate a burst", "Turn a burst from an I/Q capture into pulses, symbols and bits, to work out a signal the "
      "built-in decoders don't know. Tunes to the burst, filters and decimates, then: OOK/ASK -> pulse and gap widths "
      "(clustered, like rtl_433 -A), line code (PWM / PPM / NRZ, with a Manchester decode when it fits), bits per packet "
      "with repeats; FSK -> frequency levels, deviation, symbol rate, bits, preamble and the sync word after it. Narrow "
      "OOK/FSK bursts also go to rtl_433 (if installed) to try its 200+ device decoders. Envelope (and frequency) traces "
      "are included. DQPSK (wireless speakers and other digital links) -> symbol rate, and each burst's carrier and bits. Bit conventions follow rtl_433 (PWM short pulse = 1). Use after capture_iq / get_iq_capture.",
      dict(SEL, mode=dict(type="string", enum=["auto", "ook", "fsk", "dqpsk", "fm", "am"], description="Default auto")), ["id"])
def t_demod(a):
    return api("GET", "/api/iq/demod", dict(_sel(a), mode=a.get("mode")), timeout=90)


@tool("get_iq_samples", "Raw I/Q samples", "Raw complex samples of a burst from an I/Q capture, tuned to its centre, filtered and "
      "decimated (or raw=true for the receiver's samples as captured). 'pairs': up to 1024 [I, Q] int8 pairs; 'base64': up "
      "to 16384 samples as SigMF ci8. Includes the sample rate, centre and scale. For custom analysis when demodulate "
      "isn't enough; the full recording is the SigMF file (get_iq_capture's files_url).",
      dict(SEL, format=dict(type="string", enum=["pairs", "base64"]), max_samples=dict(type="integer"),
           raw=dict(type="boolean", description="Unfiltered samples at the capture rate")), ["id"])
def t_samples(a):
    return api("GET", "/api/iq/samples", dict(_sel(a), format=a.get("format"), max_samples=a.get("max_samples"),
                                              raw="1" if a.get("raw") else None), timeout=60)


@tool("get_iq_picture", "Look at a capture", "A picture of a burst from an I/Q capture, to see what kind of signal it is: spectrogram on top, "
      "signal strength in the middle, frequency at the bottom, on one time axis. Shows keying, FSK levels, chirps, preambles and frame "
      "structure at a glance. Without start and n it shows the whole capture segment; zoom in with cap, start and n.", dict(SEL), ["id"])
def t_iq_picture(a):
    r = api("GET", "/api/iq/picture", dict(_sel(a), json="1"), timeout=60)
    return dict({k: v for k, v in r.items() if k != "png"}, _image=dict(data=r["png"], mimeType="image/png"))


# ---- unknown signals: what the scanner captured by itself and couldn't decode ----
HOW_TO = """1. Read `captures[].features`: each entry is one demodulated capture segment (pulse and gap widths, line code, packets; or FSK rate,
   deviation, preamble, sync). A first or last packet may be cut off by the segment's edge; trust what repeats.
2. Look at it: get_iq_picture (id = the capture's sid, cap = a segment). Then demodulate with another mode, centre or bandwidth, or
   get_iq_samples for your own analysis. capture_unknown_signal takes a fresh, longer capture.
3. Compare packets: fixed bits are the preamble, sync and device ID; changing ones are counters, readings and checksums. An electrical
   source (switching supply, motor, display) has a regular pattern and no packet structure: say so rather than force a decode.
   `result.screen` compares the level during redraws of the Pi's own touchscreen, a known source, with all other moments; `ok` means it's the screen.
4. test_classifier with a rule for this signal, until it fits here and leaves other cases alone. Then save_classifier.
   If it isn't worth naming, resolve_unknown_signal with state dismissed. Report what is measured and what is inferred."""

RULE = dict(type="object", description="The classifier, as data. name: what to call the signal (say \"unidentified 434.35 MHz remote\" if that's all you know). "
            "about: your evidence. sweep: where it's found, and optionally how wide it looks and how often it's on (as whats_on_the_air shows it). "
            "iq: what its captures have to look like; every value you give has to fit. flex: an rtl_433 -X decoder spec without the name, e.g. "
            "m=OOK_PWM,s=225,l=415,r=4000,bits>=40,get=@0:{8}:id,get=@8:{12}:temperature_raw . With flex, rtl_433 also listens for it on the ISM bands "
            "and its fields show up as decoded readings. Without iq or flex the name stays a guess, marked with a question mark.",
            required=["name", "sweep"], additionalProperties=False, properties=dict(
    name=dict(type="string"), about=dict(type="string"),
    sweep=dict(type="object", required=["lo", "hi"], additionalProperties=False, properties=dict(
        lo=dict(type="number", description="MHz"), hi=dict(type="number", description="MHz"), min_width_khz=dict(type="number"), max_width_khz=dict(type="number"),
        min_duty=dict(type="number", description="Share of sweeps it shows in, 0-1"), max_duty=dict(type="number"))),
    iq=dict(type="object", required=["modulation"], additionalProperties=False, properties=dict(
        modulation=dict(type="string", enum=["ook", "fsk", "dqpsk"]), coding=dict(type="string", enum=["PWM", "PPM", "NRZ"]),
        pulse_us=dict(type="array", items=dict(type="number"), description="Pulse widths (OOK). List all the common ones: each must be there, and together they must cover 60% of the pulses"),
        gap_us=dict(type="array", items=dict(type="number")), symbol_rate_kbaud=dict(type="number"), deviation_khz=dict(type="number"),
        bits_contain=dict(type="string", description="Bits every packet holds, e.g. the sync word, as 0s and 1s"),
        min_bits=dict(type="integer"), max_bits=dict(type="integer"), tolerance=dict(type="number", description="Default 0.15 (15%)"))),
    flex=dict(type="string")))
CASE = dict(type="integer", description="The unknown signal's id")


@tool("list_unknown_signals", "Unknown signals", "Signals the scanner couldn't name. It captures their I/Q by itself and tries every decoder it has. "
      "States: waiting (not captured yet), identified (a decoder recognised the capture), needs_ai (captured, nothing decoded it: these are for you), "
      "solved (a learned classifier names it), dismissed.",
      dict(state=dict(type="string", enum=["waiting", "identified", "needs_ai", "solved", "dismissed"]), band=BAND))
def t_unknowns(a):
    r = api("GET", "/api/unknowns", dict(state=a.get("state"), band=a.get("band")))
    for k in r["signals"]: k.update(first=iso(k["first"]), last=iso(k["last"]), captured=iso(k["captured"]))
    r["total"] = len(r["signals"]); r["signals"] = r["signals"][:60]
    return r


@tool("get_unknown_signal", "One unknown signal", "Everything measured about an unknown signal: its captures, how each demodulated (pulses, line code, "
      "symbol rate, bits), what the segments agree on, and how to take it further. The capture ids work with get_iq_picture, demodulate, "
      "get_iq_samples and get_iq_capture.", dict(id=CASE), ["id"])
def t_unknown(a):
    r = api("GET", "/api/unknowns/one", dict(id=a["id"]))
    for i, p in enumerate(r["captures"]):
        p["time"] = iso(p.pop("ts"))
        if i: p["features"] = f"{len(p['features'])} segments; use demodulate with id {p['sid']}"      # the newest is enough to start from
    return dict(r, first=iso(r["first"]), last=iso(r["last"]), captured=iso(r["captured"]), how_to=HOW_TO)


@tool("capture_unknown_signal", "Capture an unknown signal again", "Take a new I/Q capture of an unknown signal and run every decoder and learned "
      "classifier on it. Sweeping pauses meanwhile. Use more seconds for a signal that comes rarely.",
      dict(id=CASE, seconds=dict(type="number", description="3-120, default 20"), n=dict(type="integer", description="Active captures wanted, 2-60, default 24"),
           msps=dict(type="number", description="Sample rate in million samples a second (default: the receiver's choice). An ESP32 records 16,380 samples at a "
                     "time, so a lower rate, such as 8 or 4, records longer without a break; signals just outside the range can then fold in"),
           wait=dict(type="boolean", description="Wait for the result (default true)")), ["id"], read_only=False, idempotent=False)
def t_unknown_capture(a):
    return _wait_iq(api("POST", "/api/unknowns/capture", body={k: a[k] for k in ("id", "seconds", "n", "msps") if a.get(k) is not None}), a.get("wait"),
                    lambda _: t_unknown(dict(id=a["id"])))


@tool("resolve_unknown_signal", "Dismiss or requeue an unknown signal", "dismissed: not worth more work; it won't be captured again. waiting: have the "
      "scanner capture it again when it next shows. note: why, for whoever looks next.",
      dict(id=CASE, state=dict(type="string", enum=["dismissed", "waiting"]), note=dict(type="string")), ["id", "state"], read_only=False, idempotent=True)
def t_unknown_state(a):
    return api("POST", "/api/unknowns/state", body={k: a[k] for k in ("id", "state", "note") if a.get(k) is not None})


@tool("list_classifiers", "Learned classifiers", "The classifiers added for unknown signals: their rules, and where captures confirmed them.")
def t_classifiers(a):
    r = api("GET", "/api/classifiers")
    for k in r["classifiers"]: k["created"] = iso(k["created"])
    return r


@tool("test_classifier", "Test a classifier", "Try a classifier without saving it: does it fit the unknown signal's captures (and if not, why), which other "
      "unknown signals would it also match, and which signals in the current sweeps would it name.", dict(rule=RULE, case=CASE), ["rule"])
def t_rule_test(a):
    return api("POST", "/api/classifiers/test", body=dict(rule=a["rule"], case=a.get("case")), timeout=180)


@tool("save_classifier", "Add a classifier", "Add a classifier to the scanner. With case, it's refused unless it fits that signal's captures; other "
      "open cases that fit are solved with it. From then on, signals that match carry its name.",
      dict(rule=RULE, case=CASE), ["rule"], read_only=False, idempotent=False)
def t_rule_save(a):
    return api("POST", "/api/classifiers", body=dict(rule=a["rule"], case=a.get("case")), timeout=180)


@tool("delete_classifier", "Delete a learned classifier", "Remove a learned classifier. The signals it named are unknown again.",
      dict(id=dict(type="integer")), ["id"], read_only=False, destructive=True, idempotent=True)
def t_rule_delete(a):
    return api("POST", "/api/classifiers/delete", body=dict(id=a["id"]))


@tool("configure_receiver", "Configure a receiver or device", "Change a setting shown on a hardware card: key 'enabled' (true/false), "
      "'bands' (list of band keys this receiver should sweep), or any key from that receiver's settings in get_hardware (gain, dwell_ms, "
      "raw_every, survey intervals, ppm, bias_tee, listen_s, ...). Device 'ble' with key 'scan' turns the Bluetooth scan on or off.",
      dict(device=dict(type="string", description="Receiver id (sdr24, sdr5, rtl0, ...) or 'ble'"), key=dict(type="string"), value={}),
      ["device", "key", "value"], read_only=False, idempotent=True)
def t_config(a):
    return api("POST", "/api/hw/config", body=dict(device=a["device"], key=a["key"], value=a["value"]))


@tool("get_scan_time", "How receivers divide their time", "For each receiver: the jobs it divides its time over (sweeps, listening for sensors, aircraft, radio "
      "stations, surveys...), each one's share in percent, whether shares are set (on) or it runs by its own clocks, and what each job really got in the last "
      "hour: percent, seconds between turns, longest wait.", dict(), [])
def t_time(a):
    return api("GET", "/api/time")


@tool("set_scan_time", "Divide a receiver's time", "Give jobs of a receiver a share of its time, in percent (job ids from get_scan_time, e.g. {\"listen:ism315:rtl_433\": 30}). "
      "Jobs you leave out divide the rest in the proportion they had. Works at once and stays after a restart. on=false goes back to the receiver's own clocks and keeps the numbers.",
      dict(receiver=dict(type="string"), shares=dict(type="object", description="{job id: percent}; 0 stops a job; sweeps need at least 5"),
           turns=dict(type="object", description="{job id: seconds per turn, 3-30}, for listening jobs"),
           sweep_every=dict(type="object", description="{band: sweep it every N rounds}"), on=dict(type="boolean")),
      ["receiver"], read_only=False, idempotent=True)
def t_time_set(a):
    return api("POST", "/api/time", body={k: v for k, v in dict(rx=a["receiver"], shares=a.get("shares"), turns=a.get("turns"), every=a.get("sweep_every"), on=a.get("on", True)).items() if v is not None})


@tool("assign_band", "Assign a band", "Give a band to a receiver (it moves from the receiver that had it), or stop a receiver sweeping it.",
      dict(device=dict(type="string"), band=BAND, on=dict(type="boolean", description="true: sweep it here; false: stop")),
      ["device", "band", "on"], read_only=False, idempotent=True)
def t_assign(a):
    return api("POST", "/api/hw/config", body=dict(device=a["device"], key="bands", value=dict(band=a["band"], on=a["on"])))


@tool("add_scan_range", "Add a custom scan range", "Define your own band: any lo..hi MHz a receiver here can tune (e.g. a "
      "baby monitor at 462-463.5 MHz), with a name, and optionally start a receiver sweeping it. It then works like any band: "
      "whats_on_the_air, get_spectrum, detection_timeline, capture_iq. Resolution is picked from the width unless step is given. "
      "Every band a receiver sweeps lengthens its cycle (see get_band_overview / list_bands).",
      dict(label=dict(type="string", description="Short name, up to 40 characters"), lo=dict(type="number", description="MHz"),
           hi=dict(type="number", description="MHz"), step=dict(type="number", description="Bin width in MHz (optional)"),
           receiver=dict(type="string", description="Receiver id to sweep it (optional; see get_hardware)")),
      ["label", "lo", "hi"], read_only=False, idempotent=False)
def t_add_range(a):
    return api("POST", "/api/custom-range", body={k: a.get(k) for k in ("label", "lo", "hi", "step", "receiver") if a.get(k) is not None})


@tool("delete_scan_range", "Delete a custom scan range", "Remove a custom range you added (band key like u1, from list_bands): its receiver "
      "stops sweeping it; recorded data ages out as usual.", dict(band=dict(type="string")), ["band"],
      read_only=False, destructive=True, idempotent=True)
def t_del_range(a):
    return api("POST", "/api/custom-range/delete", body=dict(key=a["band"]))


@tool("get_band_overview", "Band summaries", "One summary per band being scanned or with data in the window (the web page's band "
      "cards): receiver and its state, last sweep, how often it repeats, measured or estimated seconds per sweep, floor, strongest "
      "peak, how busy the band is, the classifier's detections by confidence and the top few, decoded devices. Also each "
      "receiver's cycle time. Start here for 'what's going on across all bands'.",
      dict(seconds=dict(type="number", description="Window, 60-86400 s (default 900)")), [])
def t_overview(a):
    r = api("GET", "/api/overview", dict(seconds=a.get("seconds") or 900))
    for c in r.get("cards", []): c.pop("spark", None)
    return r


@tool("play_on_pi_speaker", "Play a station on the Pi's speaker", "Demodulate a station and play it through the Pi's headphone "
      "jack for a while: AM (AM broadcast, airband, CB), wfm (FM broadcast), nfm (FM voice: NOAA weather, marine, FRS, ham "
      "repeaters), usb/lsb (SSB: ham HF). mode auto picks the usual one for the frequency. The receiver pauses its sweeps "
      "while it plays. For the person near the Pi; you can't hear it yourself.",
      dict(mhz=dict(type="number"), mode=dict(type="string", enum=["auto", "am", "wfm", "nfm", "usb", "lsb"]),
           minutes=dict(type="number", description="1-240, default 10"), receiver=dict(type="string"),
           decode=dict(type="string", enum=["wefax", "sstv", "auto"], description="also decode pictures from the audio (see list_pictures)")),
      ["mhz"], read_only=False, idempotent=False)
def t_play_pi(a):
    return api("POST", "/api/audio/start", body=dict(mhz=a["mhz"], mode=a.get("mode") or "auto", pi=True,
                                                     minutes=a.get("minutes") or 10, rx=a.get("receiver"), decoder=a.get("decode")))


@tool("stop_audio", "Stop playing audio", "Stop whatever station is playing (on the Pi's speaker or in a browser); the receiver "
      "goes back to sweeping. Also reports what was playing.", {}, [], read_only=False, idempotent=True)
def t_stop_audio(a):
    st = api("GET", "/api/audio")
    api("POST", "/api/audio/stop", body={})
    return dict(stopped=st.get("request"), was=st.get("state"))


@tool("read_radio_stations", "Read every radio station now", "Go over the whole FM band at once (about 3 minutes; sweeps on that receiver pause) and read what "
      "each station sends: call sign, name, song and artist, programme type, HD Radio channels. Without this, stations are read a part of "
      "the band at a time. Results appear in list_decoded with kind station. The FM band must be assigned to a receiver.",
      {}, [], read_only=False, idempotent=True)
def t_read_radio(a):
    return api("POST", "/api/listen/now", body=dict(band="fm"))


@tool("list_safety_channels", "Police, fire and EMS channels being watched", "The channels picked on the Police & Fire page, most recently "
      "heard first: agency, frequency, analog or digital, when a signal was last seen there and how often, and which band sweeps it. "
      "Analog and P25 ones can be played with play_on_pi_speaker (mode nfm). A signal means the frequency was busy, not who was talking. "
      "recent_calls are calls caught by following: analog ones with their tone, P25 and DMR ones with talkgroup (tg), radio number (unit), "
      "network code (nac, cc), whether they were encrypted (enc), and system and site for a trunked system's control channel.")
def t_list_safety(a):
    r = api("GET", "/api/channels")
    return dict(location_set=bool(r["location"]), list_downloaded=r["data"]["ready"], channels=[
        dict({k: x[k] for k in ("id", "mhz", "agency", "state", "cat", "tone", "receiver", "band", "live", "playable", "followable")},
             modes=[r["modes"][m] for m in x["modes"]], times_heard=x["n"], last_heard=iso(x["last"]) if x["last"] else None,
             always_on=bool(x["steady"]), tones_heard=x["tones"], skipped_when_following=bool(x["mute"])) for x in r["selected"]],
        following=r["following"], recent_calls=[dict({k: x[k] for k in ("mhz", "name", "secs", "tone", "kind", "played", "info")}, at=iso(x["start"])) for x in r["calls"]])


@tool("follow_safety_channels", "Follow police and fire channels", "Keep the dongle on the channels picked on the Police & Fire page and stop on "
      "whichever talks, like a scanner radio. output 'log' records only which channel was used, when, for how long, with which "
      "tone, and for P25 and DMR who was talking (see recent_calls in list_safety_channels); 'pi_speaker' also plays it at the Pi. The receiver's other bands pause "
      "until it ends or stop_audio is called.",
      dict(minutes=dict(type="number", description="1-1440, default 60"), output=dict(type="string", enum=["log", "pi_speaker"])), [],
      read_only=False, idempotent=False)
def t_follow(a):
    pi = a.get("output") == "pi_speaker"
    return api("POST", "/api/audio/start", body=dict(mode="follow", minutes=a.get("minutes") or 60, pi=pi, quiet=not pi))


@tool("list_walkie_talkies", "Walkie-talkie conversations", "Conversations heard on handheld radios' channels (FRS/GMRS, MURS, business handhelds and your own), newest first: "
      "channel, start, length, privacy code (CTCSS tone or DCS number, which tells groups on one channel apart), whether someone spoke and whether it was "
      "recorded. Also which channels are scanned, and a running scan. They're only heard while scan_walkie_talkies or the page's Scan runs. "
      "The recordings are played on the web page; there is no transcript.",
      dict(limit=dict(type="number", description="1-500, default 50"), mhz=dict(type="number", description="Only this frequency")), [])
def t_walkies(a):
    r = api("GET", "/api/walkies", {k: v for k, v in dict(limit=int(a.get("limit") or 50), mhz=a.get("mhz")).items() if v is not None})
    return dict(following=r["following"], recording=r["settings"]["record"], groups=[{k: g[k] for k in ("key", "title", "on")} for g in r["groups"]],
                channels=[dict({k: c[k] for k in ("mhz", "title", "receiver")}, left_out=c["muted"], only_codes=c["codes"], codes_heard=c["heard_codes"], times_heard=c["n"], last_heard=iso(c["last"]) if c["last"] else None) for c in r["channels"] if c["on"]],
                conversations=[dict({k: c[k] for k in ("mhz", "name", "secs", "code", "kind", "voice", "played", "text")}, at=iso(c["start"]), recorded=bool(c["file"])) for c in r["calls"]])


@tool("scan_walkie_talkies", "Scan the walkie-talkie channels", "Keep the dongle on the walkie-talkie channels and stop on whoever talks. Conversations are logged and, unless "
      "record is false, recorded on the scanner (see list_walkie_talkies). output 'pi_speaker' also plays them at the Pi. The receiver's other bands pause until it ends or "
      "stop_audio is called. With mhz it stays on that one channel, and with code plays and records only radios using that privacy code.",
      dict(minutes=dict(type="number", description="1-1440, default 60"), output=dict(type="string", enum=["silent", "pi_speaker"]), record=dict(type="boolean"),
           mhz=dict(type="number", description="Only this channel"), code=dict(type="string", description="With mhz: a CTCSS tone such as 67.0, or a DCS code such as DCS 023")), [],
      read_only=False, idempotent=False)
def t_scan_walkies(a):
    pi = a.get("output") == "pi_speaker"
    return api("POST", "/api/audio/start", body=dict(mode="follow", what="walkies", minutes=a.get("minutes") or 60, pi=pi, quiet=not pi, record=a.get("record"), mhz=a.get("mhz"), code=a.get("code")))


@tool("find_safety_agencies", "Police, fire and EMS agencies nearby", "Agencies licensed near the location set on the Police & Fire page (US, "
      "from FCC licences), nearest first, with their channels and which are already watched. Add one with watch_safety_agency.",
      dict(search=dict(type="string", description="Part of an agency or town name, or a frequency"),
           category=dict(type="string", enum=["police", "fire", "ems", "dispatch", "local", "other"])), [])
def t_find_safety(a):
    r = api("GET", "/api/channels/near"); q = str(a.get("search") or "").lower(); k = a.get("category")
    L = [x for x in r["agencies"] if (not k or k in x["cats"]) and (not q or q in " ".join([x["agency"], x["town"]] + [str(c["mhz"]) for c in x["channels"]]).lower())]
    return dict(total=len(L), agencies=[dict({f: x[f] for f in ("agency", "state", "town", "miles", "cats")}, channels=[
        dict(mhz=c["mhz"], cat=c["cat"], modes=c["modes"], base=c["kind"] == "b", trunked=bool(c["trunk"]), lapsed=c["lapsed"], watched=c["picked"]) for c in x["channels"][:20]])
        for x in L[:40]])


@tool("watch_safety_agency", "Watch or stop watching an agency's channels", "Add an agency's police/fire/EMS channels to the Police & Fire page "
      "(or one frequency of it), or remove them. The scan ranges they need are made and removed automatically; each adds a little "
      "to the receiver's sweep cycle. Use the names from find_safety_agencies.",
      dict(agency=dict(type="string"), state=dict(type="string"), mhz=dict(type="number", description="Only this frequency"),
           watch=dict(type="boolean", description="false removes (default true)")), ["agency", "state"], read_only=False, idempotent=True)
def t_watch_safety(a):
    b = dict(agency=a["agency"], state=a["state"], on=a.get("watch", True))
    if a.get("mhz") is not None: b["mhz"] = a["mhz"]
    return api("POST", "/api/channels/pick", b)


@tool("list_media", "Sound, pictures and video on the air", "Where audio (FM/AM broadcast, airband, marine, NOAA weather, "
      "walkie-talkies, ham), pictures (weather fax, SSTV, weather satellites) and video (digital TV, not playable; analog cameras, see get_video_still) have been heard, with "
      "the frequency and mode to play each (use play_on_pi_speaker, or schedule_recording for pictures), plus every place they "
      "can be and whether a receiver here tunes or sweeps it.",
      dict(type=dict(type="string", enum=["audio", "pictures", "video"]), heard_only=dict(type="boolean")), [])
def t_list_media(a):
    r = api("GET", "/api/media"); t = a.get("type")
    heard = [h for h in r["heard"] if not t or h["type"] == t]
    out = dict(heard=[{k: h[k] for k in ("type", "label", "mhz", "mode", "decoder", "band", "times", "live", "receivers")} | dict(last_seen=iso(h["last"]))
                      for h in heard[:60]])
    if not a.get("heard_only"):
        out["places"] = [{k: p[k] for k in ("type", "label", "lo", "hi", "mode", "decoder", "what", "playable", "receivers", "heard")}
                         | dict(scanned_by=[s["rx"] for s in p["scanned"]]) for p in r["places"] if not t or p["type"] == t]
    return out


@tool("list_pictures", "List decoded pictures", "Pictures the scanner has decoded from the air: HF weather fax charts (wefax), "
      "slow-scan TV (sstv, e.g. from the ISS) and weather-satellite images (satellite, via SatDump) and stills from analog video (video, see get_video_still). Newest first, with mode, "
      "frequency, time, size in lines and state (receiving / done / partial). Also the last tries and why they gave no picture, and which kinds "
      "can be received here. Use get_picture to look at one.",
      dict(limit=dict(type="integer", description="default 20")), [])
def t_list_pictures(a):
    r = api("GET", "/api/pictures"); ps = r["pictures"][: int(a.get("limit") or 20)]
    keep = ("id", "kind", "mode", "mhz", "started", "ended", "lines", "width", "state", "file", "label")
    return dict(pictures=[{k: p.get(k) for k in keep} for p in ps], last_tries=r["tries"][:12], can_receive=r["sources"])


@tool("get_picture", "Look at a decoded picture", "Returns a decoded picture (PNG) so you can see it: describe a weather chart, "
      "read an SSTV image, check whether a decode worked. id from list_pictures.",
      dict(id=dict(type="string")), ["id"])
def t_get_picture(a):
    import base64
    p = next((x for x in api("GET", "/api/pictures")["pictures"] if x["id"] == a["id"]), None)
    if not p: raise ToolError(f"no picture {a['id']!r} (see list_pictures)")
    with urllib.request.urlopen(BASE + "/api/picture?" + urllib.parse.urlencode(dict(file=p["file"])), timeout=60) as r: b = r.read()
    out = {k: p.get(k) for k in ("id", "kind", "mode", "mhz", "started", "lines", "width", "state")}
    if len(b) > 3_000_000: out["note"] = f"the PNG is {len(b) // 1000} kB, too big to send; open it on the web page"
    else: out["_image"] = dict(data=base64.b64encode(b).decode(), mimeType="image/png")
    return out


@tool("list_recordings", "Scheduled recordings and satellite passes", "The recording schedule (fax broadcasts, SSTV, anything at a "
      "set time), the presets, upcoming weather-satellite passes (if a location is set and satellites are on), and raw I/Q "
      "recordings kept on the Pi. Times are unix seconds; daily times are UTC.", {}, [])
def t_list_recordings(a):
    r = api("GET", "/api/recordings"); b = api("GET", "/api/baseband")
    st = r.get("station") or {}
    return dict(recordings=r["recordings"], presets=r["presets"], satellites_on=bool(st.get("sats")), location_set=st.get("lat") is not None,
                passes=r["passes"], raw_recordings=[{k: m.get(k) for k in ("id", "label", "mhz", "fs", "started", "seconds", "state", "kept", "pictures", "note")}
                                                    for m in b["recordings"][:20]], satdump_installed=b["satdump"])


@tool("schedule_recording", "Schedule a recording", "Record (and decode) a transmission at a set time: daily at HH:MM UTC, or once at "
      "a unix time. decoder wefax for HF weather fax (mode usb, frequency 1.9 kHz below the published one: the presets in "
      "list_recordings have them), sstv for slow-scan TV (ISS events: 145.800 MHz nfm), auto for either. mode iq keeps the raw I/Q "
      "instead (for decoding elsewhere). Needs a streaming receiver that tunes the frequency (HF needs an HF-capable one).",
      dict(label=dict(type="string"), mhz=dict(type="number"), mode=dict(type="string", enum=["auto", "am", "wfm", "nfm", "usb", "lsb", "iq"]),
           decoder=dict(type="string", enum=["wefax", "sstv", "auto", "none"]), daily_utc=dict(type="string", description="HH:MM in UTC"),
           at=dict(type="number", description="unix time, for a one-off"), minutes=dict(type="number", description="1-240")),
      ["mhz", "minutes"], read_only=False, idempotent=False)
def t_schedule(a):
    if not a.get("daily_utc") and not a.get("at"): raise ToolError("give daily_utc (HH:MM UTC) or at (unix time)")
    return api("POST", "/api/recordings", body=dict(label=a.get("label"), mhz=a["mhz"], mode=a.get("mode") or "auto",
               decoder=None if a.get("decoder") in (None, "none") else a["decoder"], daily=a.get("daily_utc"), at=a.get("at"), minutes=a["minutes"]))


@tool("delete_recording", "Delete a scheduled recording", "Remove a recording from the schedule (id from list_recordings).",
      dict(id=dict(type="string")), ["id"], read_only=False, destructive=True, idempotent=True)
def t_del_rec(a):
    return api("POST", "/api/recordings/delete", body=dict(id=a["id"]))


@tool("hardware_action", "Hardware action", "Run an action from a hardware card (see get_hardware for each device's actions): identify, "
      "flash (installs firmware: needs confirm=true and the user's OK), reset, hard_reset, restart (that receiver's scanner), recover "
      "(power-cycles every USB socket), ignore/unignore, plugin actions; 'ble'/'tft' restart, 'tft' backlight. Flash and identify run in "
      "the background: watch the device's job in get_hardware.",
      dict(device=dict(type="string"), action=dict(type="string"), confirm=dict(type="boolean", description="Required true for flash")),
      ["device", "action"], read_only=False, destructive=True, idempotent=False)
def t_action(a):
    body = dict(device=a["device"], action=a["action"])
    if a.get("confirm"): body["confirm"] = "1"
    return api("POST", "/api/hw/action", body=body, timeout=90)


@tool("quiet_pi_radio", "Quiet the Pi's radios", "Turn the Pi's own Wi-Fi and Bluetooth off for 1-240 minutes so they don't show up "
      "in the spectrum (the Pi stays reachable only over Ethernet meanwhile!), or end a quiet period early.",
      dict(minutes=dict(type="integer", description="1-240"), end=dict(type="boolean", description="true: turn the radios back on now")),
      read_only=False, destructive=True, idempotent=False)
def t_quiet(a):
    if a.get("end"): return api("POST", "/api/quiet/end")
    if not a.get("minutes"): raise ToolError("give minutes (1-240), or end=true")
    return api("POST", "/api/quiet", dict(minutes=a["minutes"]))


@tool("label_network", "Label a network", "Mark a Wi-Fi access point or SSID as yours or a neighbour's (or back to automatic), and/or name it. "
      "kind 'ap' takes an ap_id from list_wifi_networks; 'ssid' takes the SSID; 'bssid' one BSSID.",
      dict(kind=dict(type="string", enum=["ap", "ssid", "bssid"]), key=dict(type="string"),
           owner=dict(type="string", enum=["mine", "neighbour", "auto"]), name=dict(type="string", description="A name; empty string clears it")),
      ["kind", "key"], read_only=False, idempotent=True)
def t_label(a):
    return api("POST", "/api/netlabel", body={k: a[k] for k in ("kind", "key", "owner", "name") if a.get(k) is not None})


# ---------------- JSON-RPC / MCP ----------------
def _result(rid, result): return {"jsonrpc": "2.0", "id": rid, "result": result}
def _error(rid, code, msg): return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def _allowed(t, scope):
    return scope != "read" or t["spec"]["annotations"]["readOnlyHint"]


def handle(msg, scope="full"):
    """One JSON-RPC message -> response dict, or None for notifications. scope 'read' (a read-only API token) lists and
    runs only the read-only tools."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0": return _error(None, -32600, "invalid request")
    rid, method, p = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if rid is None and method: return None                       # notification (initialized, cancelled, ...)
    try:
        if method == "initialize":
            v = p.get("protocolVersion") or PROTOCOL
            return _result(rid, dict(protocolVersion=v if v in ("2024-11-05", "2025-03-26", "2025-06-18") else PROTOCOL,
                                     capabilities=dict(tools=dict(listChanged=False)), serverInfo=dict(name="air-scanner", title="ESP Air Scanner", version=VERSION),
                                     instructions=INSTRUCTIONS))
        if method == "ping": return _result(rid, {})
        if method == "tools/list": return _result(rid, dict(tools=[t["spec"] for t in TOOLS.values() if _allowed(t, scope)]))
        if method == "tools/call":
            t = TOOLS.get(p.get("name"))
            if not t: return _error(rid, -32602, f"unknown tool {p.get('name')}")
            if not _allowed(t, scope):
                return _result(rid, dict(content=[dict(type="text", text=f"Error: {p.get('name')} changes the scanner, and this API token is "
                                                  "read-only. Make a full-access token on the web page to use it.")], isError=True))
            try:
                out = t["fn"](p.get("arguments") or {})
                img = out.pop("_image", None) if isinstance(out, dict) else None
                text = json.dumps(out, default=str)
                res = dict(content=[dict(type="text", text=text)], isError=False)
                if img: res["content"].append(dict(type="image", data=img["data"], mimeType=img["mimeType"]))
                if isinstance(out, dict): res["structuredContent"] = json.loads(text)
                return _result(rid, res)
            except Exception as e:                 # any failure inside a tool goes back to the model as a tool error it can read
                return _result(rid, dict(content=[dict(type="text", text=f"Error: {e if isinstance(e, (ToolError, ValueError, KeyError)) else type(e).__name__ + ': ' + str(e)}")], isError=True))
        if method in ("resources/list", "prompts/list"): return _result(rid, {method.split("/")[0]: []})
        return _error(rid, -32601, f"method not found: {method}")
    except Exception as e:
        return _error(rid, -32603, str(e))


PUBLIC = threading.local()           # .url: how the assistant's computer reaches this server, for links it can open


def handle_http(body, scope="full", url=None):
    """Streamable HTTP (POST /mcp): JSON in, (status, JSON or None) out. Batches allowed."""
    PUBLIC.url = url
    try: msg = json.loads(body or b"null")
    except ValueError: return 400, _error(None, -32700, "parse error")
    if isinstance(msg, list):
        out = [r for r in (handle(m, scope) for m in msg) if r is not None]
        return (200, out) if out else (202, None)
    r = handle(msg, scope)
    return (200, r) if r is not None else (202, None)


def serve_stdio():
    for line in sys.stdin:
        line = line.strip()
        if not line: continue
        try: msg = json.loads(line)
        except ValueError:
            sys.stdout.write(json.dumps(_error(None, -32700, "parse error")) + "\n"); sys.stdout.flush(); continue
        out = [r for r in (handle(m) for m in msg) if r is not None] if isinstance(msg, list) else handle(msg)
        if out: sys.stdout.write(json.dumps(out, default=str) + "\n"); sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
