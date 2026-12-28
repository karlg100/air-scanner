"""Decoded data (decoded.py): what decoders store, how it is grouped, and the names it gives signals on the page."""
import importlib, json, sqlite3, sys, threading, time

import pytest

import decoded


@pytest.fixture
def db():
    c = sqlite3.connect(":memory:"); decoded.table(c); return c


def test_newest_value_of_each_field_wins_and_says_how_old_it_is(db):
    decoded.store(db, "rtl0", "fm", "station", [dict(ts=100, freq_mhz=98.5, id="98.5", title="WXAMP", line="First song", fields={"Song": "First song", "Genre": "Rock"}),
                                                dict(ts=200, freq_mhz=98.5, id="98.5", line="Second song", fields={"Song": "Second song", "Genre": ""})])
    e, = decoded.items(db, 0, 300)
    assert (e["kind"], e["title"], e["line"], e["line_ts"], e["n"], e["first"], e["last"]) == ("station", "WXAMP", "Second song", 200, 2, 100, 200)
    assert e["fields"] == {"Song": "Second song", "Genre": "Rock"} and e["at"] == {"Song": 200, "Genre": 100}


def test_numbers_and_trails_come_back_as_given(db):
    decoded.store(db, "rtl0", "adsb", "aircraft", [dict(ts=t, freq_mhz=1090, id="a00001", title="DEMO1", lat=10 + t / 100, lon=-150, data=dict(altitude_ft=1000 * t, on_ground=False))
                                                   for t in range(1, 30)] + [dict(ts=40, freq_mhz=1090, id="a00001", data=dict(speed_kt=300))])
    e, = decoded.items(db, 0, 100, kind="aircraft")
    assert e["data"] == dict(altitude_ft=29000, on_ground=False, speed_kt=300) and e["lat"] == 10.29
    t = decoded.trails(db, "aircraft", 0, 100)["a00001"]
    assert len(t) == 29 and t[0] == [1, 10.01, -150] and t[-1][0] == 29


def test_what_an_aircraft_no_longer_sends_isnt_its_present_state(db):
    decoded.store(db, "rtl0", "adsb", "aircraft", [
        dict(ts=100, freq_mhz=1090, id="a00001", title="DEMO1", line="30,000 ft", lat=10.0, lon=-150.0, data=dict(altitude_ft=30000, callsign="DEMO1", emergency="fire"),
             fields={"Callsign": "DEMO1", "Altitude": "30,000 ft", "Emergency": "fire", "Position": "10, -150"}),
        dict(ts=300, freq_mhz=1090, id="a00001", data=dict(squawk="1200"), fields={"Squawk": "1200"})])
    e, = decoded.items(db, 0, 400)
    assert e["data"] == dict(squawk="1200", callsign="DEMO1") and set(e["fields"]) == {"Squawk", "Callsign", "Position"} and e["line"] is None
    assert (e["title"], e["lat"], e["pos_ts"], e["last"]) == ("DEMO1", 10.0, 100, 300)      # where it was, and when that was


def test_sensors_from_rtl_433_and_a_listener_that_names_its_kind(db):
    from receivers import rtl433
    now = time.time()
    rtl433.store(db, "rtl0", "ism433", [dict(ts=now, freq_mhz=433.92, model="Acurite-Tower", id=4711, temperature_C=21.4, battery_ok=0, flags="x")])
    rtl433.store(db, "rtl0", "adsb", [dict(kind="aircraft", ts=now, freq_mhz=1090.0, id="a1", title="DEMO1", line="35,000 ft")], source="adsb")
    air, sen = sorted(decoded.items(db, now - 9, now + 9), key=lambda e: e["kind"])
    assert (sen["kind"], sen["title"], sen["line"]) == ("sensor", "Acurite-Tower #4711", "21.4 °C, battery LOW")
    assert sen["fields"] == {"Temperature": "21.4 °C", "Battery": "LOW", "Flags": "x"}
    assert (air["kind"], air["title"], air["source"], air["model"]) == ("aircraft", "DEMO1", "adsb", None)
    assert [e["kind"] for e in decoded.items(db, now - 9, now + 9, kind="sensor")] == ["sensor"]


