"""Cars by their tire sensors, and the log of when they were heard (cars.py). Every sensor here is made up."""
import json, sqlite3, time
import pytest

import cars, decoded, web

T0 = time.mktime((2027, 3, 1, 8, 0, 0, 0, 0, -1))              # a Monday


class Road:
    """A scanner that listens on 315 MHz, at times set by the test."""
    def __init__(self, path, monkeypatch):
        self.db = sqlite3.connect(path); decoded.table(self.db); self.now = T0; monkeypatch.setattr(cars.time, "time", lambda: self.now)
        cars._CACHE.clear()

    def listen(self, secs, said=()):
        """said: (seconds into it, sensor[, model])"""
        t = self.now; self.now += secs
        cars.heard(self.db, "ism315", [dict(type="TPMS", model=(s[2:] or ["PMV-107J"])[0], id=s[1], ts=t + s[0], freq_mhz=314.98, pressure_kPa=220.6, temperature_C=9.0, snr=11.0) for s in said], secs)

    def wait(self, s): self.now += s
    def cars(self, **k): return {e["id"]: e for e in cars.items(self.db, **k)}


@pytest.fixture
def road(tmp_path, monkeypatch): return Road(tmp_path / "t.db", monkeypatch)


SET = ("01a11842", "02b22842", "03c33842", "04d44842")


def test_a_parked_car_is_one_visit(road):
    for k in range(60): road.listen(60, [(5 * i, s) for i, s in enumerate(SET) if (k + i) % 3])
    c, = road.cars().values(); assert c["title"] == "Car 1" and c["confidence"] == "likely" and c["data"]["tires"] == 4 and c["data"]["visits"] == 1
    assert c["line"] == "here for 59 min · 4 tires, 32 psi, 9 °C" and c["fields"]["Today"] == "once" and c["data"]["listened_h"]["today"] == 1.0 and "alike" in c["fields"]["One car because"]
    for _ in range(9 * 6): road.wait(590); road.listen(10)               # nine hours with little listening: it may well still be there
    assert next(iter(road.cars().values()))["line"].startswith("here for")
    road.listen(90); assert next(iter(road.cars().values()))["line"].startswith("stayed 59 min")
    road.wait(3600); road.listen(60, [(3, SET[1])]); c, = road.cars().values()
    assert c["data"]["visits"] == 2 and c["line"] == "passed by · 1 tire, 32 psi, 9 °C"
    L = cars.log(road.db, 1); assert [(v["tires"], v["open"]) for v in L] == [(1, True), (4, False)] and L[1]["until"] - L[1]["ts"] > 3500


def test_a_commuter_is_known_by_passing(road):
    """Sensors with nothing in common, that come by together."""
    A, B = "0a1b2c3", "7f00e55"
    for day in range(5):
        road.now = T0 + day * 86400; road.listen(1200, [(300, A), (304, B)]); road.listen(1200, [(200, "%07x" % (0x1111111 * (day + 1)))])
        if day == 0: assert road.cars()["1"]["confidence"] == "possible"               # once could be two cars in a row
    c = road.cars()["1"]; assert c["confidence"] == "likely" and c["data"]["tires"] == 2 and len(road.cars()) == 6
    assert (c["data"]["today"], c["data"]["week"], c["data"]["year"]) == (1, 5, 5) and c["fields"]["Last 7 days"] == "5 times, on 5 days"
    assert c["fields"]["Mostly heard"] == "weekdays, 8:00 to 10:00 (5 of 5 visits)"


def test_who_meets_in_traffic_once_isnt_one_car(road):
    for k in range(6):
        road.listen(1200, [(300, "0a1b2c3")] + [(302, "7f00e55")] * (k == 0)); road.listen(1200, [(300, "7f00e55")])
    assert {c["data"]["tires"] for c in road.cars().values()} == {1}


def test_two_parked_cars_stay_two(road):
    """Side by side for hours says nothing; coming and leaving together three times does."""
    for k in range(40): road.listen(60, [(1, "0a1b2c3"), (2, "7f00e55")])
    road.listen(700); assert len(road.cars()) == 2 or road.cars()["1"]["confidence"] == "possible"
    for _ in range(3):
        for k in range(40): road.listen(60, [(1, "0a1b2c3"), (2, "7f00e55")])
        road.listen(700)
    assert road.cars()["1"]["confidence"] == "likely"


