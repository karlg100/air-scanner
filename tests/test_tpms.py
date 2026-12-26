"""Tire pressure sensors too weak for rtl_433 (datamodes/tpms.py), on simulated packets. rtl_433 reads the same packets when they're strong."""
import sqlite3
import numpy as np
import pytest

import datasignals as S
import decoded
from datamodes import tpms
from receivers import rtl433

FS = 1.024e6; FC = 315.0
SAID = dict(model="PMV-107J", type="TPMS", id="00123456", battery_ok=1, counter=2, temperature_C=1.0)


def air(snr, offset=-20e3, seed=1, **k): return S.on_air(S.tire(FS, **k), FS, offset, snr, 20e3, 0.1, 0.1, seed)


def loud(x): return x * 100 / np.abs(x).max()


@pytest.mark.parametrize("snr", [50, 20, 8])
def test_strong_and_weak(snr):
    r = tpms.decode(air(snr), FS, FC); assert len(r) == 1 and {k: r[0][k] for k in SAID} == SAID
    assert snr > 40 or abs(r[0]["snr"] - snr - 3) < 2.5                  # said for one chip: 10 kHz
    assert abs(r[0]["t"] - 0.1) < 1e-3 and abs(r[0]["freq"] - 314.98) < 0.006 and "213 kPa (31 psi)" in r[0]["summary"]


def test_clocks_tones_and_states_differ():
    for s, chip in enumerate((99.7e-6, 100.4e-6, 101.4e-6)):
        x = air(9, offset=(s - 1) * 12e3 - 20e3, seed=s, sensor=0xABCDEF0 + s, chip=chip, flags=0x28 | s % 2, pressure=40 + 60 * s, temp=20 + 40 * s)
        r = tpms.decode(x, FS, FC); assert [d["id"] for d in r] == [f"{0xABCDEF0 + s:08x}"], (s, r)
        assert (r[0]["battery_ok"], r[0]["counter"], r[0]["failed"], r[0]["pressure_kPa"], r[0]["temperature_C"]) == (0, 1, ("OK", "FAIL")[s % 2], round(60 * s * 2.48, 1), 40 * s - 20)


def test_two_cars_and_a_packet_across_two_pieces(monkeypatch):
    monkeypatch.setattr(tpms, "PIECE_S", 0.107)                     # the first packet runs from 0.1 to 0.115 s
    x = np.concatenate([air(14), air(14, seed=2, sensor=0x7654321, offset=-30e3)]); r = tpms.decode(x, FS, FC)
    assert [d["id"] for d in r] == ["00123456", "07654321"] and abs(r[0]["t"] - 0.1) < 1e-3


def test_noise_carriers_and_damaged_packets_say_nothing():
    rng = np.random.default_rng(3); n = int(2 * FS); x = (rng.normal(size=n) + 1j * rng.normal(size=n)).astype(np.complex64)
    assert tpms.decode(x, FS, FC) == [] and tpms.decode(x + 3 * np.exp(-2j * np.pi * 33e3 / FS * np.arange(n)).astype(np.complex64), FS, FC) == []
    y = S.tire(FS); a, b = int(0.004 * FS), int(0.0045 * FS); y[a:b] = y[a:b].conj()             # five chips the wrong way round
    assert tpms.decode(S.on_air(y, FS, -20e3, 30, 20e3, 0.1, 0.1), FS, FC) == []
    assert tpms.decode(x[:100], FS, FC) == [] and tpms.decode(x[:0], FS, FC) == [] and tpms.decode(x, FS, 433.92) == []


