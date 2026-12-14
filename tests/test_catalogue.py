"""The band catalogue (opt-in bands for wide-range receivers), the 902-928 MHz detectors (meters, LoRa, mesh hopping,
Wi-Fi HaLow), label templates, coarse-grid stitching and the rtl_433 listener rotation."""
import numpy as np
import bands as BD
import classify as C
from receivers import hostdsp, rtl433


def test_catalogue_is_consistent():
    codes = {}
    for k in BD.BAND_ORDER:
        b = BD.BANDS[k]
        assert b["f_lo"] < b["f_hi"] and b["step"] > 0 and b["group"]
        for c in b["regions"]:
            assert c not in codes, (c, k, codes.get(c)); codes[c] = k
        for kn in b["known"]:
            assert kn[0] <= kn[1] and b["f_lo"] - 1 <= kn[0] and kn[1] <= b["f_hi"] + 1, (k, kn)
    # the new bands are opt-in; the original eight still auto-assign
    assert all(BD.BANDS[k]["auto"] for k in ("wifi", "wifi5", "dect", "n41", "ism433", "ism868", "ism915", "adsb"))
    assert not any(BD.BANDS[k]["auto"] for k in ("survey", "fm", "airband", "noaawx", "tvuhf", "pager", "ism315"))
    assert BD.BANDS["survey"]["every_s"] == 600 and BD.BANDS["survey"]["dwell_ms"] == 15


def test_rtl_hears_the_catalogue():
    BD.RECEIVERS["rtlx"] = dict(name="RTL-SDR", chip="RTL2832U", bw_max=1.92, xtal=28.8, rx=[(24, 1766)], rates={2400000: 2.4e6},
                                meta="rx:rtlx", cfg="rx_cfg:rtlx", driver="rtlsdr", profile="rtlsdr", spectrum="host")
    try:
        for k in ("survey", "fm", "airband", "marine", "noaawx", "ism315", "sec345", "tvuhf", "pager", "gpsl1", "iridium", "cb"):
            assert BD.support("rtlx", k) == "yes", k
        P = BD.plan("rtlx", "survey")
        assert 900 < len(P["los"]) < 1200 and min(P["los"]) < 26 and max(P["los"]) > 1764
    finally:
        BD.RECEIVERS.pop("rtlx")


def test_label_templates():
    assert C.us_tv_channel(473) == 14 and C.us_tv_channel(605) == 36 and C.us_tv_channel(177) == 7 and C.us_tv_channel(300) is None
    assert C._fill("FM station {f:.1f} MHz", 98.512, 98.5) == "FM station 98.5 MHz"
    assert C._fill("Digital TV channel {tvch}", 479.3, 479.0) == "Digital TV channel 15"


def _ism915(rows=60, seed=0):
    rng = np.random.default_rng(seed)
    g = C.Grid(902.0, 0.025, 1041)
    M = rng.normal(-95, 1, (rows, 1041)); X = M + np.abs(rng.normal(3, 1, (rows, 1041)))
    return g, M, X, rng


def _light(g, X, row, f, w, level=-60):
    k = (np.abs(g.f - f) <= w / 2)
    X[row, k] = level


def test_ert_meters_910_920():
    g, M, X, rng = _ism915()
    for row in range(60):
        if row % 2: _light(g, X, row, round(rng.uniform(910.2, 919.8) / 0.025) * 0.025, 0.04)
    d = C.ism900(g, M, X)
    assert d and d[0]["kind"] == "meter" and "ERT" in d[0]["label"] and d[0]["confidence"] == "likely"


def test_lora_grid():
    g, M, X, rng = _ism915(seed=1)
    for row in range(60):
        if row % 2: _light(g, X, row, 902.3 + 0.2 * rng.integers(0, 64), 0.12)
    d = C.ism900(g, M, X)
    assert d and d[0]["kind"] == "lora"


