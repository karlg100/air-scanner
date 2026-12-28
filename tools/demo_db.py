#!/usr/bin/env python3
"""A made-up scanner database, to work on the web page (or take its screenshots) without a Pi or anyone's real data.

  python3 tools/demo_db.py /tmp/demo/airscan.db [--hours 6] [--live]
  AIRSCAN_DB=/tmp/demo/airscan.db AIRSCAN_HTTP_PORT=8099 python3 web.py

Three receivers (two ESP32s and an RTL-SDR) with plausible sweeps of nine bands, networks with invented names, Bluetooth
devices, sensors, cars, aircraft, station names with songs, a thunderstorm, walkie-talkie conversations, pictures, event tags
and an I/Q capture. --live keeps adding sweeps so the page behaves as it does on a running scanner.
"""
import argparse, json, os, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
import decoded
RNG = np.random.default_rng(7)
APS = [("Lighthouse", "02:00:5e:10:00:01", 6, 36, -47, "Office"), ("Lighthouse", "02:00:5e:77:20:11", 11, 149, -58, "Garden"), ("Harbor Cafe", "06:31:c0:20:00:01", 1, 44, -71, None),
       ("Maple 12", "0a:52:7d:30:00:01", 6, 157, -77, None), ("Birdhouse", "0e:73:19:40:00:01", 1, 100, -80, None), ("printer-setup", "12:94:e4:50:00:01", 11, None, -66, None)]
FM = [(88.5, 30), (90.9, 38), (92.9, 47), (94.5, 26), (96.9, 41), (98.5, 52), (100.7, 45), (103.3, 36), (104.1, 29), (105.7, 49), (106.7, 33)]
SWEEP_S = {"wifi": 6, "wifi5": 9, "dect": 20, "n41": 24, "fm": 12, "airband": 15, "noaawx": 12, "ism433": 12, "ism915": 12, "adsb": 15}
RECEIVERS = {"sdr24": ("wifi", "dect", "n41"), "sdr5": ("wifi5",), "rtl": ("fm", "airband", "noaawx", "ism433", "ism915", "adsb")}


def bump(f, fc, half, level, edge=1.0):
    """A flat-topped channel: `level` dB inside fc +- half MHz, falling off over `edge` MHz."""
    return level * np.clip((half + edge - np.abs(f - fc)) / edge, 0, 1)


