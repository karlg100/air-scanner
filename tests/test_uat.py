"""UAT (978 MHz): messages really received near San Francisco (dump978's published samples), put back on the air in noise."""
import numpy as np
import aircraft, uat
from receivers import adsb, uat978

FS = 2.4e6
PLANE = [bytes.fromhex(h) for h in ("08a66ef1353e2d525fd4050911882aa038101d06b85d440be2a4c2a0000590000000", "10a66ef1353ced52614204f911782d00180000000000000000000000000590000000",
                                    "00a66ef135445d525a0c0519119021204800")]
GROUND = {k: bytes.fromhex(h).ljust(432, b"\0") for k, h in {
    "WINDS": (
        "3514c952d65ca7b0158000210de09082102d30cb00082f0d1e012d30cb000000000000000fd900011710120118173ba9c9635e4c00158000210e9e0082102cf04b"
        "00082f521e012cf04b000000000000000fd900011a0f00011f0001a916435a6800278000350e1d682210000000ff004491387c4d5060cb4c74d35833d75db9c337"
        "f2d38df87d07d27f3cb0ca030f5dfc75c31cb4c74d357f1d70c72d70c73c1fc30c1fc78c1f05f65f7f3cb0c8c3d77df780288000350e1d682210000000ff004691"
        "347c4d5060cb4c74d35833d75db9c317f2d70db37d07d27f3cb0ca02091c87f1d70c72d31d34d5fc75c31cb5c31cf07f1e307f2e707c17d97dfcf2c322091c87df"
        "78002d00067408605c93844e0083160cb5c30c306a080651c5f1cb0c30707c78c30c1c0f2d30c30703cf0c30c1c133d30c30820cf9c30c1c65e718cf5cb2af0c20"
        "cf6cf1b71ce0c31d31b72de0c33d70d36830d36db5da0cf6d72d7879d0"),
    "METAR": (
        "3514c952d65ca5b01a0006740f703455014a02c3610832d30cf5d5a8015543e0cf2c30ccb520c704cd803312830cef371c20073c35c6048d2e004fcbd79d1a0006"
        "740f703455014a02cc403832d30cf5d5a8015543e0c30c30c0b520c704cd803312830e6fc31801cf0c7981234b8013f1f5e7401a0006740f203455014a02c35888"
        "32d30cf5c1a8015543e0c39c30ccb520c704cd803312831c6fc38801cf0cb581234b8013f1f5e7401a0006740f703455014a02c2595832d30cf5d5a8015543e0c3"
        "2c31c4b520c704cd803312831d2f371ca0073c32e2048d2e004fcbd79d1a0006740f703455014a02c458f832d30cf5d5a8015543e0c78c30ccb520c704cd803312"
        "830e6fc38801cf0cb781234b8013f2f5e7401a0006740f703455014a02c154e832d30cf5d5a8015543e0c30c30c0b520c704cd803312830e6fc37801cf0cb88123"
        "4b8013f1f5e7401c0006740f703455014a02cd152832d30cf5d5a8015543e0c70c30d4b520c60cefd133603d60f0c32830e2fc38801cf0cf181234b8013f1f5e74")}.items()}


def on_air(msgs, seconds, snr_db, gap=0.02, seed=1):
    rng = np.random.default_rng(seed); n = int(seconds * FS); x = (rng.normal(size=n) + 1j * rng.normal(size=n)) * 3 / 2 ** .5
    for k, m in enumerate(msgs):
        s = uat.modulate(m, FS, rng.random()); i = int((0.005 + k * gap) * FS)
        x[i:i + len(s)] += s * 3 * 10 ** (snr_db / 20) * np.exp(1j * (rng.uniform(0, 6) + 2 * np.pi * rng.uniform(-1e4, 1e4) / FS * np.arange(len(s))))
    return (np.round(x.real) + 1j * np.round(x.imag)).astype(np.complex64)


