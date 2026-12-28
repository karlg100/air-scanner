"""The data decoders (datamodes/) on simulated transmissions in noise. The simulated POCSAG, FLEX, SAME and RS41 signals were
checked against other people's decoders (multimon-ng, rs41mod), APRS against Dire Wolf's packets and LoRa against gr-lora_sdr's; the AIS payloads are
published examples."""
import json, sqlite3, time
import numpy as np
import pytest

import datamodes
import datasignals as S
import unknowns
from datamodes import aprs, ais, dsp, lora, pager, same, sonde
from receivers import datarx
from receivers.base import Caps, Receiver

FS = 250e3


def heard(info, dest="APRS", snr=12, src="N1CALL-9"):
    x = S.on_air(S.aprs(S.ax25(src, dest, info, ("WIDE1-1",)), FS), FS, 30e3 + 500, snr, aprs.BW)
    r = aprs.decode(x, FS, 144.36)
    assert len(r) == 1 and r[0]["id"] == src and r[0]["freq"] == 144.39, r
    return r[0]


def test_aprs_positions_weather_and_messages():
    p = heard("@092345z4903.50N/07201.75W>088/036/A=001234hello")
    assert (p["lat"], p["lon"], p["symbol"], p["course"], p["altitude_m"], p["comment"]) == (49.05833, -72.02917, "car", 88, 376, "hello") and p["speed_km_h"] == 66.7
    w = heard("!4236.50N/07130.25W_220/004g005t077r000p000h50b09900wx")
    assert (w["temperature_C"], w["humidity"], w["pressure_hPa"], w["wind_dir_deg"]) == (25.0, 50, 990.0, 220) and "25.0 °C" in w["summary"]
    m = heard(":KA1ABC   :Hi there{1")
    assert (m["type"], m["addressee"], m["message"]) == ("message", "KA1ABC", "Hi there{1")
    c = heard("=/5L!!<*e7>7P[")                                      # the compressed example of the APRS specification
    assert c["lat"] == pytest.approx(49.5, abs=0.001) and c["lon"] == pytest.approx(-72.75, abs=0.001)


def test_aprs_mic_e_example_of_the_specification():
    p = aprs.packet(S.ax25("N1CALL-9", "S32UVT", '`(_fn"Oj/'))
    assert p["lat"] == pytest.approx(33 + 25.64 / 60, abs=1e-4) and p["lon"] == pytest.approx(-(112 + 7.74 / 60), abs=1e-4)
    assert p["speed_km_h"] == 37.0 and p["course"] == 251 and p["symbol"] == "jeep"


def test_aprs_survives_nonsense():
    rng = np.random.default_rng(1)
    for k in "!=/@`':>;)_T}":
        for n in (1, 3, 9, 20, 60):
            aprs.packet(S.ax25("N1CALL", "S32U6T", k + "".join(chr(v) for v in rng.integers(1, 255, n))))


AIS = {"177KQJ5000G?tO`K>RA1wUbN0TKH": dict(id="477553000", lat=47.58283, lon=-122.34583, status="moored", heading=181),
       "B52K>;h00Fc>jpUlNV@ikwpUoP06": dict(id="338087471", station="small boat", lat=40.68454, lon=-74.07213),
       "55?MbV02;H;s<HtKR20EHE:0@T4@Dn2222222216L961O5Gf0NSQEp6ClRp888888888880": dict(id="351759000", name="EVER DIADEM", callsign="3FOF8", ship="cargo ship", destination="NEW YORK", imo=9134270)}


@pytest.mark.parametrize("payload", AIS)
def test_ais_published_examples(payload):
    r = ais.decode(S.on_air(S.ais(payload, FS), FS, 25e3 + 300, 15, ais.BW), FS, 162.0)
    assert len(r) == 1 and r[0]["freq"] == 162.025 and {k: r[0].get(k) for k in AIS[payload]} == AIS[payload]


HEADER = "ZCZC-WXR-TOR-025017-025027+0030-3591830-KBOX/NWS-"


