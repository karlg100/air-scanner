"""ACARS: text messages of airliners, from an AM channel in noise."""
import numpy as np
from datamodes import acars

FS = 2.4e6
UP = b"2.N628TS\x15B9A\x02/KDEN.TI2/024KDEN\x03"
DOWN = b"2.N123DL\x15H14\x02M12ADL0482POSN39338W104404,DEN\r\nFL350\x03"


def air(items, seconds, snr_db, fc, seed=1):
    """[(block, MHz, at s)] on the air. snr_db: carrier over the noise in the channel's 9 kHz."""
    rng = np.random.default_rng(seed); n = int(seconds * FS); x = (rng.normal(size=n) + 1j * rng.normal(size=n)) / 2 ** .5
    amp = 10 ** (snr_db / 20) * (acars.BW / FS) ** .5
    for b, f, at in items:
        a = acars.modulate(b, FS); i = int(at * FS); t = np.arange(len(a)) / FS
        x[i:i + len(a)] += amp * (1 + .8 * a) * np.exp(2j * np.pi * ((f - fc) * 1e6 + 300) * t)
    return (x * 20).astype(np.complex64)


def test_messages_on_two_channels():
    got = acars.decode(air([(UP, 131.55, 0.1), (DOWN, 130.025, 0.25)], 1.0, 20, 130.6), FS, 130.6)
    u, d = next(m for m in got if m["freq"] == 131.55), next(m for m in got if m["freq"] == 130.025)
    assert len(got) == 2 and u["id"] == "N628TS" and u["direction"] == "to the aircraft" and u["kind_of"] == "airport information request" and u["text"] == "/KDEN.TI2/024KDEN"
    assert d["flight"] == "DL482" and abs(d["lat"] - 39.5633) < 1e-3 and abs(d["lon"] + 104.6733) < 1e-3 and d["text"].endswith("\nFL350")
    assert d["summary"].startswith("flight DL482 (N123DL), from the aircraft: flight computer: POS")


def test_repair_and_noise():
    a = acars.modulate(DOWN, 24e3)
    b = bytearray(DOWN); par = lambda c: c | (0 if bin(c).count("1") % 2 else 128)
    b = bytes(par(c) for c in b); c = acars._crc(b); whole = b + bytes([c & 255, c >> 8]); bad = bytearray(whole); bad[20] ^= 4; bad[30] ^= 64
    assert acars._repair(bytes(bad), len(b)) == whole
    bad[25] ^= 1; assert acars._repair(bytes(bad), len(b)) is None
    assert [m["id"] for _, m in acars.from_audio(a, 24e3)] == ["N123DL"] == [m["id"] for _, m in acars.from_audio(-a, 24e3)]
    assert acars.from_audio(np.random.default_rng(3).normal(size=48000), 24e3) == []
    assert acars._crc(b"123456789") == 0x2189         # CRC-16/KERMIT's published check value


def test_has_its_own_schedule():
    from receivers import datarx, rtlsdr
    fn = next(f for b, n, f in datarx.LISTENERS if n == "ACARS"); keys = {s["key"]: s.get("default") for s in rtlsdr.RtlSdrDriver().settings(None)}
    assert fn.schedule == ("acars_s", "acars_every_s") and 0 < keys["acars_s"] < keys["acars_every_s"] / 5


def test_every_channel_gets_its_turn():
    from receivers import datarx
    reach = lambda fc: {f for f in acars.CHANNELS if abs(f - fc) * 1e6 < FS / 2 * 0.98 - acars.BW / 2}
    assert set().union(*map(reach, datarx.ACARS)) == set(acars.CHANNELS)
    assert all(abs(f - fc) > 0.01 for fc in datarx.ACARS for f in acars.CHANNELS)
    got = acars.decode(air([(UP, 136.85, 0.1)], 0.6, 20, 136.72), FS, 136.72)
    assert [(m["id"], m["freq"]) for m in got] == [("N628TS", 136.85)]
