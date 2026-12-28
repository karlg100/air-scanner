"""Fixed-code remotes and doorbells (PT2262, EV1527 and clones) at the speeds rtl_433's own decoder doesn't know.

The timings of the 192 us case are those measured from a real doorbell on 433.96 MHz (192 / 576 us, 5.92 ms between repeats). The
codes are made up."""
import numpy as np
import pytest

import iqdemod
from receivers import rtl433

FS = 250e3
need_rtl433 = pytest.mark.skipif(not rtl433.available(), reason="needs rtl_433")


def on_air(code=0xA5C396, t=192, repeats=20, amp=60, noise=6, off=39e3, bits=24, change=False):
    """A press as I/Q: long pulse = 1, a short sync pulse at the end, 31 T of silence, repeated."""
    n = lambda us: int(round(us * FS / 1e6)); parts = [np.zeros(int(FS * 0.2))]
    for r in range(repeats):
        c = (code + r * 0x1234) & 0xFFFFFF if change else code
        for b in format(c, f"0{bits}b"): parts += [np.ones(n(3 * t if b == "1" else t)), np.zeros(n(t if b == "1" else 3 * t))]
        parts += [np.ones(n(t)), np.zeros(n(31 * t))]
    a = np.concatenate([*parts, np.zeros(int(FS * 0.5))]); rng = np.random.default_rng(2)
    x = amp * a * np.exp(2j * np.pi * off * np.arange(len(a)) / FS)
    return (x + rng.normal(0, noise, len(a)) + 1j * rng.normal(0, noise, len(a))).astype(np.complex64)


def read(x, flex=rtl433.FIXED): return rtl433.decode_stream([(x, None)], FS, 433.92, flex=flex)


@need_rtl433
@pytest.mark.parametrize("t", [140, 160, 184, 192, 208, 235, 270, 300, 350, 390, 464])
def test_a_press_is_read_once_at_any_speed(t):
    d = [x for x in read(on_air(t=t)) if x["model"] == "Generic-Remote"]      # at 300 us rtl_433 names another remote as well
    assert {(x["id"], x["cmd"]) for x in d} == {(0xA5C3, 0x96)}, d
    assert abs(d[0]["freq_mhz"] - 433.959) < 0.01 and "rows" not in d[0]
    assert t > 400 or len(d) == 1                       # rtl_433's own decoder reports every repeat


@need_rtl433
def test_what_was_missing():
    assert read(on_air(), flex=()) == []


@need_rtl433
@pytest.mark.parametrize("x", [dict(repeats=2), dict(change=True), dict(bits=23, code=0x25C396), dict(bits=32), dict(code=0), dict(code=0xFFFFFF)])
def test_lookalikes_are_left_out(x): assert read(on_air(**x)) == []


@need_rtl433
def test_noise_decodes_nothing(): assert read(on_air(amp=0, repeats=200, noise=12)) == []


@need_rtl433
def test_a_clipped_press_right_beside_the_antenna(): assert {x["id"] for x in read(on_air(amp=400))} == {0xA5C3}


@need_rtl433
def test_a_capture_names_it_too():
    assert [x["model"] for x in iqdemod._rtl433(on_air(), FS, 433.92)] == ["Generic-Remote"]


def test_same_fields_as_rtl433s_own_decoder():
    row = dict(len=25, data=f"{(~0xA5C396 & 0xFFFFFF) << 4 | 8:07x}"); one = dict(model="airscan-fixed-350", rows=[row], rssi=-1.0, ts=5)
    want = dict(model="Generic-Remote", id=0xA5C3, cmd=0x96, tristate="XXZZ1001XZZX", rssi=-1.0, ts=5)
    assert rtl433.plain([one] * 3) == [want] and rtl433.plain([dict(one, rows=[row] * 3), dict(one, model="airscan-fixed-270")]) == [want]
    assert rtl433.plain([one, one, dict(one, model="airscan-fixed-270"), dict(model="Acurite", id=1)]) == [dict(model="Acurite", id=1)]
    own = dict(model="Generic-Remote", id=0xA5C3, cmd=0x96); assert rtl433.plain([one] * 3 + [own]) == [own]


def test_only_where_such_remotes_are(monkeypatch):
    got = {}; monkeypatch.setattr(rtl433, "decode_stream", lambda chunks, fs, fc, timeout=15, flex=(): got.update({fc: list(flex)}) or [])
    class Rx:
        class caps: rates = {1: 250e3, 2: 1.024e6}
        def tune(self, f): return f
        def stream(self, *a): return []
    for b in ("ism433", "ism315", "ism868"): rtl433.listen(Rx(), b, 1)
    assert got == {433.92: rtl433.FIXED, 315.0: rtl433.FIXED, 868.3: []}


def test_a_learned_classifier_called_fixed_something_is_left_alone():
    d = dict(model="fixed-doorbell", rows=[dict(len=25, data="5a3c698")]); assert rtl433.plain([d]) == [d]
