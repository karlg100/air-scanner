"""Demodulating captured bursts: known bits out of synthetic OOK (PWM, Manchester) and 2-FSK signals, and out of a real
Acurite sensor recording (bit-for-bit what rtl_433's own PWM slicer gives), plus the raw-sample export."""
import os, json, base64, shutil
import numpy as np
import pytest

import iqanalyse, iqdemod

HERE = os.path.dirname(os.path.abspath(__file__))
ACURITE = os.path.join(HERE, "data", "acurite_00275rm_ext.cu8")
FS = 1.024e6


def bits(h): return "".join(f"{int(c, 16):04b}" for c in h)


def ook_pwm(b, short=200e-6, long=600e-6, period=800e-6):
    return np.concatenate([np.r_[np.ones(int((short if c == "1" else long) * FS)), np.zeros(int((period - (short if c == "1" else long)) * FS))] for c in b])


def manchester(b, unit=250e-6):
    return np.repeat(np.array([float(c) for c in "".join("01" if c == "1" else "10" for c in b)]), int(unit * FS))


def fsk(b, baud=50e3, dev=25e3):
    sym = np.repeat(np.array([1.0 if c == "1" else -1.0 for c in b]), int(FS / baud))
    return np.exp(1j * 2 * np.pi * np.cumsum(sym * dev) / FS)


def store(d, sid, sig, fc, off, lo, hi, fs=FS, noise=3, seed=1):
    rng = np.random.default_rng(seed); n = len(sig)
    x = np.asarray(sig, np.complex64) * np.exp(2j * np.pi * off * np.arange(n) / fs) * 40 + (rng.normal(size=n) + 1j * rng.normal(size=n)) * noise
    caps = [dict(x=np.round(x.real) + 1j * np.round(x.imag), ts=1.7e9)]
    iqanalyse.write_sigmf(os.path.join(d, sid), caps, fs, fc, dict(lo=lo, hi=hi))
    res = iqanalyse.analyse(caps, fs, fc, lo, hi)
    json.dump({k: v for k, v in res.items() if not k.startswith("img")}, open(os.path.join(d, sid + ".json"), "w"), default=str)


def test_ook_pwm_remote(tmp_path):
    want = bits("a53c0f"); gap = np.zeros(int(8e-3 * FS))
    store(tmp_path, "20260101-000001", np.concatenate([gap[:2000], ook_pwm(want), gap, ook_pwm(want), gap, ook_pwm(want), gap[:3000]]),
          433.92, 60e3, 433.95, 434.0)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000001"))
    assert r["mode"] == "ook" and r["coding"] == "PWM" and abs(r["symbol_rate_kbaud"] - 1.25) < 0.05
    assert [(p["bits"], p["repeats"]) for p in r["packets"]] == [(want, 3)] and r["packets"][0]["hex"] == "a53c0f"


def test_manchester(tmp_path):
    want = bits("ffd2b7")
    store(tmp_path, "20260101-000003", np.concatenate([np.zeros(4000), manchester(want), np.zeros(9000), manchester(want), np.zeros(4000)]),
          915.0, 30e3, 915.01, 915.05)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000003"))
    assert r["coding"] == "NRZ" and "Manchester" in r["coding_note"] and abs(r["symbol_rate_kbaud"] - 4.0) < 0.1
    assert r["packets"][0]["repeats"] == 2 and r["packets"][0]["manchester"]["hex"] == "ffd2b7"


def test_2fsk_preamble_and_sync(tmp_path):
    want = bits("aaaaaaaa2dd4c0ffee42")
    store(tmp_path, "20260101-000002", np.concatenate([np.zeros(3000, np.complex64), fsk(want), np.zeros(3000, np.complex64)]),
          868.0, -100e3, 867.85, 867.95)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000002"))
    assert r["mode"] == "fsk" and r["levels"] == 2 and abs(r["symbol_rate_kbaud"] - 50) < 2.5 and abs(r["deviation_khz"] - 25) < 5
    assert r["hex"] == "aaaaaaaa2dd4c0ffee42" and r["preamble"]["at_bit"] == 0 and r["sync_after_preamble"].startswith(bits("2dd4"))


def test_noise_only_says_so(tmp_path):
    store(tmp_path, "20260101-000005", np.zeros(20000), 433.92, 0, 433.9, 433.94)
    S = iqdemod.load(str(tmp_path), "20260101-000005")
    r = iqdemod.demodulate(S, cap=0)
    assert r["mode"] == "none" and "noise" in r["note"]