def test_same_alert_from_iq_and_while_a_station_plays():
    r = same.decode(S.on_air(S.fm(4000 * S.same_audio(HEADER, FS), FS), FS, -20e3, 10, 14e3), FS, 162.42)
    assert len(r) == 1 and r[0]["event"] == "tornado warning" and r[0]["areas"] == ["025017", "025027"] and r[0]["valid_minutes"] == 30 and r[0]["copies"] == 3
    fs = 31250; rng = np.random.default_rng(2); w = same.Watch(fs)
    speech = dsp.movavg(rng.normal(size=6 * fs), 12) * 8000
    au = np.r_[speech, 4000 * S.same_audio(HEADER, fs), speech] + rng.normal(size=12 * fs + len(S.same_audio(HEADER, fs))) * 300
    got = [a for i in range(0, len(au), 4096) for a in w.feed(au[i:i + 4096])]
    assert [a["event_code"] for a in got] == ["TOR"]


def test_same_puts_damaged_copies_together():
    b = [bytearray(HEADER.encode()) for _ in range(3)]
    b[0][10] ^= 1; b[1][14] ^= 2; b[2][30] ^= 1                         # each copy is wrong somewhere else
    fs = 31250; au = np.concatenate([S.same_audio(x.decode(), fs, 1) for x in b])
    assert same.alerts(au, fs)[0]["header"] == HEADER


def test_same_copies_that_disagree_are_no_alert():
    fs = 31250; on_air = lambda *h: np.concatenate([S.same_audio(x, fs, 1) for x in h])
    assert same.alerts(on_air(*(HEADER.replace("025017", c) for c in ("025017", "025037", "025057"))), fs) == []
    assert same.alerts(on_air(*(HEADER.replace("KBOX", c) for c in ("KBOX", "KBOY", "KBOZ"))), fs) == []         # nor on who sent it
    assert same.alerts(on_air(HEADER), fs) == [] and len(same.alerts(on_air(HEADER, HEADER), fs)) == 1


def test_weather_balloon():
    fr = [S.rs41_frame(number=k, height=11800 + 5 * k) for k in (1, 2, 3)]
    r = sonde.decode(S.on_air(S.rs41(fr, FS), FS, -50e3, 15, sonde.BW), FS, 403.05)
    assert [d["frame"] for d in r] == [1, 2, 3] and r[0]["id"] == "V1234567" and r[0]["freq"] == 403.0
    assert r[1]["lat"] == 40.1 and r[1]["lon"] == -100.5 and r[1]["height_m"] == 11810 and r[1]["climb_m_s"] == 5.0 and r[1]["speed_km_h"] == 72.0 and r[1]["course"] == 90
    bad = bytearray(fr[0]); bad[0x112 + 5] ^= 0x10                        # a damaged position block isn't reported
    k = sonde.frame(bytes(bad)); assert k["id"] == "V1234567" and "lat" not in k


@pytest.mark.parametrize("baud", (512, 1200, 2400))
def test_pocsag_reports_the_transmitter_not_the_message(baud):
    r = pager.decode(S.on_air(S.pocsag([(1234567, 3, [0x12345, 0x6789A]), (200, 0, [])], baud, FS), FS, 37.5e3, 15, pager.BW), FS, 929.6)
    assert len(r) == 1 and r[0]["pagers"] == [200, 1234567] and r[0]["id"] == "929.6375 MHz" and f"{baud} baud" in r[0]["model"]
    assert set(r[0]) == {"model", "id", "freq", "t", "pagers", "calls", "summary"}


def test_flex_frame():
    r = pager.decode(S.on_air(S.flex(3, 52, FS), FS, 37.5e3, 12, pager.BW), FS, 929.6)
    assert len(r) == 1 and (r[0]["cycle"], r[0]["frame"], r[0]["model"]) == (3, 52, "FLEX pager transmitter (1600 bit/s)")