def test_confidence_is_the_newest_rows_and_decoded_unless_said(db):
    decoded.store(db, "rtl0", "lightning", "lightning", [dict(ts=t, freq_mhz=53, id="s1", confidence=c, data=dict(turn=t)) for t, c in ((1, "possible"), (2, "likely"))])
    decoded.store(db, "rtl0", "fm", "station", [dict(ts=1, freq_mhz=98.5, id="98.5")])
    assert {e["kind"]: e["confidence"] for e in decoded.items(db, 0, 9)} == {"lightning": "likely", "station": "decoded"}


def test_the_scanners_own_decoders_get_their_kind_from_the_model(db):
    from receivers import rtl433
    rows = [dict(ts=t, freq_mhz=144.39, model="APRS", id="N0CALL-9", lat=10 + t, lon=-150, summary=f"at {t}", speed_km_h=40) for t in (1, 2)] + \
        [dict(ts=1, freq_mhz=162.55, model="Weather alert", id="WXDEMO", event="Tornado Warning", summary="Tornado Warning for Demo County"),
         dict(ts=1, freq_mhz=433.92, model="Acurite-Tower", id=1)]
    rtl433.store(db, "rtl0", "ham2m", rows)
    E = {e["kind"]: e for e in decoded.items(db, 0, 9)}
    assert set(E) == {"ham", "alert", "sensor"} and (E["ham"]["title"], E["ham"]["line"], E["ham"]["lat"]) == ("N0CALL-9", "at 2", 12)
    assert "Summary" not in E["ham"]["fields"] and E["alert"]["line"].startswith("Tornado")
    assert [e["kind"] for e in decoded.items(db, 0, 9, kind="ham")] == ["ham"] and [e["kind"] for e in decoded.items(db, 0, 9, kind="sensor")] == ["sensor"]
    assert [p[1] for p in decoded.trails(db, "ham", 0, 9)["N0CALL-9"]] == [11, 12]
    assert [r["line"] for r in decoded.history(db, "ham", "N0CALL-9", 0, 9, "APRS")] == ["at 2", "at 1"]


def test_airliners_text_messages_are_not_sensors(db):
    from receivers import rtl433
    rtl433.store(db, "rtl", "airband", [dict(ts=1, freq_mhz=130.45, model="ACARS", id="NDEMO1", summary="NDEMO1, from the aircraft: weather")], source="ACARS")
    assert [(e["kind"], e["id"]) for e in decoded.items(db, 0, 9)] == [("flight message", "NDEMO1")] and not decoded.items(db, 0, 9, kind="sensor")


def test_history_lists_changes_not_repeats(db):
    decoded.store(db, "rtl0", "fm", "station", [dict(ts=t, freq_mhz=98.5, id="98.5", line="A" if t < 30 else "B") for t in (10, 20, 30, 40)])
    assert [(r["line"], r["ts"]) for r in decoded.history(db, "station", "98.5", 0, 99)] == [("B", 30), ("A", 10)]


def test_bad_items_and_a_database_without_decodes(db):
    with pytest.raises(ValueError): decoded.store(db, "r", "fm", "stations", [dict(id="1", freq_mhz=1)])
    with pytest.raises(ValueError): decoded.store(db, "r", "fm", "station", [dict(freq_mhz=1)])
    empty = sqlite3.connect(":memory:")
    assert decoded.items(empty, 0, 9) == [] and decoded.times(empty, "lightning", 0, 9) == [] and decoded.history(empty, "station", "1", 0, 9) == []


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRSCAN_DB", str(tmp_path / "w.db")); sys.modules.pop("web", None)
    import scanner
    importlib.reload(scanner); con = scanner.open_db()
    import web as w
    yield w, con
    con.close(); sys.modules.pop("web", None)
    monkeypatch.undo(); importlib.reload(scanner)


