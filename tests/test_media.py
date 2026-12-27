"""Detections where stations carry sound or pictures get a media tag with the demodulator and a channel-snapped frequency."""
import numpy as np
import bands as BD, classify as clf, media as M


def test_lookup_snaps_to_each_services_grid():
    assert M.lookup(98.52, 0.18)["mhz"] == 98.5 and M.lookup(98.52, 0.18)["mode"] == "wfm"
    assert M.lookup(98.47, 0.18)["mhz"] == 98.5
    assert M.lookup(162.548, 0.02)["mhz"] == 162.55 and M.lookup(162.548, 0.02)["mode"] == "nfm"
    assert M.lookup(121.51, 0.01) == dict(type="audio", mode="am", decoder=None, mhz=121.5, label="Airband 121.500",
                                         what="Aircraft and towers (AM voice)", playable=True)
    fx = M.lookup(6.3405, 0.003)
    assert fx["decoder"] == "wefax" and fx["mode"] == "usb" and fx["mhz"] == 6.3386        # dial 1.9 kHz below
    assert M.lookup(145.8, 0.01)["decoder"] == "sstv" and M.lookup(137.9, 0.1)["mode"] == "iq"
    tv = M.lookup(195.1, 6); assert tv["type"] == "video" and not tv["playable"] and "10" in tv["label"]
    assert M.lookup(915.0, 0.1) is None and M.lookup(98.5, 3.0) is None                     # not a station / too wide


def test_classifier_tags_fm_stations():
    B = BD.BANDS["fm"]; step = B["step"]; n = int(round((B["f_hi"] - B["f_lo"]) / step)) + 1
    f = B["f_lo"] + np.arange(n) * step
    rng = np.random.default_rng(0)
    M_ = rng.normal(-60, 1, (20, n)); X = M_ + 4 + rng.normal(0, 1, (20, n))
    for st in (94.5, 98.5, 101.7):
        sel = np.abs(f - st) < 0.09
        M_[:, sel] += 30; X[:, sel] += 30
    r = clf.classify(M_, X, B["f_lo"], step, None, "fm")
    tagged = sorted(d["media"]["mhz"] for d in r["detections"] if d.get("media"))
    assert tagged == [94.5, 98.5, 101.7], r["detections"]
    assert all(d["media"]["mode"] == "wfm" for d in r["detections"] if d.get("media"))


def test_catalogue_covers_sound_pictures_and_video():
    cat = M.catalogue()
    kinds = {c["type"] for c in cat}
    assert kinds == {"audio", "pictures", "video"} and all("{" not in c["label"] for c in cat)
    assert any(c["decoder"] == "wefax" and abs(c["lo"] - 6.3386) < 1e-6 for c in cat)


def test_a_thin_line_at_5_8_ghz_is_not_called_video():
    thin = [dict(kind=k, lo=5864.766, hi=5865.234, center=5865.0, label="?") for k in ("cw", "unknown_burst")]
    wide = dict(kind="unknown_burst", lo=5861.0, hi=5869.0, center=5865.0, label="?")
    M.tag(thin + [wide])
    assert not any("media" in d for d in thin) and wide["media"]["type"] == "video"
