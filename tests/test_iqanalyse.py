import json
import numpy as np
import iqanalyse as A

RNG = np.random.default_rng(1)


def noise(n, a=2.0):
    return (RNG.normal(size=n) + 1j * RNG.normal(size=n)) * a


def gfsk_and_chirp_caps(fs=4e6, n=16380, k=4):
    caps = []
    for _ in range(k):
        x = noise(n)
        bits = RNG.integers(0, 2, 600) * 2 - 1
        sym = np.repeat(bits, int(fs / 1e6))[:2400]
        x[3000:5400] += 40 * np.exp(1j * 2 * np.pi * np.cumsum(250e3 * sym + 0.5e6) / fs)
        t = np.arange(4000) / fs
        x[8000:12000] += 30 * np.exp(1j * 2 * np.pi * (-400e3 * t + 0.5 * 800e3 / 1e-3 * t ** 2))
        caps.append(dict(x=x.astype(np.complex64), ts=0))
    return caps


def test_gfsk_is_named_bluetooth_and_chirp_found():
    r = A.analyse(gfsk_and_chirp_caps(), 4e6, 2440.0, 2438.5, 2441.5)
    labels = [g["label"] for g in r["groups"]]
    assert any(l.startswith("Bluetooth") for l in labels), labels
    assert any(l.startswith("chirp") for l in labels), labels
    bt = next(g for g in r["groups"] if g["label"].startswith("Bluetooth"))
    assert abs(bt["dur_us"][1] - 600) < 10


def test_ofdm_cyclic_prefix_is_named_wifi():
    fs, n, caps = 20e6, 16380, []
    for _ in range(3):
        x = noise(n)
        syms = []
        for _s in range(40):
            X = np.zeros(64, complex)
            idx = np.r_[1:27, 38:64]
            X[idx] = (RNG.integers(0, 2, 52) * 2 - 1) + 1j * (RNG.integers(0, 2, 52) * 2 - 1)
            t = np.fft.ifft(X) * 20
            syms.append(np.r_[t[-16:], t])
        sig = np.concatenate(syms)
        x[2000:2000 + len(sig)] += sig * 10
        caps.append(dict(x=x.astype(np.complex64), ts=0))
    r = A.analyse(caps, fs, 2437.0, 2427, 2447)
    assert r["verdict"]["label"].startswith("Wi-Fi OFDM"), r["verdict"]


def test_quiet_capture_has_no_bursts():
    caps = [dict(x=noise(16380).astype(np.complex64), ts=0) for _ in range(3)]
    r = A.analyse(caps, 20e6, 2440.0, 2439, 2441)
    assert r["bursts_measured"] == 0


def test_sigmf_roundtrip(tmp_path):
    caps = gfsk_and_chirp_caps(k=2)
    base = str(tmp_path / "s")
    n = A.write_sigmf(base, caps, 4e6, 2440.0, dict(lo=2438.5, hi=2441.5, gain=65, bw=12))
    meta = json.load(open(base + ".sigmf-meta"))
    raw = np.fromfile(base + ".sigmf-data", np.int8)
    assert meta["global"]["core:datatype"] == "ci8" and len(meta["captures"]) == 2
    assert raw.size == 2 * n == 2 * sum(len(c["x"]) for c in caps)
    assert meta["captures"][1]["core:sample_start"] == len(caps[0]["x"])