@pytest.mark.skipif(not os.path.exists(ACURITE), reason="needs the rtl_433_tests Acurite recording (CI downloads it)")
def test_real_acurite_sensor(tmp_path):
    b = np.fromfile(ACURITE, np.uint8).astype(np.float32) - 127.5
    caps = [dict(x=(b[0::2] + 1j * b[1::2]).astype(np.complex64), ts=1.7e9)]
    iqanalyse.write_sigmf(str(tmp_path / "20260101-000004"), caps, 250e3, 433.92, dict(lo=433.80, hi=434.04))
    res = iqanalyse.analyse(caps, 250e3, 433.92, 433.80, 434.04)
    json.dump({k: v for k, v in res.items() if not k.startswith("img")}, open(tmp_path / "20260101-000004.json", "w"), default=str)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000004"))
    # rtl_433 -X "m=OOK_PWM,s=225,l=415,..." on this file: three rows of {88}fff3224ab70fda3fffffb8
    assert r["coding"] == "PWM" and [(p["n_bits"], p["hex"], p["repeats"]) for p in r["packets"]] == [(88, "fff3224ab70fda3fffffb8", 3)]
    if os.environ.get("AIRSCAN_RTL433") or shutil.which("rtl_433"):
        assert any(d.get("model") == "Acurite-00275rm" and d.get("id") == 3253 for d in r["rtl_433"])


def test_samples_export(tmp_path):
    want = bits("aaaa2dd4")
    store(tmp_path, "20260101-000006", np.concatenate([np.zeros(2000, np.complex64), fsk(want), np.zeros(2000, np.complex64)]),
          868.0, -100e3, 867.85, 867.95)
    S = iqdemod.load(str(tmp_path), "20260101-000006")
    p = iqdemod.samples(S, fmt="pairs", max_samples=50)
    assert p["samples"] == 50 and len(p["iq"]) == 50 and p["fs_hz"] <= FS and p["bandwidth_khz"] >= 50 and abs(p["center_mhz"] - 867.9) < 0.01
    assert max(abs(v) for pair in p["iq"] for v in pair) == 127
    b64 = iqdemod.samples(S, fmt="base64", channelised=False)
    raw = np.frombuffer(base64.b64decode(b64["data"]), np.int8)
    assert b64["decimation"] == 1 and b64["fs_hz"] == FS and len(raw) == 2 * b64["samples"]
    with pytest.raises(iqdemod.DemodError): iqdemod.load(str(tmp_path), "../etc/passwd")
    with pytest.raises(iqdemod.DemodError): iqdemod.demodulate(S, group=7)
    with pytest.raises(iqdemod.DemodError): iqdemod.demodulate(S, center_mhz=900.0)


def test_noisy_signals_still_decode(tmp_path):
    # noise 20 against amplitude 40: about 3 dB SNR per raw sample; filtering to the signal's width gains the rest
    gap = np.zeros(int(8e-3 * FS)); w1 = bits("a53c0f"); w2 = bits("aaaaaaaa2dd4c0ffee42")
    store(tmp_path, "20260101-000007", np.concatenate([gap[:2000], ook_pwm(w1), gap, ook_pwm(w1), gap[:3000]]), 433.92, 60e3, 433.95, 434.0, noise=20, seed=20)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000007"))
    assert r["mode"] == "ook" and r["packets"][0]["hex"] == "a53c0f"
    store(tmp_path, "20260101-000008", np.concatenate([np.zeros(3000, np.complex64), fsk(w2), np.zeros(3000, np.complex64)]),
          868.0, -100e3, 867.85, 867.95, noise=20, seed=201)
    f = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000008"))
    assert f["mode"] == "fsk" and f["hex"] == "aaaaaaaa2dd4c0ffee42"


def gfsk(b, baud=50e3, dev=25e3, bt=0.5):
    sps = int(FS / baud); sym = np.repeat(np.array([1.0 if c == "1" else -1.0 for c in b]), sps)
    t = np.arange(-2 * sps, 2 * sps + 1) / sps; g = np.exp(-(2 * np.pi ** 2 * bt ** 2) * t ** 2 / np.log(2)); g /= g.sum()
    return np.exp(1j * 2 * np.pi * np.cumsum(np.convolve(sym, g, "same") * dev) / FS)


def fsk4(sy, baud=25e3, dev=30e3):
    lv = {"0": -3, "1": -1, "2": 1, "3": 3}
    f = np.repeat(np.array([lv[c] for c in sy], float) * dev / 3, int(FS / baud))
    return np.exp(1j * 2 * np.pi * np.cumsum(f) / FS)


