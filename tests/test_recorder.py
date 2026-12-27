"""Scheduled recordings and satellite passes (fixed orbital elements, no network)."""
import json, sqlite3
import bands as BD, recorder as R, satpass as S

# Meteor-M N2-3-like elements (sun-synchronous, ~14.2 revs/day)
TLE = dict(catnr=57166, name="METEOR-M2 3",
           l1="1 57166U 23091A   25300.50000000  .00000100  00000+0  60000-4 0  9990",
           l2="2 57166  98.7000 300.0000 0005000  90.0000 270.0000 14.23000000 12345")
EPOCH = 1761307200.0          # 2025-10-27 12:00 UTC (the elements' epoch)


def test_passes_are_sane():
    ps = S.passes(TLE, 51.5, -0.13, EPOCH, hours=24, min_el=10)
    assert 3 <= len(ps) <= 8
    for p in ps:
        if p["aos"] <= EPOCH: continue                         # already up when the window starts
        assert 10 <= p["max_el"] <= 90 and 300 < p["los"] - p["aos"] < 1000 and p["aos"] < p["tca"] < p["los"]
        el, _ = S.look(TLE, 51.5, -0.13, [p["aos"] - 30, p["tca"], p["los"] + 30])
        assert el[0] < 5 < el[1] and el[2] < 5 and abs(el[1] - p["max_el"]) < 0.5


def test_occurrences():
    day = 1_800_000_000 - 1_800_000_000 % 86400
    r = dict(id="a", daily="14:30", minutes=20)
    assert R.occurrences(r, day + 14 * 3600) == ("a@%d" % (day + 52200), day + 52200, day + 52200 + 1200)
    assert R.occurrences(r, day + 52200 + 600)[1] == day + 52200                # running now
    assert R.occurrences(r, day + 52200 + 1300)[1] == day + 86400 + 52200        # tomorrow's
    assert R.occurrences(dict(id="b", at=day + 5, minutes=1), day)[1] == day + 5
    assert R.occurrences(dict(id="b", at=day + 5, minutes=1), day + 66) is None                 # over


class DB:
    def __init__(self):
        self.c = sqlite3.connect(":memory:"); self.c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    def get(self, db, k, d=None):
        r = self.c.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone(); return json.loads(r[0]) if r else d
    def set(self, db, k, v):
        self.c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, json.dumps(v)))


def test_recorder_starts_each_occurrence_once_and_satellite_passes(monkeypatch):
    monkeypatch.setitem(BD.RECEIVERS, "rtl9", dict(spectrum="host", rx=[(24, 1766)], name="rtl"))
    d = DB(); rec = R.Recorder(d.c, d.get, d.set); now = EPOCH
    d.set(None, "recordings", [dict(id="fax", label="fax", mhz=6.3386, mode="usb", decoder="wefax", minutes=20, at=now - 60),
                               dict(id="iss", label="iss", mhz=145.8, mode="nfm", decoder="sstv", minutes=10, at=now + 5000)])
    rec.tick(now)
    assert d.get(None, "audio") is None                        # 6.3 MHz: no receiver here tunes HF...
    assert "fax@%d" % int(now - 60) in d.get(None, "rec_runs")  # ...and it isn't retried every tick
    rec.tick(now + 5001)
    a = d.get(None, "audio")
    assert a["kind"] == "rec" and a["rx"] == "rtl9" and a["decoder"] == "sstv" and a["mode"] == "nfm" and a["until"] == now + 5600
    d.set(None, "audio", None)
    rec.tick(now + 5100); assert d.get(None, "audio") is None   # once per occurrence
    # satellites: with elements and a location, each pass is recorded as raw I/Q from just before it rises
    d.set(None, "tles", {"57166": TLE}); d.set(None, "station", dict(lat=51.5, lon=-0.13, sats=True, min_el=20))
    rec.t_tle = 1e18                                          # (no network in tests)
    rec.tick(now)
    p = d.get(None, "passes")["passes"][0]
    assert p["mhz"] == 137.9 and p["max_el"] >= 20
    rec.tick(p["aos"] - 10)
    a = d.get(None, "audio")
    assert a["mode"] == "iq" and a["mhz"] == 137.9 and a["pipeline"] == R.METEOR_PIPELINE and a["until"] == p["los"] + 10 and a["sat"] == 57166


def test_recording_skips_receivers_that_are_off_or_unplugged(monkeypatch):
    for k in ("rtl7", "rtl8", "rtl9"): monkeypatch.setitem(BD.RECEIVERS, k, dict(spectrum="host", rx=[(24, 1766)], name=k))
    d = DB(); rec = R.Recorder(d.c, d.get, d.set); now = EPOCH
    d.set(None, "rx_enabled", {"rtl7": False}); d.set(None, "rx_inventory", dict(absent=[dict(id="rtl8", running=False)]))
    d.set(None, "recordings", [dict(id="iss", label="iss", mhz=145.8, mode="nfm", minutes=10, at=now, rx="rtl7")])
    rec.tick(now + 1)
    assert d.get(None, "audio")["rx"] == "rtl9"


def test_passes_come_back_after_the_settings_are_saved_again():
    d = DB(); rec = R.Recorder(d.c, d.get, d.set); rec.t_tle = 1e18
    d.set(None, "tles", {"57166": TLE}); d.set(None, "station", dict(lat=51.5, lon=-0.13, sats=True, min_el=20))
    rec.tick(EPOCH); assert d.get(None, "passes")["passes"]
    d.c.execute("DELETE FROM meta WHERE key = 'passes'")          # what web.station_set does
    rec.tick(EPOCH + 5); assert d.get(None, "passes")["passes"]
