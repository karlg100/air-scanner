"""Aircraft: Mode S / ADS-B messages from I/Q to positions. Published messages with known contents check the field decoding
(J. Sun, The 1090 Megahertz Riddle); made-up flights (adsb_air.py) check the radio side."""
import numpy as np
import pytest

import aircraft, modes
import adsb_air as air
from receivers import adsb
from receivers.base import Receiver, Caps

FS = 2.4e6
H = bytes.fromhex
FLIGHTS = [air.Flight("A835AF", "N628TS", 40.70, -73.90, 41000, 480, 250), air.Flight("A0B1C2", "DAL1523", 40.90, -74.40, 12000, 310, 45, 1800, 18),
           air.Flight("4840D6", "KLM641", 41.10, -73.50, 33000, 455, 200, -640, 15)]


@pytest.mark.parametrize("msg, want", [
    ("8D406B902015A678D4D220AA4BDA", dict(icao="406B90", callsign="EZY85MH")),
    ("8D40621D58C382D690C8AC2863A7", dict(icao="40621D", altitude_ft=38000, on_ground=False)),
    ("8D485020994409940838175B284F", dict(speed_kt=159, track=182.9, climb_fpm=-832)),
    ("8DA05F219B06B6AF189400CBC33F", dict(airspeed_kt=375, heading=244.0, climb_fpm=-2304)),
    ("8C4841753A9A153237AEF0F275BE", dict(speed_kt=17, track=92.8, on_ground=True)),
    ("A02014B400000000000000F9D514", dict(altitude_ft=32300)),
    ("A000083E202CC371C31DE0AA1CCF", dict(callsign="KLM1017")),
    ("2A00516D492B80", dict(squawk="0356"))])
def test_published_messages(msg, want):
    p = modes.parse(H(msg))
    assert {k: p.get(k) for k in want} == want
    if p["df"] == 17: assert modes.crc(H(msg)) == 0 and modes.crc(bytes([*H(msg)[:9], H(msg)[9] ^ 1, *H(msg)[10:]])) != 0


def test_published_positions():
    e, o = (modes.parse(H(m))["cpr"][1:] for m in ("8D40621D58C382D690C8AC2863A7", "8D40621D58C386435CC412692AD6"))
    assert modes.cpr_global(e, o, 0) == pytest.approx((52.25720, 3.91937), abs=1e-4)
    assert modes.cpr_local(0, *e, (52.3, 3.8)) == pytest.approx((52.25720, 3.91937), abs=1e-4)
    e, o = (modes.parse(H(m))["cpr"][1:] for m in ("8C4841753AAB238733C8CD4020B1", "8C4841753A8A35323FAEBDAC702D"))
    assert modes.cpr_global(e, o, 1, True, (51.99, 4.375)) == pytest.approx((52.32061, 4.73473), abs=1e-4)
    assert modes.cpr_global(e, o, 1, True) is None                    # on the ground a place nearby is needed


@pytest.mark.parametrize("lat, lon", [(40.7, -73.9), (-33.9, 151.2), (0.01, -0.01), (64.1, -21.9), (-54.8, -68.3), (40.0, 179.99)])
def test_positions_all_over_the_world(lat, lon):
    e, o = (modes.parse(air.position("ABCDEF", lat, lon, 5000, k))["cpr"][1:] for k in (0, 1))
    for got in (modes.cpr_global(e, o, 0), modes.cpr_global(e, o, 1), modes.cpr_local(1, *o, (lat + 0.5, lon - 0.5))):
        assert got[0] == pytest.approx(lat, abs=1e-3) and abs((got[1] - lon + 180) % 360 - 180) < 1e-3


def test_older_altitude_coding():
    # 100 ft steps in a Gray code: neighbouring altitudes differ in one bit, so the whole table checks itself
    by = {a: v for v in range(8192) if not v & 0x50 for a in [modes.altitude13(v)] if a is not None}
    assert sorted(by) == list(range(min(by), max(by) + 1, 100)) and min(by) <= -1000 and max(by) > 50000
    assert all(bin(by[a] ^ by[a + 100]).count("1") == 1 for a in range(min(by), max(by), 100))


def test_registrations():
    R = aircraft.registration
    assert [R(a) for a in ("A00001", "A00002", "A835AF", "ADF7C7", "C00001", "C044A9", "4840D6")] == ["N1", "N1A", "N628TS", "N99999", "C-FAAA", "C-GAAA", None]
    some = [R("%06X" % v) for v in range(0xA00001, 0xADF7C8, 7)]
    assert len(set(some)) == len(some) and max(map(len, some)) == 6
    assert aircraft.country("4840D6") == "Netherlands" and aircraft.country("AE1234") == "United States (military)"
    assert aircraft.airline("DAL1523") == "Delta" and aircraft.airline("N628TS") is None and aircraft.airline("DALLY") is None