def test_signals_carry_the_name_they_send(web):
    w, con = web; now = time.time()
    decoded.store(con, "rtl0", "fm", "station", [dict(ts=now - 7200, freq_mhz=98.5, id="98.5", title="WXAMP")])
    decoded.store(con, "rtl0", "adsb", "aircraft", [dict(ts=now - 20, freq_mhz=1090, id=str(i), title=f"D{i}") for i in range(3)])
    fm = [dict(kind="known", label=f"FM station {f} MHz", lo=f - .1, hi=f + .1, center=f, confidence="likely", evidence="x") for f in (98.5, 101.1)]
    out = w.cross_check_decoded(fm, "fm", now - 300, now)
    assert {(d["label"], d["confidence"]) for d in out} == {("WXAMP", "decoded"), ("FM station 101.1 MHz", "likely")}
    out = w.cross_check_decoded([], "adsb", now - 300, now)                 # too brief for the sweeps: still listed, once, not per aircraft
    assert [d["label"] for d in out] == ["3 aircraft"]
    bits = [dict(w.clf._det("known", "x", f - .1, f + .1, "possible", ""), t0=now - 300 + k * 100, t1=now - 200 + k * 100) for k, f in enumerate((1089.8, 1090.1, 1090.3))]
    b, = w.name_boxes(bits, "adsb", now - 300, now)
    assert (b["label"], b["t0"], b["t1"], round(b["hi"] - b["lo"], 2)) == ("3 aircraft", now - 300, now, 0.7)
    wide = [dict(w.clf._det("comb", "Interference", 1087, 1093, "possible", ""), t0=now - 300, t1=now)]
    new = [b for b in w.name_boxes(wide, "adsb", now - 300, now) if b["label"] == "3 aircraft"]
    assert len(new) == 1 and new[0]["t1"] > new[0]["t0"] >= now - 300          # beside a wide box, its own one still has its times
    page = w.decoded_page(now - 300, now, trail=True)
    assert {k["id"]: k["n"] for k in page["kinds"]}["aircraft"] == 3 and len(page["items"]) == 3


def test_media_joins_one_station_but_not_two_neighbours(web):
    w, con = web; now = time.time()
    box = lambda f: dict(t1=now, peak_db=20, media=dict(type="audio", mode="wfm", decoder=None, mhz=f, label=f"FM station {f}"))
    for f in (90.8, 90.9, 98.5, 98.6): w.media_record("fm", [box(f)] * 2)
    decoded.store(con, "rtl0", "fm", "station", [dict(ts=now, freq_mhz=98.5, id="98.5", title="WXAMP"), dict(ts=now, freq_mhz=98.6, id="98.6", title="WTEST")])
    H = w.media_page()["heard"]
    assert len(H) == 3 and {h["station"]["title"] for h in H if h["station"]} == {"WXAMP", "WTEST"}


def test_one_station_measured_a_bin_off_is_one_box(web, monkeypatch):
    w, con = web; now = time.time() // 120 * 120
    monkeypatch.setattr(w.time, "time", lambda: now)
    fs = iter([90.9, 90.8, 90.9, 91.0, 90.9] * 20)
    def fake(M, X, f_lo, step, ts, band, **kw):
        f = next(fs); return dict(detections=[dict(kind="known", label=f"FM station {f} MHz", lo=round(f - .14, 3), hi=round(f + .14, 3) - (f - 90.9) * .8, center=f, confidence="likely", evidence="")])
    monkeypatch.setattr(w.clf, "classify", fake)
    import numpy as np
    B = w.BD.BANDS["fm"]; blob = np.zeros(len(B["freq"]), np.float16).tobytes()
    monkeypatch.setattr(w, "band_rows_thin", lambda *a, **k: [(now - 3600 + 20 * i, blob, blob) for i in range(180)])
    r = w.classify_timeline("fm", now - 3600, now)
    assert [b["label"] for b in r["boxes"]] == ["FM station 90.9 MHz"] and r["boxes"][0]["t1"] - r["boxes"][0]["t0"] >= 3590
    json.dumps(r)


def test_classifiers_load_once_however_many_ask():
    import classifiers
    was = list(classifiers._MODS); classifiers._MODS.clear()
    T = [threading.Thread(target=classifiers.modules) for _ in range(8)]
    for t in T: t.start()
    for t in T: t.join()
    try: assert len(classifiers._MODS) == len(set(classifiers._MODS)) == len(was or classifiers._MODS)
    finally: classifiers._MODS[:] = was or classifiers._MODS


def test_lora_radios_have_their_own_heading():
    assert [decoded.kind_of(m) for m in ("Meshtastic", "LoRaWAN", "private LoRa network", "LoRa", "Acurite-00275rm")] == ["lora"] * 4 + ["sensor"]
