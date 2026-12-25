"""The plugin framework without hardware: the registry, the simulated receiver, host-side spectra, the generic classifier,
and plugin hooks (a drop-in plugin adding a band, a classifier and a decoder)."""
import os, sys, textwrap
import numpy as np
import pytest

import bands as BD
import classify as clf
from receivers import hostdsp
from receivers.base import Caps, generic_plan, fft_bins


def test_registry_loads_builtin_drivers():
    import receivers
    receivers.load(force=True)
    assert {"esp_sdr", "rtlsdr", "sim"} <= set(receivers.DRIVERS)
    assert not [x for x in receivers.LOADED if x[2]], receivers.LOADED


def test_host_spectrum_puts_a_tone_in_the_right_bin():
    fs, fc, n = 2.4e6, 433.9, 65536
    t = np.arange(n) / fs
    x = (np.exp(2j * np.pi * 0.25e6 * t) + 0.01 * (np.random.randn(n) + 1j * np.random.randn(n))).astype(np.complex64)
    ax, m, mx, nff = hostdsp.spectrum_from_iq([x], fs, fc, 1024)
    assert abs(ax[np.argmax(m)] - (fc + 0.25)) < 2 * fs / 1e6 / 1024
    assert nff == n // 1024 and (mx >= m - 1e-3).all()
    assert fft_bins(2.4e6, 0.005) == 512


def test_generic_plan_overlaps_and_stays_in_range():
    caps = Caps(ranges=[(24, 1766)], rates={1: 2.4e6}, bw_max=1.92)
    p = generic_plan(caps, BD.BANDS["ism915"])
    assert p["los"][0] - 0.82 <= 902 and p["los"][-1] + 0.82 >= 928
    stitched = hostdsp.stitch(BD.BANDS["ism915"]["freq"], p, {lo: (np.linspace(lo - 0.96, lo + 0.96, 64), np.full(64, lo)) for lo in p["los"]})
    assert np.isfinite(stitched).all()


def test_generic_plan_keeps_los_off_expected_signals():
    caps = Caps(ranges=[(24, 1766)], rates={1: 2.4e6}, bw_max=1.92)
    for name in ("adsb", "ism433", "ism868", "ism915"):
        B = BD.BANDS[name]; p = generic_plan(caps, B)
        centres = [(k[0] + k[1]) / 2 for k in B["known"]]
        assert min(abs(l - c) for l in p["los"] for c in centres) >= 0.03, (name, p["los"])
        assert p["los"][0] - 0.82 <= B["f_lo"] + 1e-6 and p["los"][-1] + 0.82 >= B["f_hi"] - 1e-6, (name, p["los"])


def test_sim_receiver_sweeps_and_captures(monkeypatch):
    monkeypatch.setenv("AIRSCAN_SIM", "1")
    from receivers.sim import SimDriver
    d = SimDriver(); c = d.discover()[0]
    assert c.state == "ready"
    rx = d.open(c, {"gain": 30})
    ax, m, mx, n = rx.spectrum(1089.6, 50, bw=2.0, res=0.01)        # not on the LO: its DC bin is notched out
    assert abs(ax[np.argmax(mx)] - 1090.0) < 0.02 and ax.min() >= 1088.6 - 1e-6
    x, fs, raw = rx.capture_iq(433.9, 1, 4096)
    assert len(x) == 4096 and fs == 2.4e6 and raw.shape == (4096, 2)


def test_generic_classifier_finds_and_labels_signals():
    B = BD.BANDS["ism433"]; f = B["freq"]; rng = np.random.default_rng(1)
    M = 40 + rng.normal(0, 0.5, (30, len(f))); X = M + 3
    on = rng.random(30) < 0.4                                    # a 433.92 MHz remote, bursty
    X[np.ix_(on, np.abs(f - 433.92) <= 0.02)] += 30
    k = np.abs(f - 434.5) <= 0.003                               # a steady carrier
    M[:, k] += 20; X[:, k] += 20
    r = clf.classify(M, X, B["f_lo"], B["step"], np.arange(30.0), "ism433")
    labels = {d["label"]: d for d in r["detections"]}
    assert "433.92 MHz device (OOK/FSK remote or sensor)" in labels
    assert "Continuous narrowband carrier" in labels
    assert 0.2 < labels["433.92 MHz device (OOK/FSK remote or sensor)"]["duty"] < 0.6


def test_drop_in_plugin_adds_band_classifier_and_decoder(tmp_path, monkeypatch):
    (tmp_path / "pager.py").write_text(textwrap.dedent('''
        def register(api):
            api.add_band("pager", label="Pagers (test)", f_lo=929.0, f_hi=932.0, step=0.0125, regions={7929: ("Pagers", 929.0, 932.0)})
            api.add_classifier("pager", lambda M, X, f, ts: [dict(label="POCSAG pager", lo=929.6, hi=929.7, confidence="likely")])
            api.add_decoder("band", lambda x, fs, fc, raw: {"pocsag": []})
    '''))
    import receivers
    monkeypatch.setenv("AIRSCAN_PLUGIN_DIR", str(tmp_path))
    receivers.CLASSIFIERS.clear(); receivers.DECODERS.clear()
    receivers.load(force=True)
    try:
        assert "pager" in BD.BANDS and ("file", str(tmp_path / "pager.py"), None) in receivers.LOADED
        B = BD.BANDS["pager"]; M = np.full((5, len(B["freq"])), 40.0)
        r = clf.classify(M, M + 1, B["f_lo"], B["step"], np.arange(5.0), "pager")
        assert any(d["label"] == "POCSAG pager" for d in r["detections"])
        import rawjobs
        res = rawjobs.analyse("band", 930.0, np.zeros(4096, np.complex64), None, 2.4e6, "pager")
        assert "pocsag" in res
    finally:
        BD.BANDS.pop("pager", None); BD.BAND_ORDER.remove("pager")
        receivers.CLASSIFIERS.clear(); receivers.DECODERS.clear()


def test_a_slower_capture_is_longer_but_still_covers_the_range():
    from types import SimpleNamespace
    from receivers import base
    rx = SimpleNamespace(caps=SimpleNamespace(rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}, bw_max=48, bw_min=11))
    plan = lambda *a: base.Receiver.slow_plan(rx, *a)
    assert plan(5728.2, 5734.3, 8) == (5731.0, 4, 8e6, 11)
    assert plan(5728.2, 5734.3, 4)[2] == 8e6                       # 4 MS/s would cut the range off
    assert plan(5729.2, 5732.8, 4)[2] == 4e6 and plan(5700, 5760, 8)[2] == 80e6