MESH = bytes.fromhex("ffffffff" "78563412" "01020304" "61" "08" "0000") + bytes(range(100, 130))       # to everyone, from !12345678, 1 hop left of 3


@pytest.mark.parametrize("f, sf, bw, snr, ppm", [(906.875, 11, 250e3, -9, 4), (913.125, 9, 250e3, -4, -8), (918.875, 7, 250e3, 2, 2)])
def test_meshtastic_node(f, sf, bw, snr, ppm):
    fs = 1.024e6; fc = f - 0.2; sig = S.lora_packet(MESH, sf, bw, fs, ppm=ppm)
    r = lora.decode(S.on_air(sig, fs, 0.2e6 + f * ppm, snr, bw), fs, fc)
    assert len(r) == 1 and (r[0]["model"], r[0]["id"], r[0]["to"], r[0]["hops"], r[0]["freq"]) == ("Meshtastic", "!12345678", "everyone", 2, f) and r[0]["snr"] == pytest.approx(snr, abs=3)
    assert not any(isinstance(v, (bytes, bytearray)) for v in r[0].values()) and json.dumps(r[0])          # what it says stays unread


def test_lorawan_sensor_and_noise():
    fs = 1.024e6; b = bytes([0x40, 0xDD, 0xCC, 0xBB, 0x01, 0x00, 0x39, 0x05]) + bytes(12)
    x = S.on_air(S.lora_packet(b, 8, 125e3, fs, sync=0x34, cr=1), fs, 0.1e6, 0, 125e3); r = lora.decode(x, fs, 903.8)
    assert len(r) == 1 and (r[0]["model"], r[0]["id"], r[0]["counter"], r[0]["freq"]) == ("LoRaWAN", "01bbccdd", 1337, 903.9)
    assert lora.decode(S.on_air(np.zeros(10, np.complex64) + 1, fs, 0, 0, 1e5, 1.0, 1.0), fs, 906.7) == []


def test_bch_repairs_two_bits():
    w = dsp.bch_make(0x12345)
    assert dsp.bch_fix(w) == (w, 0) and dsp.bch_fix(w ^ 1 << 20)[0] == w and dsp.bch_fix(w ^ 1 << 20 ^ 1 << 7)[0] == w


def test_noise_and_steady_carriers_decode_as_nothing():
    rng = np.random.default_rng(5); n = int(3 * FS); x = (rng.normal(size=n) + 1j * rng.normal(size=n)).astype(np.complex64)
    y = x + 5 * np.exp(2j * np.pi * 30e3 / FS * np.arange(n)).astype(np.complex64)
    assert datamodes.covers(144.39) and not datamodes.covers(433.9)
    for f in (144.36, 162.0, 162.45, 403.05, 929.6):
        assert datamodes.decode_any(x, FS, f) == [] and datamodes.decode_any(y, FS, f) == []


class AirRx(Receiver):
    """Whatever is on the air around the frequency it's tuned to."""
    def __init__(self, air):
        super().__init__(); self.air = air; self.fc = None
        self.caps = Caps(ranges=[(24, 1766)], rates={250000: 250e3, 2400000: 2.4e6}, bw_max=1.9, spectrum="host")

    def tune(self, mhz): self.fc = mhz; return mhz

    def stream(self, fc, rate, seconds, chunk=65536):
        x = self.air(self.fc, self.caps.rates[rate])
        for i in range(0, len(x), chunk): yield x[i:i + chunk], None