def test_gaussian_fsk_is_two_level_and_real_4fsk_is_four(tmp_path):
    w = bits("aaaaaaaa2dd4c0ffee42")
    store(tmp_path, "20260101-000009", np.concatenate([np.zeros(3000, np.complex64), gfsk(w), np.zeros(3000, np.complex64)]),
          868.0, -100e3, 867.85, 867.95)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000009"))
    assert r["levels"] == 2 and r["hex"] == "aaaaaaaa2dd4c0ffee42"
    sy = "0123" * 4 + "3102201330211230"
    store(tmp_path, "20260101-000010", np.concatenate([np.zeros(3000, np.complex64), fsk4(sy), np.zeros(3000, np.complex64)]),
          868.0, -100e3, 867.85, 867.95)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000010"))
    assert r["levels"] == 4 and sy in r["symbols"] and abs(r["symbol_rate_kbaud"] - 25) < 1.5


def dqpsk(b, baud, fs, pi4=True, beta=0.4):
    """Two bits per phase step (00, 01, 11, 10 = 45, 135, 225, 315 degrees, or 0, 90, 180, 270), root raised cosine pulses."""
    k = np.array([("00", "01", "11", "10").index(b[i:i + 2]) for i in range(0, len(b), 2)])
    s = np.exp(1j * np.cumsum(np.concatenate([[0], k * np.pi / 2 + (np.pi / 4 if pi4 else 0)])))
    n = int(len(s) * fs / baud) + 400; x = np.zeros(n, complex); f = np.abs(np.fft.fftfreq(n, 1 / fs)) / baud
    at = 200 + np.arange(len(s)) * fs / baud
    X = sum(v * np.exp(-2j * np.pi * np.fft.fftfreq(n) * t) for v, t in zip(s, at))
    x = np.fft.ifft(X * np.cos(np.pi / 2 * np.clip((f - (1 - beta) / 2) / beta, 0, 1))); return x / np.abs(x).max()


@pytest.mark.parametrize("pi4,baud,off", [(True, 1.5e6, 1.35e6), (False, 1e6, -0.8e6)])
def test_dqpsk_bits_rate_and_carrier(tmp_path, pi4, baud, off):
    """Bursts like a wireless speaker's: an alternating preamble (which also has a line at half the rate), then data."""
    fs = 20e6; want = "0011" * 15 + "".join(np.random.default_rng(5).choice(["0", "1"], 220)); gap = np.zeros(3000, complex); one = dqpsk(want, baud, fs, pi4)
    store(tmp_path, "20260101-000009", np.concatenate([gap, one, gap, one, gap]), 5731.0, off, 5731 + off / 1e6 - 1.5, 5731 + off / 1e6 + 1.5, fs=fs, noise=2)
    r = iqdemod.demodulate(iqdemod.load(str(tmp_path), "20260101-000009"), cap=0)
    assert r["mode"] == "dqpsk" and abs(r["symbol_rate_kbaud"] - baud / 1e3) < 5 and ("pi/4" in r["coding_note"]) == pi4
    assert all(want[4:-4] in p["bits"] for p in r["packets"]) and sum(p["repeats"] for p in r["packets"]) == 2
    assert all(abs(p["center_mhz"] - 5731 - off / 1e6) < 0.01 for p in r["packets"])


def test_long_dqpsk_bursts_that_differ_late_are_not_repeats(monkeypatch):
    import pskdemod
    head = "01" * 1100; burst = lambda bits, off=0.0: dict(rate=1.5e6, offset_hz=off, pi4=True, bits=bits, spread=5.0, start=0, n=30000, cut=False)
    monkeypatch.setattr(pskdemod, "read", lambda *a: [burst(head + "00"), burst(head + "11"), burst(head + "00", 900.0)])
    r = iqdemod._dqpsk(None, 20e6, 3e6, 5731.0, 0.0)
    assert [p["repeats"] for p in r["packets"]] == [2, 1]


def test_nothing_else_passes_for_dqpsk():
    import pskdemod
    rng = np.random.default_rng(7); fs = 4e6; n = 24000
    noise = lambda k: (rng.normal(size=n) + 1j * rng.normal(size=n)) * k
    data = rng.choice(["0", "1"], 600); sym = np.repeat(np.where(data == "1", 1.0, -1.0), 40)
    msk = np.exp(2j * np.pi * np.cumsum(sym * 25e3) / fs); ook = np.repeat((data == "1").astype(float), 40); bpsk = sym * (1 + 0j)
    f4 = np.exp(2j * np.pi * np.cumsum(np.repeat(rng.choice([-3, -1, 1, 3], 600), 40) * 20e3) / fs)
    for name, x, bw in (("noise", noise(1), 1e6), ("OFDM-like", noise(1) * np.r_[np.zeros(4000), np.ones(16000), np.zeros(4000)], 2e6), ("MSK", msk, 400e3),
                        ("4-FSK", f4, 400e3), ("OOK", ook, 400e3), ("BPSK", bpsk, 400e3)):
        assert pskdemod.read(np.asarray(x + noise(0.01)), fs, bw) is None, name
