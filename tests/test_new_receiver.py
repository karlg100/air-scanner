"""A receiver seen for the first time takes the free bands and leaves every other assignment alone."""
import json, sqlite3
import bands as BD, rxd


def test_new_receiver_keeps_custom_ranges_assigned(monkeypatch):
    db = sqlite3.connect(":memory:"); db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    db.execute("CREATE TABLE events (ts REAL, text TEXT, created REAL, source TEXT)")
    caps = {"rtl0": dict(BD.RECEIVERS["sdr24"], name="RTL-SDR", rx=[(24, 1766)], driver="rtlsdr"), "sdr24": BD.RECEIVERS["sdr24"]}
    put = lambda k, v: db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, json.dumps(v)))
    put("custom_bands", [dict(id=7, key="u7", label="Town police", short="Police", lo=154.0, hi=155.7, step=0.005)])
    put("band_assign", {"u7": "rtl0", "fm": "rtl0"}); put("rx_seen", ["rtl0"]); put("rx_caps", caps)
    monkeypatch.setattr(BD, "RECEIVERS", dict(BD.RECEIVERS))
    s = rxd.Supervisor.__new__(rxd.Supervisor); s.db = db; s.event = lambda text: None
    BD.load_receivers({"rx_caps": json.dumps(caps)})          # as publish_caps does: the supervisor doesn't know the custom ranges
    assert "u7" not in BD.BANDS
    try:
        s.auto_assign({"usb:1": "rtl0", "usb:2": "sdr24"})
        a = json.loads(db.execute("SELECT value FROM meta WHERE key = 'band_assign'").fetchone()[0])
        assert a["u7"] == "rtl0" and a["fm"] == "rtl0"
    finally:
        BD.load_custom({"custom_bands": "[]"})