def test_mesh_hopping_whole_band():
    g, M, X, rng = _ism915(seed=2)
    for row in range(60):
        for _ in range(2): _light(g, X, row, 902.2 + 0.4 * rng.integers(0, 64) + 0.05, 0.05)
    d = C.ism900(g, M, X)
    assert d and d[0]["kind"] == "hop" and "mesh" in d[0]["label"]


def test_halow_and_steady_carrier_ignored():
    g, M, X, rng = _ism915(seed=3)
    for row in range(0, 60, 3): _light(g, X, row, 915.0, 2.0)          # bursty 2 MHz flat block
    X[:, np.abs(g.f - 908.42) < 0.02] = -50                              # an always-on carrier is no hop
    d = C.ism900(g, M, X)
    assert any(x["kind"] == "halow" and "2 MHz" in x["label"] and x["confidence"] == "likely" for x in d)
    assert not any(x["kind"] in ("hop", "meter", "lora") for x in d)


def test_classify_uses_it_and_generic_skips_claimed():
    g, M, X, rng = _ism915(seed=4)
    for row in range(60):
        if row % 2: _light(g, X, row, round(rng.uniform(910.2, 919.8) / 0.025) * 0.025, 0.04)
    r = C.classify(M, X, 902.0, 0.025, band="ism915")
    kinds = [d["kind"] for d in r["detections"]]
    assert "meter" in kinds and "unknown_burst" not in kinds


def test_coarse_stitch_keeps_narrow_peaks():
    freq = np.arange(100, 110.0001, 0.1); los = [101.0, 103.0, 105.0, 107.0, 109.0]
    per = {}
    for lo in los:
        ax = np.arange(lo - 1, lo + 1, 0.0375); per[lo] = (ax, np.full(len(ax), -90.0))
    ax, v = per[103.0]; v[np.argmin(abs(ax - 103.437))] = -20
    out = hostdsp.stitch(freq, dict(los=los, join="nearest"), per)
    assert out.max() == -20 and abs(freq[out.argmax()] - 103.4) < 0.06


def test_rtl433_rotates_915_windows():
    seen = []
    class FakeRx:
        caps = type("c", (), dict(rates={1024000: 1.024e6, 250000: 250e3}))()
        def tune(self, f): seen.append(f); return f
        def stream(self, *a): return iter(())
    old = rtl433.decode_stream; rtl433.decode_stream = lambda *a, **k: []
    try:
        for _ in range(5): rtl433.listen(FakeRx(), "ism915", 1)
    finally:
        rtl433.decode_stream = old
    assert seen[:4] == [915.0, 912.6, 917.4, 910.6] and seen[4] == 915.0
    assert rtl433.LISTEN["ism315"] and rtl433.LISTEN["sec345"]


def test_neighbouring_fm_stations_are_separate():
    B = BD.BANDS["fm"]; f = B["freq"]; rng = np.random.default_rng(5)
    M = -90 + rng.normal(0, 0.5, (20, len(f)))
    for st in (93.7, 94.1, 94.5, 99.5, 104.5):                    # stations 400 kHz apart: no quiet gap between them
        M[:, np.abs(f - st) <= 0.1] = -50 - 6 * np.abs(f[np.abs(f - st) <= 0.1] - st) / 0.1
    M[:, (f > 93.6) & (f < 94.6)] = np.maximum(M[:, (f > 93.6) & (f < 94.6)], -75)   # skirts fill the gaps
    X = M + 3
    r = C.classify(M, X, B["f_lo"], B["step"], band="fm")
    labels = sorted(d["label"] for d in r["detections"])
    assert labels == ["FM station 104.5 MHz", "FM station 93.7 MHz", "FM station 94.1 MHz", "FM station 94.5 MHz", "FM station 99.5 MHz"], labels


