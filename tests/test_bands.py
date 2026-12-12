import bands as BD


def test_every_band_has_a_grid():
    for name, b in BD.BANDS.items():
        assert b["f_hi"] > b["f_lo"]
        assert abs(b["freq"][1] - b["freq"][0] - b["step"]) < 1e-9
        assert b["freq"][-1] >= b["f_hi"] - b["step"] / 2
    for name in ("wifi", "wifi5", "dect", "n41"):                 # the ESP-SDR bands keep the 0.3125 MHz grid
        assert BD.BANDS[name]["step"] == BD.STEP and name in BD.DEFAULT_ASSIGN


def test_region_codes_are_unique():
    codes = [c for b in BD.BANDS.values() for c in b["regions"]]
    assert len(codes) == len(set(codes))
    assert not set(codes) & set(range(1, 14)) and 900 not in codes    # 2.4 GHz channel numbers and the focus code


def test_support_matches_receiver_ranges():
    assert BD.support("sdr24", "wifi") == "yes"
    assert BD.support("sdr24", "wifi5") == "no"
    assert BD.support("sdr5", "wifi5") == "yes"
    assert BD.support("sdr5", "dect") == "no"
    assert BD.support("sdr5", "n41") == "partial"


def test_plans_tune_inside_the_receivers_range():
    for dev, R in BD.RECEIVERS.items():
        for band in BD.BANDS:
            if BD.support(dev, band) == "no":
                continue
            p = BD.plan(dev, band)
            for lo in p["los"]:
                assert any(a <= lo <= b for a, b in R["rx"]), (dev, band, lo)


def test_c5_5ghz_plan_is_19_tunings_40mhz_apart():
    los = BD.plan("sdr5", "wifi5")["los"]
    assert len(los) == 19 and all(b - a == 40 for a, b in zip(los, los[1:]))


def test_read_assign_falls_back_to_defaults():
    a = BD.read_assign({})
    assert {k: v for k, v in a.items() if v} == BD.DEFAULT_ASSIGN
    assert a["ism433"] is None                                      # no built-in receiver hears the sub-GHz bands
    assert BD.read_assign({"band_assign": '{"wifi": "sdr5"}'})["wifi"] == "sdr5"


def test_receivers_from_plugins_are_loaded_and_dropped():
    meta = {"rx_caps": '{"rtl0": {"name": "RTL-SDR", "chip": "RTL2832U", "bw_max": 1.92, "rx": [[24, 1766]], "rates": {"2400000": 2400000.0}, "driver": "rtlsdr"}}'}
    BD.load_receivers(meta)
    try:
        assert BD.support("rtl0", "ism915") == "yes" and BD.support("rtl0", "wifi") == "no"
        p = BD.plan("rtl0", "ism915")
        assert len(p["los"]) >= 15 and all(902 <= lo <= 928 for lo in p["los"])
        steps = [b - a for a, b in zip(p["los"], p["los"][1:])]
        assert max(steps) <= 1.92 * 0.85 + 1e-6                     # tunings overlap enough to stitch
        assert BD.meta_keys("rtl0") == ("rx:rtl0", "rx_cfg:rtl0") and BD.meta_keys("sdr5") == ("sdr5", "sdr5_cfg")
        assert BD.focus_owner(433.8, 434.0, {}) == "rtl0"
        assert BD.focus_owner(2430, 2440, {}) == "sdr24"
    finally:
        BD.load_receivers({})
    assert "rtl0" not in BD.RECEIVERS