def test_messages_come_out_of_noise():
    msg = H("8D406B902015A678D4D220AA4BDA"); rng = np.random.default_rng(3)
    for snr, least in ((20, 0.99), (15, 0.95), (12, 0.6)):
        x = (rng.normal(size=600000) + 1j * rng.normal(size=600000)) * 2 / 2 ** .5
        for k in range(50):
            e = modes.modulate(msg, FS, rng.random()) * 2 * 10 ** (snr / 20); i = 1000 + 11900 * k
            x[i:i + len(e)] += e * np.exp(1j * (rng.uniform(0, 6) + 0.07 * np.arange(len(e))))
        got = modes.demodulate(np.round(x), FS)
        assert sum(m["msg"] == msg for m in got) >= least * 50 and all(m["msg"] == msg for m in got)
        assert np.median([m["snr"] for m in got]) == pytest.approx(snr, abs=2)


def test_noise_is_not_an_aircraft():
    rng = np.random.default_rng(5); known = {0xA835AF, 0xA0B1C2, 0x4840D6}; t = aircraft.Tracker()
    for _ in range(5):
        x = np.round((rng.normal(size=480000) + 1j * rng.normal(size=480000)) * 6)
        for m in modes.demodulate(x, FS, known): t.add(m["msg"], 0.0)
    assert not t.ac


class AirRx(Receiver):
    def __init__(self, x, rates=None):
        super().__init__(); self.x = x; self.fc = None
        self.caps = Caps(ranges=[(24, 1766)], rates=rates or {2400000: 2.4e6, 250000: 250e3}, bw_max=1.9, spectrum="host")

    def tune(self, mhz): self.fc = mhz; return mhz

    def stream(self, fc, rate, seconds, chunk=131072):
        for i in range(0, len(self.x), chunk): yield self.x[i:i + chunk], None


def test_listening_finds_every_aircraft(monkeypatch):
    monkeypatch.setattr(adsb, "TRACK", aircraft.Tracker())
    rx = AirRx(air.on_air(FLIGHTS, 0, 3)); got = {d["id"]: d for d in adsb.listen(rx, "adsb", 3)}
    assert rx.fc == 1090.0 and set(got) == {f.icao for f in FLIGHTS}
    for f in FLIGHTS:
        d = got[f.icao]; v = d["data"]
        assert d["title"] == f.cs and v["callsign"] == f.cs and d["kind"] == "aircraft"
        assert abs(v["altitude_ft"] - f.alt) <= 100 and abs(v["speed_kt"] - f.kt) <= 1 and abs(v["track"] - f.track) < 0.5
        assert aircraft.distance_nm((d["lat"], d["lon"]), f.at(3)) < 0.5
    assert got["A0B1C2"]["fields"]["Airline"] == "Delta" and "climbing" in got["A0B1C2"]["line"]
    assert got["A835AF"]["fields"]["Registration"] == "N628TS"


def test_blocks_lose_nothing():
    x = air.on_air(FLIGHTS[:1], 0, 1)
    n = [adsb.receive((x[i:i + k] for i in range(0, len(x), k)), FS, aircraft.Tracker(), 0.0) for k in (len(x), 65536, 10000)]
    assert n[0] == n[1] == n[2] >= 4


def test_a_recording_may_end_anywhere_in_a_message():
    rng = np.random.default_rng(4); quiet = rng.normal(size=600) + 1j * rng.normal(size=600)
    m = air.es("A835AF", 0x58C382D690C8AC)
    for phase in np.arange(0, 1, 0.2):                                    # a possible start on the very last step that is looked at
        x = np.concatenate((quiet, modes.modulate(m, FS, phase, 40.0), quiet)).astype(np.complex64)
        for end in range(860, 930): modes.demodulate(x[:end], FS)         # no error


def test_wrong_positions_are_dropped():
    t = aircraft.Tracker(); a = "A835AF"
    for k in range(4): t.add(air.position(a, 40.7, -73.9, 9000, k % 2), k * 0.5)
    assert t.ac[a]["pos"][:2] == pytest.approx((40.7, -73.9), abs=1e-3)
    t.add(air.position(a, 41.9, -73.9, 9000, 0), 2.5)                # 72 NM in half a second
    assert t.ac[a]["pos"] is None