@pytest.mark.skipif(not rtl433.available(), reason="needs rtl_433")
def test_next_to_rtl433(monkeypatch, tmp_path):
    monkeypatch.setattr(rtl433, "fast", lambda: False); chunks = lambda x: [(c, None) for c in np.array_split(loud(x), 7)]
    r = rtl433.decode_stream(chunks(air(45)), FS, FC); assert len(r) == 1 and {k: r[0][k] for k in SAID} == SAID          # the simulated packet is right
    assert rtl433.decode_stream(chunks(air(10)), FS, FC) == []                                                             # too weak for it
    monkeypatch.setattr(rtl433, "fast", lambda: True)
    assert len(rtl433.decode_stream(chunks(air(45)), FS, FC)) == 1                                                         # not twice
    r = rtl433.decode_stream(chunks(air(10)), FS, FC); assert len(r) == 1 and {k: r[0][k] for k in SAID} == SAID
    db = sqlite3.connect(tmp_path / "t.db"); rtl433.store(db, "rtl0", "ism315", r); e, = decoded.items(db, 0, 9e9)
    assert e["source"] == "weak signals" and 11 < e["snr"] < 15 and e["kind"] == "sensor" and e["title"] == "PMV-107J #00123456" and e["line"] == "tire 31 psi (213 kPa), 1.0 °C, battery ok" and e["fields"]["Pressure"] == "213.3 kPa"


def test_a_tire_reads_the_same_from_any_decoder():
    assert decoded.readings(dict(type="TPMS", pressure_PSI=32.0, temperature_C=20.0))[1] == "tire 32 psi (221 kPa), 20.0 °C"


OTHERS = [(S.toyota, -18e3, dict(model="Toyota", type="TPMS", id="f1234567", pressure_PSI=31.25, temperature_C=12.0)),
          (S.ford, 12e3, dict(model="Ford", type="TPMS", id="89abcdef", pressure_PSI=31.5, moving=1, learn=0)),
          (S.ford, 71e3, dict(model="Ford", type="TPMS", id="89abcdef", pressure_PSI=31.5, moving=1, learn=0))]


@pytest.mark.parametrize("make,offset,said", OTHERS)
def test_the_other_kinds(make, offset, said):
    k = dict(dev=25.1e3) if offset > 5e4 else {}                    # real Ford sensors differ this much
    for snr in (45, 10):
        r = tpms.decode(S.on_air(make(FS, **k), FS, offset, snr, 20e3, 0.1, 0.1, seed=4), FS, FC)
        assert len(r) == 1 and {f: r[0].get(f) for f in said} == said and abs(r[0]["freq"] - FC - offset / 1e6) < 0.006, (snr, r)
    assert ("moving" in r[0]["summary"]) == (make is S.ford) and ("temperature_C" in r[0]) == (make is S.toyota)


def test_ford_modes_and_a_heavy_truck():
    for flags, temp, psi, want in ((0x05, 20, 33.0, dict(moving=0, learn=0, temperature_C=20.0)), (0x0A, -5, 70.0, dict(learn=1, temperature_C=-5.0, pressure_PSI=6.0)),
                                   (0x66, None, 70.0, dict(moving=1, pressure_PSI=70.0))):         # bit 5 is the ninth of the pressure
        r = tpms.decode(S.on_air(S.ford(FS, flags=flags, temp=temp, psi=psi), FS, 12e3, 15, 20e3, 0.1, 0.1), FS, FC)
        assert len(r) == 1 and {k: r[0][k] for k in want} == want, r
    for flags in (0x56, 0xC6, 0x44, 0x47, 0x4E):                                                    # flags no sensor sends
        assert tpms.decode(S.on_air(S.ford(FS, flags=flags), FS, 12e3, 25, 20e3, 0.1, 0.1), FS, FC) == []


@pytest.mark.skipif(not rtl433.available(), reason="needs rtl_433")
@pytest.mark.parametrize("make,offset,said", OTHERS[:2])
def test_rtl433_reads_the_simulated_others(monkeypatch, make, offset, said):
    fs = 512e3; x = loud(S.on_air(make(fs), fs, offset, 45, 20e3, 0.1, 0.1)); monkeypatch.setattr(rtl433, "fast", lambda: False)
    r = rtl433.decode_stream([(x, None)], fs, FC); assert len(r) == 1 and {f: r[0].get(f) for f in said} == said
    monkeypatch.setattr(rtl433, "fast", lambda: True); assert len(rtl433.decode_stream([(x, None)], fs, FC)) == 1
