"""The classifiers/ folder, on synthetic sweeps shaped like what the receivers really record: tilted noise floors,
peak-hold noise 8-9 dB above the average, combs of interference, stations of very different strength."""
import json, os, sqlite3, time
import numpy as np
import bands as BD, classify as C, classifiers


def sweeps(band, n=120, seed=1, tilt=0.0, bins=None):
    """(freq, mean dB, peak dB) of plain receiver noise: 200 averaged FFTs per bin."""
    B = BD.BANDS[band]; rng = np.random.default_rng(seed)
    f = B["f_lo"] + np.arange(int(round((B["f_hi"] - B["f_lo"]) / B["step"])) + 1) * B["step"]
    M = 10 * np.log10(rng.gamma(200, 1 / 200, (n, len(f))))
    X = 10 * np.log10(-np.log(1 - rng.random((n, len(f))) ** (1 / 200)))
    hump = tilt * np.exp(-((f - f.mean()) / (0.3 * (f[-1] - f[0]))) ** 2)
    return f, M + hump, X + hump, rng


def run(band, f, M, X, **kw):
    B = BD.BANDS[band]
    return C.classify(M, X, B["f_lo"], B["step"], np.arange(len(M)) * 10.0, band, **kw)["detections"]


def add(f, A, fc, w, db, rows=slice(None)):
    """Raise bins within w/2 of fc to db over the noise."""
    sel = np.abs(f - fc) <= w / 2
    A[np.ix_(np.arange(len(A))[rows], sel)] += db


def test_plain_noise_is_quiet_in_every_band():
    for band in ("ism433", "ism868", "ism915", "ism315", "sec345", "adsb", "pager", "noaawx", "fm", "airband", "marine", "uhfps", "lte700"):
        for tilt in (0, 3 if band == "noaawx" else 10):          # no antenna tilts 170 kHz by 10 dB
            f, M, X, _ = sweeps(band, seed=len(band) + tilt, tilt=tilt)
            d = run(band, f, M, X, region="US", xtals=(28.8, 40.0, 48.0))
            assert d == [], (band, tilt, [x["label"] for x in d])


def test_weak_and_strong_fm_stations_on_a_tilted_floor():
    f, M, X, _ = sweeps("fm", tilt=10)
    want = {88.5: 4, 90.9: 8, 94.5: 5, 98.5: 6, 99.5: 9, 104.5: 25}
    for st, db in want.items(): add(f, M, st, 0.15, db); add(f, X, st, 0.15, db)
    add(f, M, 97.75, 0.03, 18); add(f, X, 97.75, 0.03, 15)                      # strong but a needle: not a station
    d = run("fm", f, M, X, region="US")
    assert sorted(x["label"] for x in d if x["kind"] == "known") == sorted(f"FM station {s} MHz" for s in want)
    assert [x["label"] for x in d if x["kind"] == "cw"] == ["Continuous narrowband carrier"]


def test_noaa_channels_that_fill_a_narrow_band():
    f, M, X, _ = sweeps("noaawx")
    add(f, M, 162.55, 0.008, 7); add(f, X, 162.55, 0.008, 5); add(f, M, 162.525, 0.008, 4); add(f, X, 162.525, 0.008, 2)
    assert {x["label"] for x in run("noaawx", f, M, X)} == {"NOAA Weather Radio WX1", "NOAA Weather Radio WX7"}


def test_pager_bursts_in_a_few_sweeps():
    f, M, X, _ = sweeps("pager")
    add(f, X, 929.6375, 0.025, 9, slice(0, 120, 12))
    d = run("pager", f, M, X, region="US")
    assert len(d) == 1 and d[0]["label"].startswith("Pager transmitter 929.6") and d[0]["duty"] < 0.2


def test_comb_is_one_finding_and_bursts_between_its_teeth_survive():
    f, M, X, _ = sweeps("ism433")
    for k in range(28):
        fc = 433.21 + 0.0556 * k; add(f, M, fc, 0.005, 4 + 15 * (k > 18)); add(f, X, fc, 0.005, 3 + 15 * (k > 18))
    add(f, X, 433.92, 0.02, 25, slice(0, 120, 15)); add(f, M, 433.92, 0.02, 14, slice(0, 120, 15))
    d = run("ism433", f, M, X)
    comb = [x for x in d if x["kind"] == "comb"]
    assert len(comb) == 1 and abs(float(comb[0]["label"].split()[-2]) - 55.6) < 0.2 and "kHz" in comb[0]["label"]
    assert [x["label"] for x in d if x["kind"] != "comb"] == ["433.92 MHz device (OOK/FSK remote or sensor)"]


def test_crystal_harmonics_are_spurs_only_when_the_crystal_is_there():
    f, M, X, _ = sweeps("ism915")
    add(f, M, 921.6, 0.05, 6); add(f, X, 921.6, 0.05, 4)
    assert run("ism915", f, M, X, xtals=(28.8,))[0]["label"].startswith("Receiver's own spur")
    assert run("ism915", f, M, X)[0]["kind"] == "cw"


def test_us_cell_carrier_in_the_eu_band():
    f, M, X, _ = sweeps("ism868")
    add(f, M, 869.7, 0.8, 3); add(f, X, 869.7, 0.8, 9)
    d = run("ism868", f, M, X, region="US")
    assert len(d) == 1 and d[0]["label"] == "Cellular band 5 downlink"
    assert run("ism868", f, M, X, region="EU")[0]["label"].startswith("Wide flat signal")