def test_on_the_ground_the_scanners_position_helps(tmp_path):
    import sqlite3, scanner
    db = sqlite3.connect(tmp_path / "m.db"); db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"); assert scanner.home_of(db) is None
    scanner.meta_set(db, "station", dict(lat=51.99, lon=4.375)); pair = [H("8C4841753AAB238733C8CD4020B1"), H("8C4841753A8A35323FAEBDAC702D")]
    for home, placed in ((None, False), (scanner.home_of(db), True)):
        t = aircraft.Tracker(); t.home = home
        for k in range(6): t.add(pair[k % 2], 100.0 + k)
        d = t.report(0)[0]; assert ("lat" in d) == placed and d["data"]["on_ground"]
    assert abs(d["lat"] - 52.3206) < 0.01 and abs(d["lon"] - 4.7347) < 0.01


def test_unproved_replies_need_support():
    t = aircraft.Tracker(); a = "A835AF"; r = air.radar_reply(a, 20000)
    assert t.add(r, 0) is None and not t.ac                          # an address nobody has heard
    t.add(air.all_call(a), 1); t.add(r, 2); assert "altitude_ft" not in t.ac[a]["v"]
    t.add(r, 3); assert t.ac[a]["v"]["altitude_ft"][0] == 20000


def test_emergency_is_said_first():
    t = aircraft.Tracker(); a = "A835AF"
    t.add(air.all_call(a), 0); me = 28 << 51 | 1 << 48 | 1 << 45 | 0b0101010100010 << 32
    t.add(air.es(a, me), 1)
    d = t.report(0)[0]
    assert next(iter(d["fields"])) == "Emergency" and d["line"].startswith("GENERAL EMERGENCY")


def test_registered_with_its_own_schedule():
    import receivers
    from receivers import rtlsdr
    receivers.load()
    fn = dict(receivers.LISTENERS["adsb"])["ADS-B"]
    keys = {s["key"]: s["default"] for s in rtlsdr.RtlSdrDriver().settings(None)}
    assert fn.schedule == ("air_s", "air_every_s") and keys["air_s"] > 0 and keys["air_every_s"] >= 10
    assert adsb.listen(AirRx(np.zeros(0), {250000: 250e3}), "adsb", 1) == []      # too slow for it: nothing, not an error


def test_raw_captures_are_decoded_too():
    x = air.on_air(FLIGHTS, 0, 1)
    assert set(adsb.capture(x, FS, 1090.0, None)["aircraft"]) == {f.icao for f in FLIGHTS}
    assert adsb.capture(x, FS, 1086.0, None) == {}


def test_watching_live_stores_as_it_goes(tmp_path, monkeypatch):
    import json, sqlite3, time, types
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "AIR_LIVE_S", 0.2)
    monkeypatch.setattr(adsb, "TRACK", aircraft.Tracker())
    x = air.on_air(FLIGHTS, 0, 2); db = scanner.open_db()

    class Rx(AirRx):
        gain = 30.0
        def set_gain(self, g): self.gain = g
        def stream(self, fc, rate, seconds, chunk=65536):
            for i in range(0, 10 ** 9, chunk): time.sleep(0.01); k = i % (len(x) - chunk); yield x[k:k + chunk], None

    a = dict(id="s1", rx="rtl0", mhz=1090.0, mode="aircraft", until=time.time() + 60); scanner.meta_set(db, "audio", a)
    w = types.SimpleNamespace(rx=Rx(x), settings={}, dev="rtl0", db=db, stop=False, state=lambda *_, **k: None)
    import threading
    def end():
        time.sleep(4); c = sqlite3.connect(tmp_path / "a.db", timeout=10); c.execute("DELETE FROM meta WHERE key = 'audio'"); c.commit(); c.close()
    threading.Thread(target=end, daemon=True).start()
    t = time.time(); scanner.Worker.run_aircraft(w, a); assert time.time() - t < 12          # Stop ends it
    assert w.rx.gain == 30.0 and scanner.meta_get(db, "audio_state")["state"] == "stopped"
    rows = db.execute("SELECT dev_id, model, data FROM decodes WHERE band = 'adsb'").fetchall()
    assert {r[0] for r in rows} == {f.icao for f in FLIGHTS} and all("lat" in r[2] for r in rows[-3:])


def test_many_aircraft_are_one_signal(monkeypatch):
    import web
    devs = [dict(kind="aircraft", title=f.icao, model=f.icao, id="", source="ADS-B", n=3, first=0, last=1, freq=1090.0, rssi=None, snr=None, brief="") for f in FLIGHTS]
    monkeypatch.setattr(web, "decoded_devices", lambda b, t0, t1, kind="aircraft": devs * (kind == "aircraft"))
    d = web.cross_check_decoded([], "adsb", 0, 1)
    assert len(d) == 1 and d[0]["label"] == "3 aircraft" and len(d[0]["decoded"]) == 3