def test_types_dont_mix_and_five_is_the_most(road):
    road.listen(60, [(1, "0a1b2842"), (2, "0b1b2842", "Toyota")]); assert len(road.cars()) == 2
    road.listen(1300); road.listen(60, [(i, f"0{i}777abc") for i in range(1, 9)]); assert max(c["data"]["tires"] for c in road.cars().values()) <= cars.MOST


def test_names_and_forgetting(road):
    road.listen(60, [(1, SET[0]), (2, SET[1])]); cars.rename(road.db, "1", "  My   car "); assert road.cars()["1"]["title"] == "My car"
    road.listen(60, [(1, SET[2])]); assert road.cars()["1"]["title"] == "My car" and road.cars()["1"]["data"]["tires"] == 3
    cars.rename(road.db, "1", ""); assert road.cars()["1"]["title"] == "Car 1"
    cars.forget(road.db, "1"); assert road.cars() == {} and cars.log(road.db, 1) == []
    road.listen(60, [(1, SET[0])]); assert list(road.cars()) == ["4"]                # not the old number again
    with pytest.raises(ValueError): cars.rename(road.db, "77", "x")


def test_the_log_begins_with_the_messages_there_are(road):
    msg = lambda ts, i: road.db.execute("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", (ts, "rtl0", "ism315", "weak signals", 314.98, "PMV-107J", i, None, 9.0, json.dumps(dict(type="TPMS", pressure_kPa=213.3, temperature_C=1.0))))
    for k in range(20): msg(T0 - 90000 + 60 * k, SET[0])
    msg(T0 - 40000, SET[0]); road.listen(60, [(1, SET[0])]); c, = road.cars().values(); assert c["n"] == 22 and c["data"]["visits"] == 3
    assert road.cars(t0=T0 - 90000, t1=T0 - 50000) and cars.summary(road.db)["cars"] == 1


def test_nothing_heard_yet(tmp_path):
    db = sqlite3.connect(tmp_path / "e.db"); assert cars.items(db) == [] and cars.log(db, 1) == [] and cars.summary(db) == dict(cars=0)
    cars.heard(db, "ism433", [dict(model="Acurite-Tower", id=1, ts=1)], 10); assert db.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0          # nor for other sensors


def test_listening_is_counted_for_the_cars_own_band(road):
    road.listen(3600, [(1, SET[0])]); road.now += 5
    cars.heard(road.db, "ism433", [dict(type="TPMS", model="Ford", id="abc123", ts=road.now, freq_mhz=433.92, pressure_kPa=220.6)], 1800)
    assert {c["band"]: c["data"]["listened_h"]["today"] for c in road.cars().values()} == {"ism315": 1.0, "ism433": 0.5}
    L = cars.summary(road.db)["listened_h"]; assert {b: x["today"] for b, x in L.items()} == {"ism315": 1.0, "ism433": 0.5}


def test_on_the_page(road, tmp_path, monkeypatch):
    monkeypatch.setattr(web, "DB_PATH", str(tmp_path / "t.db")); road.db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"); road.now = time.mktime(time.localtime()) - 60; road.listen(30, [(1, SET[0]), (2, SET[1])])
    from receivers import rtl433
    rtl433.store(road.db, "rtl0", "ism315", [dict(ts=road.now, freq_mhz=314.98, model="PMV-107J", type="TPMS", id=SET[0], pressure_kPa=220.6), dict(ts=road.now, freq_mhz=315, model="Other", id=5)])
    monkeypatch.undo(); monkeypatch.setattr(web, "DB_PATH", str(tmp_path / "t.db"))
    r = web.decoded_page(road.now - 600, road.now + 60); assert sorted((e["kind"], e["title"]) for e in r["items"]) == [("car", "Car 1"), ("sensor", "Other #5")]
    assert web.decoded_history("car", "1", None, 0, 1)["rows"][0]["tires"] == 2 and web.cars_page()["cars"] == 1
    web.cars_set(dict(id="1", name="Ours")); assert web.cars_page()["items"][0]["title"] == "Ours"