class Rx:
    def __init__(self, x): self.x = x; self.caps = type("C", (), dict(rates={2400000: FS}))
    def tune(self, f): return f
    def stream(self, fc, code, seconds):
        for i in range(0, len(self.x), 65536): yield self.x[i:i + 65536], None


def test_fields():
    d = uat.parse(PLANE[0])
    assert d["icao"] == "A66EF1" and d["callsign"] == "N5130E" == aircraft.registration("A66EF1")       # the address says so too
    assert d["category"] == "small aircraft" and d["altitude_ft"] == 975 and d["speed_kt"] == 128 and d["climb_fpm"] == -128
    assert abs(d["pos"][0] - 37.4364) < 1e-3 and abs(d["pos"][1] + 122.0806) < 1e-3 and "via" not in d


def test_repair():
    rng = np.random.default_rng(2)
    for data, roots in ((18, 12), (34, 14), (72, 20)):
        for wrong in range(roots // 2 + 1):
            w = uat.rs_encode(rng.integers(0, 256, data).tolist(), roots); b = bytearray(w)
            for i in rng.choice(len(b), wrong, replace=False): b[i] ^= int(rng.integers(1, 256))
            assert uat.rs_decode(bytes(b), roots) == (w, wrong)
    assert sum(uat.rs_decode(rng.integers(0, 256, 30).tolist(), 12) is not None for _ in range(300)) == 0


def test_messages_come_out_of_noise():
    msgs = (PLANE + list(GROUND.values())) * 8
    got = [m["msg"] for m in uat.demodulate(on_air(msgs, 0.9, 11), FS)]
    assert got == msgs
    assert uat.demodulate(on_air([], 1, 0), FS) == []


def test_ground_station():
    g = uat.ground(GROUND["METAR"]); r = uat.report(g["texts"][0])
    assert abs(g["pos"][0] - 37.32) < .01 and r["kind"] == "METAR" and r["fields"]["Wind"] and r["title"].endswith("airport weather")
    f = uat.report("METAR KCXP 240355Z AUTO 32003G15KT 1/2SM -RA BKN004 OVC012 M03/M10 A3051 RMK AO2=")["fields"]
    assert f == {"Wind": "from 320°, 3 kt, gusts 15 kt", "Visibility": "1/2 miles", "Weather": "light rain", "Sky": "broken clouds at 400 ft; overcast at 1,200 ft",
                 "Temperature": "-3 °C", "Dew point": "-10 °C", "Pressure": "30.51 inHg"}
    assert uat.report("NOTAM")["title"]                                   # cut short: no error


def test_listening(monkeypatch):
    monkeypatch.setattr(adsb, "TRACK", aircraft.Tracker()); monkeypatch.setattr(uat978, "SEEN", {})
    rx = Rx(on_air(PLANE + list(GROUND.values()), 0.3, 12)); got = uat978.listen(rx, "adsb", 1)
    ac = [d for d in got if d["kind"] == "aircraft"]; wx = [d for d in got if d["kind"] == "flight weather"]
    assert [a["title"] for a in ac] == ["N5130E"] and ac[0]["freq_mhz"] == 978.0 and ac[0]["lat"] and ac[0]["data"]["messages"] == 3
    assert "WINDS BCE" in [d["id"] for d in wx] and sum("station" in d["id"] for d in wx) == 1
    again = [d["id"] for d in uat978.listen(rx, "adsb", 1) if d["kind"] == "flight weather"]
    assert len(again) == 1 and "station" in again[0]                      # the same reports aren't stored twice


def test_blocks_lose_nothing():
    x = on_air((PLANE + list(GROUND.values())) * 3, 0.4, 14)
    for k in (len(x), 65536, 20000):
        n, g = uat978.receive((x[i:i + k] for i in range(0, len(x), k)), FS, aircraft.Tracker(), 0.0)
        assert (n, len(g)) == (9, 6), k