def road(db, now):
    """Made-up cars: one parked here since this morning, a commuter, and some that came by."""
    import cars
    cars.table(db); add = lambda ts, i, psi, c, model="PMV-107J": cars._add(db, "ism315", dict(type="TPMS", model=model, id=i, ts=ts, freq_mhz=314.98, pressure_PSI=psi, temperature_C=c, snr=13.0), 3600)
    for d in range(24, -1, -1):
        day = now - d * 86400
        if time.localtime(day).tm_wday < 5 and d:
            for h in (0, 9.2): add(day - 3600 * (11 - h) + 97 * (d % 7), "0c4e1a7", 33.5, 11.0); add(day - 3600 * (11 - h) + 97 * (d % 7) + 4, "0f8b26d", 34.0, 12.0)
        if d % 3 == 1: add(day - 5000 * (d % 4) - 900, f"{0x81a2b3c4 + 0x01234567 * d & 0xffffffff:08x}", 30.0 + d % 5, 9.0, ("Toyota", "Ford")[d % 2])
        if d in (9, 5, 0):
            for k in range(200 if d else 170):
                for n, i in enumerate(("01a11842", "02b22842", "03c33842", "04d44842")): add(day - 10800 + 61 * k + 7 * n, i, 31.0 + 0.25 * n, 6.0)
    for h in range(24 * 25): db.execute("INSERT OR REPLACE INTO tire_listen VALUES ('ism315', ?, ?)", (int(now // 3600) - h, 300 if h % 24 else 3000))
    db.commit()


def ofdm(f, fc, level):
    """A 20 MHz Wi-Fi channel as its transmit mask shapes it: flat, then steep shoulders and long skirts."""
    return level + np.interp(np.abs(f - fc), [0, 8.5, 9.5, 11, 20, 30, 60], [0, 0, -8, -20, -28, -40, -60])


def iq_capture(data_dir, ts):
    """A finished "Capture I/Q" on 2440 MHz: Wi-Fi packets with short Bluetooth-like ones between them."""
    import iqanalyse, scanner
    fs, n, caps = 20e6, 16380, []
    scanner.IQ_DIR = os.path.join(data_dir, "iqdwell"); os.makedirs(scanner.IQ_DIR, exist_ok=True)
    for k in range(8):
        x = 2.0 * (RNG.normal(size=n) + 1j * RNG.normal(size=n)); used = np.r_[1:27, 38:64]; at = 600 + 300 * k
        for symbols, level in ((40, 9), (90, 6)):
            packet = []
            for _ in range(symbols):
                X = np.zeros(64, complex); X[used] = RNG.choice([-1, 1], 52) + 1j * RNG.choice([-1, 1], 52)
                s = np.fft.ifft(X) * 20 * level / 9; packet.append(np.r_[s[-16:], s])
            packet = np.concatenate(packet); x[at:at + len(packet)] += packet * 9; at += len(packet) + 1500
        bits = np.repeat(RNG.choice([-1, 1], 126), 20); a = 200 + 1500 * (k % 3)
        x[a + 11000:a + 11000 + len(bits)] += 35 * np.exp(2j * np.pi * np.cumsum(250e3 * bits + (k - 4) * 1e6) / fs)[:max(0, n - a - 11000)]
        caps.append(dict(x=x.astype(np.complex64), ts=ts + 2 * k))
    q = dict(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(ts)), ts=ts, lo=2430.0, hi=2446.0, n=len(caps), seconds=20, device="sdr24")
    iqanalyse.write_sigmf(os.path.join(scanner.IQ_DIR, q["id"]), caps, fs, 2438.0, dict(lo=q["lo"], hi=q["hi"], hw="made up"))
    scanner.iq_store(q, caps, fs, 2438.0, {}, "sdr24", os.path.join(data_dir, "airscan.db"))


def peak(f, fc, width, level):
    return level / (1 + ((f - fc) / width) ** 2)


def sweep(band, f, ts):
    """(average, peak) of one sweep in dB."""
    n = len(f); tilt = 2 * np.sin(np.linspace(0, 5, n) + len(band))
    mean = 20 + tilt + RNG.normal(0, .5, n); top = mean + 6 + RNG.gamma(2, .8, n)
    def add(shape, duty=1.0):
        nonlocal mean, top
        rough = shape * (1 + RNG.normal(0, .04, n)); top = np.maximum(top, 20 + tilt + np.maximum(rough, 0))
        mean = np.maximum(mean, 20 + tilt + np.maximum(0, rough + 10 * np.log10(max(duty, 1e-3))))
    busy = .55 + .45 * np.sin(ts / 2400) ** 2
    if band == "wifi":
        for _, _, ch, _, rssi, _ in APS:
            if RNG.random() < .5 + .5 * busy: add(ofdm(f, 2407 + 5 * ch, (rssi + 97) * RNG.uniform(.85, 1.02)), RNG.uniform(.08, .5) * busy)
        for fc in (2402, 2426, 2480): add(peak(f, fc, .9, RNG.uniform(18, 34)), .05)
        for _ in range(RNG.integers(1, 5)): add(peak(f, RNG.uniform(2403, 2479), .7, RNG.uniform(8, 24)), .02)
        if 40 * 60 < ts % 9000 < 46 * 60: add(30 * np.exp(-((f - 2457 - 6 * np.sin(ts)) / 14) ** 2), .5)          # a microwave oven
    elif band == "wifi5":
        for _, _, _, ch, rssi, _ in APS:
            if ch and RNG.random() < .4 + .6 * busy:
                wide = 40 if ch != 100 else 20; lo = 5000 + 5 * ch - 10
                add(bump(f, lo + wide, wide - 1, (rssi + 96) * RNG.uniform(.8, 1)) if RNG.random() < .4 else bump(f, lo + 10, 9, (rssi + 98) * RNG.uniform(.85, 1)), .3 * busy)
    elif band == "dect":
        for k in (0, 3): add(bump(f, 1921.536 + 1.728 * k, .6, RNG.uniform(22, 30), .4), .1)
    elif band == "n41":
        add(bump(f, 2546, 49, 17 + 6 * RNG.random()), .7); add(bump(f, 2660, 19, 12 + 5 * RNG.random()), .6)
    elif band == "fm":
        for fc, lv in FM: add(bump(f, fc, .06, lv + RNG.normal(0, 1), .07 + .03 * RNG.random()), .8)
    elif band == "airband":
        add(peak(f, 124.4, .006, 26), .6)
        for fc, p in ((118.25, .1), (120.6, .22), (127.2, .08), (133.0, .12)):
            if RNG.random() < p: add(peak(f, fc, .01, RNG.uniform(18, 34)), .5)
    elif band == "noaawx":
        add(peak(f, 162.475, .004, 40 + RNG.normal(0, 1)), .9); add(peak(f, 162.55, .004, 17 + RNG.normal(0, 1)), .9)
    elif band == "ism433":
        if ts % 48 < 13: add(peak(f, 433.92, .02, RNG.uniform(30, 44)), .15)
        if RNG.random() < .08: add(peak(f, 434.42, .015, 22), .1)
    elif band == "ism915":
        for _ in range(RNG.integers(1, 7)): add(peak(f, RNG.uniform(903, 927), .05, RNG.uniform(14, 38)), .08)
        if ts % 36 < 13: add(peak(f, 915.0, .06, 33), .1)
    elif band == "adsb":
        if RNG.random() < .8: add(peak(f, 1090, .7, RNG.uniform(14, 32)), .05)
    return np.maximum(mean, 5), np.maximum(top, mean + 1)


def survey(ch, five, ts):
    bss = [dict(bssid=mac if not five else mac[:-2] + "a" + mac[-1], ssid=ssid, ds_channel=ch, width=80 if five else 20, block=None, color=(i * 7 + 3) % 63, he=True, interval_tu=100,
                rssi=int(rssi + RNG.integers(-2, 3) - (6 if five else 0)), rssi_max=rssi + 3) for i, (ssid, mac, c2, c5, rssi, _) in enumerate(APS) if (c5 if five else c2) == ch]
    addrs = [dict(addr=f"02:00:5e:aa:{ch % 250:02x}:{k:02x}", role="s", bssid=b["bssid"], frames=int(RNG.integers(3, 80)), rssi=int(b["rssi"] - 6 * k)) for b in bss for k in range(1, 4 if b["ssid"] == "Lighthouse" else 2)]
    return dict(totals=dict(frames=300, bad_fcs=12, data=140, noise_floor=-96, formats={}), bss=bss, addrs=addrs, dwell_ms=250)


SONGS = ["The Placeholders, Example Song", "Lorem Quartet, Dolor Sit", "Sample Rate, Nyquist Nights", "The Test Patterns, Colour Bars"]
STATIONS = [(92.9, "WDEMO", "Public radio", False), (98.5, "WXAMP", "Rock", True), (105.7, "WTEST", "Country", True)]


def decoded_rows(db, t, prev):
    """Station names with songs, and a thunderstorm: made up, for the Decoded page."""
    due = lambda s: int(t / s) != int(prev / s)
    if due(200):
        for k, (f, name, genre, song) in enumerate(STATIONS):
            s = SONGS[(int(t / 200) + k) % len(SONGS)]
            decoded.store(db, "rtl", "fm", "station", [dict(ts=t, freq_mhz=f, id=str(f), title=name, line=s if song else "Morning News",
                          fields=dict({"Artist": s.split(", ")[0], "Song": s.split(", ")[1]} if song else {"Programme": "Morning News"}, Genre=genre))], source="RDS")
    if due(45) and t % 3600 < 1500:
        decoded.store(db, "rtl", "fm", "lightning", [dict(ts=t, freq_mhz=88.0, id=f"storm {int(t / 3600)}", title="Lightning", line="Strikes about every 45 s", confidence="likely", fields={"Strength": "moderate"})])


def conversations(db, now):
    """Made-up walkie-talkie conversations, for the Walkies page."""
    import walkies
    for ago, mhz, name, secs, tone, dcs in ((95, 462.5625, "Channel 1", 14, 67.0, None), (260, 462.5625, "Channel 1", 9, 67.0, None), (900, 462.6125, "Channel 3", 22, None, "065"), (2700, 464.55, "Yellow Dot", 6, 127.3, None),
                                            (4100, 462.7, "Channel 21", 31, None, None), (7300, 151.88, "MURS 2", 11, None, None)):
        walkies.add(db, dict(mhz=mhz, name=name, start=now - ago, secs=secs, tone=tone, dcs=dcs, kind="voice", up=22.0, voice=True), "/nonexistent")


def pictures(folder, now):
    """Made-up pictures for the Pictures page: a weather chart with invented isobars, and colour bars by slow-scan TV."""
    import imaging
    y, x = np.mgrid[0:760, 0:1100] / 760.0; p = 1010 + 14 * np.exp(-((x - .45) ** 2 + (y - .5) ** 2) * 9) - 22 * np.exp(-((x - 1.05) ** 2 + (y - .35) ** 2) * 14) + 3 * np.sin(5 * x + 2 * y)
    gy, gx = np.gradient(p); line = np.abs((p / 3 + .5) % 1 - .5) * 3 < 1.1 * np.hypot(gx, gy); grid = (np.abs((x * 6) % 1) < .008) | (np.abs((y * 5) % 1) < .008)
    chart = np.where(line, 0, np.where(grid, 170, 255)).astype(np.uint8)
    h = np.zeros((240, 320, 3), np.uint8); h[:180] = np.repeat(np.array([[255, 255, 255], [255, 255, 0], [0, 255, 255], [0, 255, 0], [255, 0, 255], [255, 0, 0], [0, 0, 255], [0, 0, 0]], np.uint8), 40, 0); h[180:] = np.linspace(0, 255, 320).astype(np.uint8)[None, :, None]
    for n, (kind, label, mhz, mode, a, ago) in enumerate((("wefax", "Weather fax", 8.6801, "WEFAX 120/576", chart, 5000), ("sstv", "SSTV", 145.8, "Robot 36", h, 90000))):
        k = imaging.ImageSink(folder, f"demo{n}", 1, kind, label, mhz, a.shape[1], rgb=a.ndim == 3, extra=dict(mode=mode)); k.rows = list(a); k.meta["started"] = now - ago; k.done()


FLIGHTS = [("A0B1C2", "UAL1482", .2, 1.1, 34000, 455, 95, 0), ("A3D4E5", "SWA2210", -.5, -.7, 11000, 300, 40, 1500), ("A00001", "NDEMO1", .7, -.4, 41000, 480, 250, 0),
           ("A91B07", "SKW5521", -.25, .35, 7000, 230, 310, -900), ("AC0F33", "N9172K", .1, -.2, 6500, 105, 180, 0), ("4840D6", "KLM685", -.9, .6, 36000, 470, 220, 0)]


def flights(t):
    """Where the made-up aircraft are: each crosses the map near Denver again and again."""
    import aircraft
    out = []
    for i, (icao, cs, dla, dlo, ft, kt, trk, fpm) in enumerate(FLIGHTS):
        s = (t + 700 * i) % 2400 - 1200; nm = kt * s / 3600; r = np.radians(trk); la = 39.74 + dla + nm / 60 * np.cos(r); lo = -104.99 + dlo + nm / 60 * np.sin(r) / .77
        v = dict(callsign=cs, category="large aircraft", altitude_ft=int(ft + fpm * s / 60 / 4) // 25 * 25, speed_kt=kt, track=float(trk), climb_fpm=fpm, on_ground=False)
        out.append(aircraft.item(icao, dict(last=t - i * .3, n=20 + i, v={k: (x, t) for k, x in v.items()}, pos=(float(la), float(lo), t), level=20.0 + i, snr=18.0)))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("db"); ap.add_argument("--hours", type=float, default=6); ap.add_argument("--live", action="store_true")
    a = ap.parse_args(); path = os.path.abspath(a.db)
    if os.path.exists(path): sys.exit(f"{path} exists: remove it first, or name another file")
    os.environ["AIRSCAN_DB"] = path
    import bands as BD, scanner
    from receivers import rtl433
    scanner.DB_PATH = path; db = scanner.open_db()

    class Quiet:                                             # store_band commits each sweep; here once at the end is enough
        execute, executemany, commit = db.execute, db.executemany, staticmethod(lambda: None)
    caps = {"rtl": dict(name="RTL-SDR", chip="R820T2", bw_max=2.4, xtal=28.8, rx=[[0.5, 1766]], rates={"2400000": 2400000.0}, meta="rx:rtl", cfg="rx_cfg:rtl", driver="rtlsdr", profile="rtlsdr", spectrum="host", features=[])}
    caps["sdr5"] = dict(BD.RECEIVERS["sdr5"], features=[*BD.RECEIVERS["sdr5"]["features"], "gapfree", "gapfree4", "gapfree_hop"])          # as with the current firmware
    assign = {b: None for b in BD.BANDS}; assign.update({b: r for r, bs in RECEIVERS.items() for b in bs})
    for k, v in dict(rx_caps=caps, rx_ids={"rtl:demo": "rtl"}, rx_seen=["rtl"], band_assign=assign, station=dict(lat=39.74, lon=-104.99), band_times={b: dict(s=round(s / 5, 2), rx=r, ts=time.time()) for r, bs in RECEIVERS.items() for b in bs for s in [SWEEP_S[b]]}).items():
        scanner.meta_set(db, k, v)
    for r, cfg in dict(sdr24={"antenna": "wifi"}, sdr5={"antenna": "wifi"}, rtl={"antenna": "dipole", "antenna_cm": 40}).items(): scanner.meta_set(db, BD.meta_keys(r)[1], cfg)

    def status(now):
        scanner.meta_set(db, "rxd", dict(pid=os.getpid(), ts=now, drivers=["esp_sdr", "rtlsdr"], plugins=[]), commit=False)
        scanner.meta_set(db, "pi_link_now", dict(freq=2437, channel=6, bssid=APS[0][1], ap="Office", signal=-47, state="connected"), commit=False)
        scanner.meta_set(db, "rx_inventory", dict(ts=now, devices=[dict(uid=f"demo:{r}", id=r, driver="demo", title=t, cand=dict(state="ready", summary="receiving (demo)", details=[["What", "made-up signals"]], usb="", info={}), running=True, pid=os.getpid(), restarts=0, last_exit=None, settings=[])
                                                                   for r, t in (("sdr24", "ESP32 SDR"), ("sdr5", "ESP32-C5 SDR"), ("rtl", "RTL-SDR"))]), commit=False)
        for r in RECEIVERS:
            st = dict(state="ok", since=now - 86400, last_ok=now, updated=now, device=r, driver="demo", port_present=True, bands=RECEIVERS[r], gain=30.0)
            scanner.meta_set(db, BD.meta_keys(r)[0], st, commit=False)

    import timeshare
    timeshare.table(db)
    L = lambda b, name, title, about, turn, usual: dict(id=f"listen:{b}:{name}", kind="listen", band=b, title=title, about=about, turn_s=turn, usual=usual, adjustable=True, ready=True)
    T = lambda i, title, about, turn, usual: dict(id="task:" + i, kind="task", title=title, about=about, turn_s=turn, usual=usual, ready=True)
    JOBS = {"rtl": [L("fm", "radio", "FM radio stations", "Station names, call signs and songs", 12, 13.3), L("adsb", "ADS-B", "Aircraft, 1090 MHz", "Position, altitude and callsign of airliners", 4, 13.3),
                    L("ism433", "rtl_433", "433 MHz sensors", "Weather stations, doorbells, remotes, some tires", 10, 5.6), L("ism915", "rtl_433", "915 MHz sensors and meters", "Power and water meters, sensors", 10, 5.6),
                    L("ism915", "LoRa", "LoRa, 915 MHz", "Meshtastic and LoRaWAN nodes", 5, 5.6)],
            "sdr5": [T("survey", "Wi-Fi survey", "Network names, clients and signal strength, channel by channel", 10, 8.3), T("near", "Bluetooth and Zigbee listening", "Short recordings that show who talks to whom", 2.5, 4.2)], "sdr24": []}
    for r, extra in JOBS.items():
        scanner.meta_set(db, timeshare.jobs_key(r), dict(jobs=[dict(id="sweep", kind="sweep", title="Sweeps", about="The charts, the list of signals and short captures for the decoders", ready=True), *extra],
                                                         bands=[dict(id=b, title=BD.BANDS[b]["label"], every=1 if b in scanner.PRIMARY or r == "rtl" else 5) for b in RECEIVERS[r]]))
        for k in range(720):
            t0 = int(time.time() // 120 - k) * 120; part = {j["id"]: j["usual"] * 1.2 for j in extra}; part["sweep"] = 100 - sum(part.values())
            for j, p in part.items():
                turn = next((q["turn_s"] for q in extra if q["id"] == j), 1.5); n = int(1.2 * p / turn + RNG.random())
                if n: db.execute("INSERT OR REPLACE INTO rx_time VALUES (?,?,?,?,?,?)", (r, t0, j, n * turn, n, 120 / n * RNG.uniform(.9, 1.5)))
            db.execute("INSERT OR REPLACE INTO rx_time VALUES (?,?,'round',0,?,20)", (r, t0, 6))

    def step(t, prev):
        decoded_rows(Quiet, t, prev)
        for b, s in SWEEP_S.items():
            if int(t / s) != int(prev / s): scanner.store_band(Quiet, b, t + .01 * len(b), *sweep(b, BD.BANDS[b]["freq"], t))
        if int(t / 120) != int(prev / 120):
            for five in (False, True):
                for ch in sorted({x[3 if five else 2] for x in APS} - {None}):
                    db.execute("INSERT OR REPLACE INTO modem_survey VALUES (?,?,?,?,?)", (t + ch / 1000, ch, 250, json.dumps(survey(ch, five, t)), "sdr5"))
        if int(t / 48) != int(prev / 48):
            db.execute("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", (t, "rtl", "ism433", "rtl_433", 433.92, "Acurite-Tower", "4711", -7.5, 24.0, json.dumps(dict(model="Acurite-Tower", id=4711, temperature_C=21.4, humidity=43))))

        if int(t / 30) != int(prev / 30): rtl433.store(Quiet, "rtl", "adsb", flights(t), source="ADS-B")

    now = time.time(); start = now - a.hours * 3600; t = start
    while t < now: step(t, t - 3); t += 3
    db.executescript("""CREATE TABLE IF NOT EXISTS ble_dev (addr TEXT PRIMARY KEY, addr_type INTEGER, first_seen REAL, last_seen REAL, name TEXT, company INTEGER, vendor TEXT, kind TEXT, adv_type TEXT,
                          rssi_last INTEGER, rssi_max INTEGER, count INTEGER); CREATE TABLE IF NOT EXISTS ble_stats (ts REAL PRIMARY KEY, reports INTEGER, devices INTEGER);""")
    for i, (name, vendor, kind) in enumerate([("Demo Watch", "Garmin", "watch"), (None, "Apple", "phone or tablet"), (None, "Apple", "phone or tablet"), ("Kitchen scale", "Unknown", "scale"), (None, "Samsung", "TV"), ("Bike light", "Nordic", "light")]):
        db.execute("INSERT INTO ble_dev VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (f"02:00:5e:bb:00:{i:02x}", 1, start, now, name, 0, vendor, kind, "ADV_IND", -52 - 5 * i, -50 - 4 * i, 900 - 90 * i))
    import nearby
    e = lambda **k: dict(dict(n=12, snr=24.0, mhz=2402, chans=[2402], off_khz=11.0), **k); watch, scale, light = (f"02:00:5e:bb:00:0{i}".upper() for i in (0, 3, 5))
    db.execute("UPDATE ble_dev SET addr = upper(addr), rssi_max = rssi_last + 4"); db.execute("UPDATE ble_dev SET addr_type = 0 WHERE name IS NOT NULL"); phone = "52:00:5E:BB:00:0C"
    zb = [("0x0000", 31, ["0x4e11"], [], {"data": 31}, -61, None), ("0x4e11", 18, ["0x0000"], [], {"data": 18}, -70, None), ("0x91c2", 9, ["0x4e11"], ["0x4e11"], {"data request": 8, "data": 1}, -78, 5000)]
    nearby.store_recording(db, {("ble", watch): e(every_ms=152, pdus=["ADV_IND"], asked_by=[phone]), ("ble", scale): e(every_ms=1022, pdus=["ADV_NONCONN_IND"], mhz=2426, off_khz=-31.0), ("ble", phone): e(asks=[watch, light], pdus=[]),
        ("link", "5a3c69b1"): e(a=phone, b=light, interval_ms=30.0, begun=True, packets=61, bytes=0, chans=[2404, 2406]), ("link", "71764129"): e(packets=214, bytes=9120, chans=[2424, 2428, 2430], mhz=2428),
        ("classic", "5E0B0C"): e(per_s=88.5, longest_us=2870, chans=list(range(2436, 2443)), mhz=2438),
        **{("z154", "0xd3a0/" + a): e(pan="0xd3a0", addr=a, ch=25, mhz=2475, sent=s, stack="Zigbee", to=to, polls=p, types=t, rssi=r, poll_ms=ms) for a, s, to, p, t, r, ms in zb}}, now - 20, "sdr5", 2403, 2.0, 0, 6.0)
    for k in range(30): db.execute("INSERT OR REPLACE INTO ble_stats VALUES (?,?,?)", (now - 60 * k, 420, 6))
    for ago, text in ((24, "turned off the flood lights"), (51, "moved the RTL-SDR antenna to the window"), (150, "microwave on")):
        db.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)", (now - ago * 60, text, now, "web"))
    conversations(db, now); pictures(os.path.join(os.path.dirname(path), "images"), now); road(db, now); status(now); db.commit(); iq_capture(os.path.dirname(path), now - 240)
    print(f"{path}: {a.hours:g} h of made-up sweeps")
    while a.live:
        time.sleep(3); prev, now = now, time.time(); step(now, prev); status(now); db.commit()


if __name__ == "__main__":
    main()