def test_listeners_take_their_turn_and_store_what_they_decode(tmp_path):
    import receivers
    from receivers import rtl433
    receivers.load(); L = {b: dict(receivers.LISTENERS.get(b, [])) for b in ("ham2m", "sonde", "pager", "marine")}
    fn = L["ham2m"]["APRS"]
    rec = fn(AirRx(lambda fc, fs: S.on_air(S.aprs(S.ax25("N1CALL", "APRS", ">on the air"), fs), fs, (144.39 - fc) * 1e6, 15, aprs.BW)), "ham2m", 2)
    d = fn.decode(rec); x = rec[0][0]; r = np.stack([x.real, x.imag], 1); u8 = np.clip(np.round(r / np.abs(r).max() * 90 + 127.5), 0, 255).astype(np.uint8)
    assert [e["id"] for e in fn.decode([(u8.reshape(-1), *rec[0][1:])])] == ["N1CALL"]                 # the dongle's own bytes
    assert len(d) == 1 and d[0]["freq_mhz"] == 144.39 and abs(d[0]["ts"] - time.time()) < 5
    db = sqlite3.connect(tmp_path / "t.db"); rtl433.store(db, "rtl0", "ham2m", d, source="APRS")
    row = db.execute("SELECT model, dev_id, freq, data FROM decodes").fetchone()
    assert row[:3] == ("APRS", "N1CALL", 144.39) and json.loads(row[3])["summary"] == "on the air"
    assert L["pager"]["pagers"].every_s >= 600 and L["marine"]["AIS"].every_s >= 300
    day = 86400 * 20000
    assert datarx.balloons_up(day + 3600) and datarx.balloons_up(day + 12 * 3600) and not datarx.balloons_up(day + 18 * 3600)


def test_a_balloon_is_found_in_the_wide_windows():
    fn = dict((b, f) for b, _, f in datarx.LISTENERS)["sonde"]
    def air(fc, fs):
        sig = S.rs41([S.rs41_frame()], fs) if abs(404.2 - fc) < 1.05 else np.zeros(1000, np.complex64) + 1e-6
        return S.on_air(sig, fs, (404.2 - fc) * 1e6, 18, sonde.BW)
    d = fn.decode(fn(AirRx(air), "sonde", 7.5, {}))
    assert d and {e["id"] for e in d} == {"V1234567"} and abs(d[0]["freq_mhz"] - 404.2) < 0.002


def test_an_unknown_signal_the_decoders_read_is_identified():
    x = S.on_air(S.pocsag([(1234567, 3, [1])], 1200, FS), FS, 20e3, 15, pager.BW)
    d = datarx.identify(AirRx(lambda fc, fs: x), 152.46, 250000)
    label, how = unknowns.data_verdict(d)
    assert label == "POCSAG pager transmitter (1200 baud)" and "1 page to 1 pager" in how and unknowns.data_verdict([]) is None


def test_quiet_bands_get_fewer_turns(tmp_path, monkeypatch):
    import receivers, scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "t.db")); db = scanner.open_db(); took = []; clock = [1e6]
    w = scanner.Worker("rtl0", type("D", (), dict(title="fake", name="fake")), "k"); w.db = db; w.settings = dict(listen_s=10, listen_every_s=60)
    w.rx = type("Rx", (), dict(caps=Caps(ranges=[(24, 1766)], rates={}, bw_max=1.9), set_bandwidth=lambda s, b: None))()
    def fn(rx, band, secs): took.append(band); return []
    monkeypatch.setattr(receivers, "LISTENERS", {b: [("x", fn)] for b in ("ism868", "ism915", "pager")}); monkeypatch.setattr(scanner.time, "monotonic", lambda: clock[0])
    scanner.meta_set(db, "listen_stats", {"rtl0:ism868": dict(secs=5000, turns=500, decodes=0), "rtl0:ism915": dict(secs=5000, turns=500, decodes=60, last_decode=time.time())})
    for _ in range(30): clock[0] += 61; w.listen(["ism868", "ism915", "pager"])
    assert len(took) == 30 and took.count("ism868") in (2, 3) and abs(took.count("ism915") - took.count("pager")) <= 3


def test_lora_listening_reaches_every_channel():
    from receivers import datarx
    heard = {(f, bw) for fc in datarx.LORA for f, bw, _ in lora.channels(fc, 2.4e6)}
    missed = {(f, bw) for f, _, bw, _ in lora.MESH} | set(lora.WAN_UP) | set(lora.WAN_DOWN); missed -= heard
    assert not missed and datarx.LORA[::2] == [906.6] * (len(datarx.LORA) // 2)