def test_custom_ranges_load_and_unload():
    import json
    try:
        BD.load_custom({"custom_bands": json.dumps([dict(id=1, key="u1", label="Baby monitor", lo=462.0, hi=463.5)])})
        b = BD.BANDS["u1"]
        assert "u1" in BD.BAND_ORDER and b["group"] == "Custom" and not b["auto"] and b["step"] == 0.001 and 8001 in b["regions"]
        assert BD.bands_meta()["u1"]["custom"] is True
        BD.load_custom({})                                                 # no key: nothing changes (the supervisor's meta)
        assert "u1" in BD.BANDS
        BD.load_custom({"custom_bands": "[]"})
        assert "u1" not in BD.BANDS and "u1" not in BD.BAND_ORDER
    finally:
        BD.load_custom({"custom_bands": "[]"})
    assert BD.custom_step(462, 463.5) == 0.001 and BD.custom_step(100, 200) == 0.05 and BD.custom_step(24, 1766) == 1.0


def test_hf_comb_finds_house_noise_not_am_stations():
    B = BD.BANDS["hfsurvey"]; f = B["freq"]; rng = np.random.default_rng(7)
    M = -100 + rng.normal(0, 0.7, (12, len(f)))
    for k in range(40):                                              # a charger's 67 kHz harmonics from 3 to 5.7 MHz
        M[:, np.argmin(np.abs(f - (3.0 + 0.067 * k)))] += 14
    r = C.classify(M, M + 3, B["f_lo"], B["step"], band="hfsurvey")
    comb = [d for d in r["detections"] if d["kind"] == "comb"]
    assert comb and "67.0 kHz" in comb[0]["label"] and comb[0]["confidence"] == "likely"
    B = BD.BANDS["mw"]; f = B["freq"]
    M = -100 + rng.normal(0, 0.7, (12, len(f)))
    for st in np.arange(0.54, 1.70, 0.03): M[:, np.argmin(np.abs(f - st))] += 20     # AM stations on the 10 kHz grid
    r = C.classify(M, M + 3, B["f_lo"], B["step"], band="mw")
    assert not any(d["kind"] == "comb" for d in r["detections"])
    assert any(d["label"].startswith("AM station ") and d["label"].endswith(" kHz") for d in r["detections"])


def test_adjustable_antennas_give_lengths_within_reach():
    import antennas as A
    assert A.fit("vdipole", 137.8, 138.0) == dict(fit="good", note="set each arm to about 54 cm", arm_cm=54.4)
    assert A.fit("vdipole", 1089, 1091)["fit"] == "usable" and A.fit("vdipole", 1089, 1091)["arm_cm"] == 20.6   # three quarters
    assert A.fit("vdipole", 0.5, 1.7)["fit"] == "poor"
    assert A.fit("telescopic", 433, 434)["note"] == "set the rod to about 17 cm"
    assert A.fit("dipole", 915, 916)["fit"] == "good"
    assert {"vdipole", "telescopic"} <= {o["value"] for o in A.options()}


def test_occasional_bursts_are_found():
    """A sensor that a sweep catches in only ~1 sweep out of 10 (it sends a few ms every minute or so) is still found."""
    import numpy as np, classify as clf, bands as BD
    B = BD.BANDS["ism433"]; n = int(round((B["f_hi"] - B["f_lo"]) / B["step"])) + 1
    f = B["f_lo"] + np.arange(n) * B["step"]; rng = np.random.default_rng(3)
    M = rng.normal(0, 1, (230, n)); X = M + 8 + rng.normal(0, 1.5, (230, n))
    hit = rng.random(230) < 0.08; sel = np.abs(f - 433.93) < 0.012
    X[np.ix_(hit, sel)] += 19; M[np.ix_(hit, sel)] += 15
    dets = clf.classify(M, X, B["f_lo"], B["step"], None, "ism433")["detections"]
    assert len(dets) == 1 and abs(dets[0]["center"] - 433.93) < 0.02 and dets[0]["label"].startswith("433.92"), dets
    # pure noise stays empty
    assert clf.classify(M[~hit], X[~hit], B["f_lo"], B["step"], None, "ism433")["detections"] == []
