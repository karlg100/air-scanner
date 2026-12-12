import bands as BD


def test_every_band_has_a_grid_and_default_receiver():
    for name, b in BD.BANDS.items():
        assert b["f_hi"] > b["f_lo"]
        assert abs(b["freq"][1] - b["freq"][0] - BD.STEP) < 1e-9
        assert name in BD.DEFAULT_ASSIGN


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
    assert BD.read_assign({}) == BD.DEFAULT_ASSIGN
    assert BD.read_assign({"band_assign": '{"wifi": "sdr5"}'})["wifi"] == "sdr5"