def test_steady_line_among_hopping_channels_is_kept():
    f, M, X, rng = sweeps("ism915")
    for row in range(120): add(f, X, 902.25 + 0.5 * rng.integers(0, 51), 0.05, 25, [row])
    add(f, M, 912.325, 0.05, 11); add(f, X, 912.325, 0.05, 8)
    d = run("ism915", f, M, X)
    assert any(x["kind"] == "hop" for x in d) and any(x["kind"] == "cw" and abs(x["center"] - 912.325) < 0.05 for x in d)


def test_two_tone_fsk_counts_as_one_channel():
    f, M, X, rng = sweeps("ism915")
    for row in range(120):
        fc = 902.75 + 0.5 * rng.integers(0, 50)
        add(f, X, fc - 0.075, 0.05, 25, [row]); add(f, X, fc + 0.075, 0.05, 25, [row])
    hop = [x for x in run("ism915", f, M, X) if x["kind"] == "hop"]
    assert hop and "typical spacing 500 kHz" in hop[0]["evidence"] and "two-tone FSK" in hop[0]["evidence"]


def test_occasional_wifi5_channel():
    f, M, X, _ = sweeps("wifi5", n=100)
    add(f, X, 5745, 17, 30, slice(0, 100, 4)); add(f, M, 5745, 17, 10, slice(0, 100, 4))       # busy in a quarter of the sweeps
    add(f, X, 5731.9, 4.4, 30); add(f, M, 5731.9, 4.4, 20)
    d = run("wifi5", f, M, X)
    assert any(x["kind"] == "wifi" and x["channel"] == 149 and x["width"] == 20 for x in d)
    assert any("not Wi-Fi" in x["label"] for x in d)


def test_sparse_zigbee():
    f, M, X, rng = sweeps("wifi", n=100)
    add(f, X, 2475, 2.0, 18, slice(0, 100, 8))
    for row in range(100): add(f, X, 2403 + rng.integers(0, 74), 0.7, 18, [row])                # Bluetooth everywhere
    z = [x["label"] for x in run("wifi", f, M, X) if x["kind"] == "zigbee"]
    assert z == ["Zigbee / Thread ch 25?"]


def test_no_eu_dect_in_the_us():
    f, M, X, _ = sweeps("dect", n=60)
    fc = 1895.616; add(f, X, fc, 0.7, 15, slice(0, 60, 2))
    assert any("EU DECT" in x["label"] for x in run("dect", f, M, X))
    us = run("dect", f, M, X, region="US")
    assert us and not any("DECT ch" in x["label"] for x in us) and any("Phone" in x["label"] for x in us)


def test_custom_range_borrows_names_and_uses_picked_channels():
    try:
        BD.load_custom({"custom_bands": json.dumps([dict(id=9, key="u9", label="Mine", lo=453.0, hi=463.5, step=0.005)])})
        f, M, X, _ = sweeps("u9")
        add(f, X, 462.5625, 0.012, 20, slice(0, 120, 10)); add(f, X, 453.84, 0.012, 20, slice(0, 120, 10))
        L = {x["label"] for x in run("u9", f, M, X, region="US", names=[(453.84, "Town Fire 453.8400 MHz")])}
        assert L == {"FRS/GMRS channel 1", "Town Fire 453.8400 MHz"}
    finally:
        BD.load_custom({"custom_bands": "[]"})


def test_a_broken_classifier_does_not_hide_the_others(monkeypatch):
    import classifiers.combs as combs
    def boom(c): raise RuntimeError("nope")
    monkeypatch.setattr(combs, "find", boom)
    f, M, X, _ = sweeps("noaawx"); add(f, M, 162.55, 0.008, 7); add(f, X, 162.55, 0.008, 5)
    d = run("noaawx", f, M, X)
    assert any(x["kind"] == "error" for x in d) and any("WX1" in x["label"] for x in d)


def test_region_from_position():
    assert classifiers.region_of(39.74, -104.99) == "US" and classifiers.region_of(52.5, 13.4) == "EU"
    assert classifiers.region_of(-33.9, 151.2) is None and classifiers.region_of(None, None) is None


def test_one_decoded_meter_does_not_rename_a_hopping_network(monkeypatch):
    import web
    dev = dict(kind="sensor", title="SCMplus #1", model="SCMplus", id="1", source="rtl_433", n=1, freq=915.0, brief="", rssi=None)
    monkeypatch.setattr(web, "decoded_devices", lambda b, t0, t1, kind="sensor": [dev] * (kind == "sensor"))
    out = web.cross_check_decoded([C._det("hop", "Hopping network", 904, 926, "likely", "x")], "ism915", 0, 1)
    assert [d["label"] for d in out] == ["SCMplus #1", "Hopping network"]


def test_zigbee_near_the_edge_of_a_focus_range():
    """2470-2480 MHz holds channel 25 but no room beside it to compare with: no error, and nothing in plain noise."""
    rng = np.random.default_rng(4); n = int(10 / 0.0390625) + 1
    M = rng.normal(0, 0.3, (40, n)); X = M + 9 + rng.normal(0, 1, (40, n))
    d = C.classify(M, X, 2470.0, 0.0390625, None, "focus")["detections"]
    assert not any(x["kind"] in ("error", "zigbee") for x in d), d


def test_a_dect_base_is_listed_once():
    f, M, X, _ = sweeps("dect", n=60)
    fc = 1921.536; add(f, X, fc, 0.7, 15, slice(0, 45))
    near = [x["label"] for x in run("dect", f, M, X, region="US") if x["lo"] <= fc <= x["hi"]]
    assert len(near) == 1 and near[0].startswith("US DECT 6.0"), near
