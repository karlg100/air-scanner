"""RDS and HD Radio: a made-up FM station, from bits to the names on the page."""
import os, sys, types

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rds
from receivers import fmlist, radio

@pytest.fixture(autouse=True)
def nothing_kept(tmp_path, monkeypatch):
    """What's collected on weak stations stays inside the test."""
    monkeypatch.setattr(radio, "_kept", lambda: str(tmp_path / "fm-weak.pickle")); monkeypatch.setattr(radio, "_kept_at", [None]); monkeypatch.setattr(radio, "_weak", {})


PI = 0x54A8 + 0 * 676 + 1 * 26 + 2                 # WABC


def group(a, b, c, d, cc="C"): return [rds.encode(w, o) for w, o in zip((a, b, c, d), ("A", "B", cc, "D"))]


def station_bits(text="Now: Blue Train by John Coltrane", name="JAZZ 88 ", plus=((1, 5, 10), (4, 19, 13)), pi=PI, repeat=4, ab=0):
    """Name in 0A groups, text in 2A, the RadioText+ announcement in 3A and its tags in 11A."""
    pty = 14 << 5; t = (text + "\r").ljust((len(text) + 4) // 4 * 4)[:64]; w = []
    for _ in range(repeat):
        for i in range(4): w += group(pi, 0 << 12 | pty | i, 0xE0E0, ord(name[2 * i]) << 8 | ord(name[2 * i + 1]))
        w += group(pi, 3 << 12 | pty | 11 << 1, 0, rds.RTP_AID)
        for i in range(len(t) // 4):
            q = [ord(x) for x in t[4 * i:4 * i + 4]]; w += group(pi, 2 << 12 | pty | ab << 4 | i, q[0] << 8 | q[1], q[2] << 8 | q[3])
        (c1, s1, n1), (c2, s2, n2) = plus
        v = 1 << 35 | c1 << 29 | s1 << 23 | (n1 - 1) << 17 | c2 << 11 | s2 << 5 | (n2 - 1)
        w += group(pi, 11 << 12 | pty | v >> 32, v >> 16 & 0xFFFF, v & 0xFFFF)
    return np.array([x >> k & 1 for x in w for k in range(25, -1, -1)], np.uint8)


def fm_station(bits, fs=240e3, ppm=0.0, stereo=True, noise=0.0, seed=0, off=0.0):
    """FM I/Q of a station playing a tone, with a pilot and RDS, whose carrier can be `off` Hz from 3 times the pilot."""
    n = int(len(bits) / rds.BITRATE * fs); t = np.arange(n) / fs * (1 + ppm * 1e-6)
    d = np.cumsum(bits) % 2 * 2.0 - 1; T = t * (1 + off / 57e3); i = np.minimum((T * rds.BITRATE).astype(int), len(d) - 1); half = (T * rds.BITRATE) % 1 < 0.5
    b = d[i] * np.where(half, 1, -1); K = np.hanning(int(fs / rds.BITRATE / 3)); b = np.convolve(b, K / K.sum(), "same")
    m = 0.4 * np.sin(2 * np.pi * 700 * t) + (0.09 * np.sin(2 * np.pi * 19e3 * t) if stereo else 0) + 0.05 * b * np.cos(2 * np.pi * 57e3 * T + 0.7)
    r = np.random.default_rng(seed); z = np.exp(2j * np.pi * 75e3 * np.cumsum(m) / fs)
    return (z + noise * (r.standard_normal(n) + 1j * r.standard_normal(n))).astype(np.complex64)


def test_checksums():
    # block A of a group for PI 0: only the offset word is left; and every single and double burst is repaired
    assert rds.encode(0, "A") == rds.OFFSETS["A"]
    g = rds.Groups(); w = rds.encode(0x1234, "B")
    for e in [1 << i for i in range(26)] + [3 << i for i in range(25)]:
        g.b = np.array([(w ^ e) >> k & 1 for k in range(25, -1, -1)], np.uint8); assert g._block(0, ("B",), True) == 0x1234 and g._block(0, ("B",), False) is None


def test_call_signs():
    assert rds.callsign(PI) == "WABC" and rds.callsign(0x9995) == "KUT" and rds.callsign(0x54A8 + 22 * 676 + 25 * 26 + 25) == "WWZZ"
    assert rds.callsign(0x1ABC) is None and rds.callsign(0xB205) is None and rds.callsign(None) is None        # traffic-service and network codes


@pytest.mark.parametrize("kw", [dict(), dict(ppm=60), dict(stereo=False), dict(noise=0.12)])
def test_station_from_the_air(kw):
    z = fm_station(station_bits(), **kw); R = rds.Receiver(240e3)
    for i in range(0, len(z), 31000): R.feed(z[i:i + 31000])
    f = R.station.fields()
    assert (f["pi"], f["call"], f["name"], f["pty"]) == (f"{PI:04X}", "WABC", "JAZZ 88", "Jazz")
    assert f["text"] == "Now: Blue Train by John Coltrane" and (f["title"], f["artist"]) == ("Blue Train", "John Coltrane")
    assert rds.pilot_db(rds.Discriminator(240e3)(z), 240e3) > 20 or kw.get("stereo") is False


def test_noise_is_not_a_station():
    r = np.random.default_rng(3); z = (r.standard_normal(2400000) + 1j * r.standard_normal(2400000)).astype(np.complex64)
    assert rds.pilot_db(rds.Discriminator(240e3)(z), 240e3) < radio.PILOT_RDS and not rds.Receiver(240e3).feed(z).station.fields()


def test_call_sign_of_a_weak_station():
    """Far too noisy for a single good block, and still the right code: within a few recordings, never a wrong one."""
    bits = station_bits(repeat=9); got = []; w = rds.Weak()
    for i in range(6):
        z = fm_station(bits, ppm=40, noise=0.95, seed=i); z = rds.Channelizer(240e3, {0: (0, 240e3, radio.WEAK_HALF, 20e3)}).feed(z)[0]
        assert not rds.Receiver(240e3).feed(z).station.fields().get("call")
        got.append(w.feed(rds.Discriminator(240e3)(z), 240e3).pi)
    assert got[-1] == PI and set(got) <= {None, PI}


def test_weak_station_with_a_clock_of_its_own():
    """Its data isn't at three times the pilot: the offset is found and the station read as well as any other."""
    bits = station_bits(repeat=25)
    for off in (2.5, -0.76, 0.0):
        z = rds.Channelizer(240e3, {0: (0, 240e3, radio.WEAK_HALF, 15e3)}).feed(fm_station(bits, ppm=30, noise=0.8, off=off))[0]
        c = rds.Carrier(240e3).feed(rds.Discriminator(240e3)(z)); w = rds.Weak().add(c.bits()); assert abs(c.off - off) < 0.01 and w.pi == PI
    z = rds.Channelizer(240e3, {0: (0, 240e3, radio.WEAK_HALF, 15e3)}).feed(fm_station(bits, ppm=30, noise=1.05, seed=106, off=2.5))[0]
    m = rds.Discriminator(240e3)(z); calls = {PI: "WABC", 0x1234: "KXYZ"}                                  # too weak for that: with the channel's codes
    assert rds.Weak().add(rds.soft_bits(m, 240e3, calls)).best(calls) == PI
    n = np.random.default_rng(7).standard_normal((40000, 16, 2)); assert rds._offset(n[..., 0] + 1j * n[..., 1], calls) == 0


def test_weak_reader_stays_silent_on_noise():
    r = np.random.default_rng(5); w = rds.Weak()
    p = 0.02 * np.sin(2 * np.pi * 19e3 / 240e3 * np.arange(240000 * 6))                                  # a stereo pilot and no RDS
    for _ in range(5): assert w.feed((p + r.standard_normal(len(p))).astype(np.float32), 240e3).pi is None
    assert w.feed(np.zeros(100, np.float32), 240e3).n == 5 and rds.Weak().pi is None


def test_weak_reader_refuses_a_recording_with_gaps():
    z = fm_station(station_bits(repeat=9)); z = np.concatenate([z[i:i + 13107 - 7] for i in range(0, len(z), 13107)]); w = rds.Weak()
    assert w.feed(rds.Discriminator(240e3)(z), 240e3).pi is None and w.n == 0


def test_weak_station_is_shown(monkeypatch):
    monkeypatch.setattr(radio, "nrsc5", lambda: None); monkeypatch.setattr(rds.Station, "fields", lambda self: {}); monkeypatch.setattr(radio, "_weak", {})
    out = {o["id"]: o for o in radio.decode(recording(), {})}
    assert out["88.3"]["title"] == "WABC JAZZ 88" and "Weak" in out["88.3"]["fields"]["Reception"]


def test_a_strong_station_gets_what_repeats_know(monkeypatch):
    """Twelve seconds don't always hold a name and a text twice."""
    full = rds.Station.fields; monkeypatch.setattr(radio, "nrsc5", lambda: None)
    monkeypatch.setattr(rds.Station, "fields", lambda self: {k: v for k, v in full(self).items() if k in ("pi", "call")})
    o = {o["id"]: o for o in radio.decode(recording(), {})}["88.3"]; assert o["title"] == "WABC JAZZ 88" and "Reception" not in o["fields"]


def weak(bits, noise, seed=0):
    z = rds.Channelizer(240e3, {0: (0, 240e3, radio.WEAK_HALF, 15e3)}).feed(fm_station(bits, noise=noise, seed=seed))[0]
    return rds.Discriminator(240e3)(z)


def test_name_and_text_from_repeats():
    """No ordinary block comes through, but the repeats add up. What isn't clear yet stays out."""
    bits = station_bits(repeat=9); R = rds.Repeats(PI); names, texts = [], []
    for i in range(4): R.feed(rds.soft_bits(weak(bits, 0.6, i), 240e3)); names.append(R.name); texts.append(R.text)
    assert set(names) <= {None, "JAZZ 88"} and R.names == ["JAZZ 88"] and rds.PTY_US[R.pty] == "Jazz"
    assert texts[-1] == ("Now: Blue Train by John Coltrane", True)
    R.new_text(); assert R.text is None and R.name == "JAZZ 88"
    n = rds.Repeats(0x1234).feed(np.random.default_rng(0).standard_normal(14000)); assert n.name is None and n.text is None


def test_a_name_that_keeps_changing():
    """Added up, different names would only blur each other."""
    names = ("WQRS", "89.7", "QRS News"); one = [station_bits(name=n.ljust(8), repeat=9)[:104 * 40] for n in names]
    R = rds.Repeats(PI).feed(rds.soft_bits(weak(np.concatenate(one * 3), 0.4), 240e3)); assert set(R.names) == set(names)


def test_a_new_text_replaces_the_one_from_repeats():
    """The next song's shorter text wins over the one before, also when it starts within a recording, and again when the flag flips back."""
    R = rds.Repeats(PI); one, two, three = station_bits(repeat=9), station_bits("Next: Naima", repeat=14, ab=1), station_bits("Last: So What", repeat=14)
    R.feed(rds.soft_bits(weak(one, 0.3), 240e3)); assert R.text == ("Now: Blue Train by John Coltrane", True)
    R.feed(rds.soft_bits(weak(np.r_[one[:104 * 40], two], 0.3, 1), 240e3)); assert R.text == ("Next: Naima", True)
    R.feed(rds.soft_bits(weak(three, 0.3, 2), 240e3)); assert R.text == ("Last: So What", True) and R.name == "JAZZ 88"


def test_texts_that_change_within_a_recording():
    """Three texts and the first one again, a few seconds each: every one apart, none mixed up from two."""
    say = ("QRS 89.7", "QRS 89.7 What Matters to You", "the city's local news"); one = [station_bits(t, name="WQRS    ", repeat=5, ab=i % 2)[:104 * 60] for i, t in enumerate(say + say[:1])]
    R = rds.Repeats(PI).feed(rds.soft_bits(weak(np.concatenate(one), 0.4), 240e3)); got = [R._read(e) for e in R.texts]
    assert {t[0] for t in got if t and t[1]} == set(say) and all(t is None or t[0] in say or "…" in t[0] for t in got)


def test_texts_that_take_turns():
    """Each time a text comes back, it adds to what was known of it. The one on the air last is shown."""
    a, b = [station_bits(t, name=n, repeat=5, ab=f) for t, n, f in (("Now: Blue Train by John Coltrane", "WQRS    ", 0), ("89.7 the city's local NPR station", "  89.7  ", 1))]
    R = rds.Repeats(PI)
    for i in range(3): R.feed(rds.soft_bits(weak(np.r_[a, b], 0.6, i), 240e3)); R.new_text()
    R.feed(rds.soft_bits(weak(np.r_[a, b], 0.6, 9), 240e3)); assert R.text == ("89.7 the city's local NPR station", True) and set(R.names) == {"WQRS", "89.7"}


def test_station_list_settles_codes(monkeypatch, tmp_path):
    rows = "|WDEF-FM     |101.1  MHz |FM |266 |B |  |- |  |LIC    |SPRINGFIELD |IL |US |\n|WXYZ |101.1 MHz |FM |266 |B | |- | |CP |X |IL |US |\n|W266AA |101.1 MHz |FX |266 | | | | |LIC |X |IL |US |"
    assert fmlist.parse(rows) == {"101.1": {"WDEF"}} and fmlist.parse("# x\n101.1 WAAA WDEF") == {"101.1": {"WAAA", "WDEF"}}
    for call in ("WDEF", "KUT", "WABC", "WGAA", "WAAB", "KZZZ"): assert rds.callsign(rds.pi_codes(call)[0]) == call
    monkeypatch.setenv("AIRSCAN_DB", str(tmp_path / "a.db")); (tmp_path / "fm-us.txt").write_text("101.1 WDEF WAAA\n97.3 KBCO\n"); monkeypatch.setitem(fmlist._S, "mtime", None)
    c = radio.listed(101.1); assert c[0x1D01] == "WDEF" and c[0x5D01] == "WDEF" and not radio.listed(99.5)
    assert radio.listed(97.3) == {0x12E6: "KBCO"}                                                  # its code starts with 1 anyway
    w = rds.Weak(); w.n = 1; w.groups = 137; w.tops = {0x1D01: 1}; w.s[:] = 2.7; w.s[0x1D01] = 8.0        # clear enough for a listed station only
    assert w.pi is None and w.best(c) == 0x1D01


def test_stations_without_a_name_get_long_turns_too(monkeypatch):
    t = [1e9]; monkeypatch.setattr(radio.time, "time", lambda: t[0]); st = dict(decoded=dict(weak=[89.7, 101.1], pilots={"89.7": 14, "99.5": 8, "88.1": -9, "104.5": 30})); got = []
    for _ in range(16): got.append(radio.next_long(st)); t[0] += 300
    assert set(got) == {89.7, 101.1, 99.5} and 1 <= got[4:].count(99.5) <= 3 and radio.next_long({}) is None


def test_a_restart_keeps_what_was_collected(monkeypatch):
    soft = rds.soft_bits(weak(station_bits(repeat=9), 0.8), 240e3); a = radio.weak_fields(88.3, soft, 1e6, 12); assert a["call"] == "WABC"
    radio.weak_fields(88.3, soft, 1e6 + radio.KEEP_EVERY_S, 12); before = radio._weak[88.3]
    for late, kept in ((3600, True), (radio.WEAK_KEEP_S + 1, True), (2 * radio.WEAK_KEEP_S, False)):
        monkeypatch.setattr(radio, "_weak", {}); monkeypatch.setattr(radio, "_kept_at", [None]); radio.weak_fields(88.3, soft, 1e6 + late, 12)
        assert (radio._weak[88.3]["t0"] == 1e6) is (late == 3600) and (radio._weak[88.3]["rep"].fed == before["rep"].fed + 1) is kept
    open(radio._kept(), "wb").write(b"cut off"); monkeypatch.setattr(radio, "_weak", {}); monkeypatch.setattr(radio, "_kept_at", [None])
    assert radio.weak_fields(88.3, soft, 2e6, 12)["call"] == "WABC"


def test_which_name_is_the_stations_own():
    f = radio.station_name
    assert f(["The Man", "Rock 101"], 101.1, "WDEF") == "Rock 101" and f(["104-5", "Hello", "Adele"], 104.5, "WLMN") == "104-5" and f(["KISS 108"], 107.9, "WKLM", 0.1) == "KISS 108"
    assert f(["1999", "99.5 FM", "WXYZ"], 99.5, "WXYZ") == "WXYZ" and f(["1999", "99.5 FM"], 99.5, "WXYZ", 0.1) == "99.5 FM" and f(["1999"], 99.5, "WXYZ", 0.1) is None
    assert f(["The Man"], 101.1, "WDEF", 0.2) is None and f(["MAGIC"], 106.7, "WNOP", 0.9) == "MAGIC" and f(["a", "b", "c"], 101.1, None) is None and f([], 101.1, None) is None


def test_programme_type_only_when_certain():
    bits = station_bits(repeat=9); R = rds.Repeats(PI).feed(rds.soft_bits(weak(bits, 0.6), 240e3)); assert rds.PTY_US[R.pty] == "Jazz"
    for i in range(8):
        R = rds.Repeats(PI).feed(rds.soft_bits(weak(bits, 1.15, i), 240e3)); assert R.pty in (None, 14)


def test_a_station_that_never_answers_gets_fewer_turns(monkeypatch):
    t = [1e9]; monkeypatch.setattr(radio.time, "time", lambda: t[0]); st = dict(decoded=dict(weak=[89.7, 101.1], pilots={"98.5": 9.0})); got = []
    for _ in range(200): got.append(radio.next_long(st)); t[0] += 300
    assert got[:42].count(98.5) >= 5 and 1 <= got[100:].count(98.5) <= 9


def test_every_third_turn_stays_on_a_weak_station():
    tuned, stop, held = [], [False], []
    class Rx:
        caps = types.SimpleNamespace(rates={2400000: 2.4e6, 250000: 250e3}, gain=(0, 49.6, 30))
        def tune(self, f): tuned.append(f); return f
        def set_gain(self, g): pass
        def capture_iq(self, fc, code, n): return np.full(n, 8 + 8j, np.complex64), 0, None
        def stream(self, fc, code, secs):
            for _ in range(int(secs)): yield np.zeros(int(self.caps.rates[code]), np.complex64), np.zeros((int(self.caps.rates[code]) // 1000, 2), np.uint8)
        def wanted(self): return stop[0]
        def hush(self, s): held.append(s)
    st = dict(decoded=dict(weak=[89.7, 99.5])); caps = [radio.listen(Rx(), "fm", 12, st) for _ in range(6)]
    assert ["one" in c for c in caps] == [False, False, True] * 2 and [c["one"] for c in caps if "one" in c] == [89.7, 99.5] and caps[2]["secs"] > 58
    assert len(held) == 2 and min(held) >= 60                                                     # the touchscreen stands still all along
    assert abs(tuned[2] - 89.7) > 0.2                                                               # beside it
    stop[0] = True; assert [radio.listen(Rx(), "fm", 12, st) for _ in range(3)] == [None] * 3        # someone wants the receiver: at once


def test_new_text_replaces_the_old():
    s = rds.Station(); g = rds.Groups(); s.feed(g.feed(station_bits("First song here", repeat=3))); assert s.text == "First song here"
    s.feed(g.feed(station_bits("Another one now, longer", repeat=3))); assert s.text == "Another one now, longer"


def recording(fc=89.0, fs=2.4e6):
    """A 2.4 MS/s recording with two stations, 0.7 MHz below and 0.5 above the centre."""
    out = None
    for off, bits in ((-0.7e6, station_bits(repeat=6)), (0.5e6, station_bits("Weather at six", "WXYZ-FM ", pi=0x54A8 + 23 * 676 + 24 * 26 + 25, repeat=9))):
        z = fm_station(bits); N = 240000 * (len(z) // 240000); Z = np.fft.fft(z[:N]); M = N * 10; Y = np.zeros(M, complex)
        Y[(np.fft.fftfreq(N, 1 / N).astype(int) + int(off / fs * M)) % M] = Z; y = np.fft.ifft(Y) * 10
        out = y if out is None else out[:min(len(out), M)] + y[:min(len(out), M)]
    r = np.random.default_rng(1); y = 30 * out + r.standard_normal(len(out)) + 1j * r.standard_normal(len(out))
    u = np.clip(np.stack([y.real, y.imag], 1) + 127.5, 0, 255).astype(np.uint8)
    return dict(parts=[u[i:i + 131072] for i in range(0, len(u), 131072)], fs=fs, fc=fc, key="89", chans=[round(88.1 + 0.2 * i, 1) for i in range(10)], ts=1000.0)


def test_a_long_recording_keeps_only_its_station(monkeypatch):
    """Narrowed to one channel while it's recorded, it decodes like the wide one."""
    monkeypatch.setattr(radio, "nrsc5", lambda: None); wide = recording()
    class Rx:
        caps = types.SimpleNamespace(rates={2400000: 2.4e6})
        def stream(self, fc, code, secs): return ((radio.rds_iq(u), u) for u in wide["parts"])
    one = radio.record(Rx(), 2400000, 60, 5, radio.Narrow(2.4e6, -0.7e6)); st = {}; soft = one.car.bits()
    out = radio.decode(dict(one=88.3, soft=soft, db=rds.pilot_db(one.first, radio.FS_RDS), secs=one.n / radio.FS_RDS, ts=1000.0), st)
    assert [o["title"] for o in out] == ["WABC JAZZ 88"] and out[0]["line"] == "Now: Blue Train by John Coltrane" and st["weak"] == [88.3] and st["pilots"]["88.3"] > 20
    assert len(soft) * 8 < 2e5                                                                     # all that goes to the decoder process


def test_every_station_of_a_recording(monkeypatch):
    monkeypatch.setattr(radio, "nrsc5", lambda: None); state = {}
    out = {o["id"]: o for o in radio.decode(recording(), state)}
    assert sorted(out) == ["88.3", "89.5"] and state["windows"]["89"]["n"] == 2
    assert out["88.3"]["title"] == "WABC JAZZ 88" and out["88.3"]["line"] == "John Coltrane, Blue Train" and out["88.3"]["ts"] == 1000.0
    assert out["89.5"]["title"] == "WXYZ" and out["89.5"]["line"] == "Weather at six" and out["89.5"]["kind"] == "station"


LOG = """18:26:48 Synchronized
18:26:48 Station name: ABCD
18:26:48 Country: AB, FCC facility ID: 21
18:26:49 MER: 13.4 dB (lower), 12.4 dB (upper)
18:26:49 Audio service 0: public, type: Rock, codec: 0, blend: 2, gain: 0 dB, delay: 96, latency: 8
18:26:49 Audio service 1: public, type: None, codec: 0, blend: 0, gain: 0 dB, delay: 0, latency: 8
18:26:49 Title: A Song: Part 2
18:26:49 Artist: Somebody
18:26:49 Station name: WXYZ-FM
18:26:50 Station name: WXYZ-FM
18:26:50 Slogan: The best
"""


def test_hd_radio(monkeypatch):
    h = radio.hd_parse(LOG)
    assert h["name"] == "WXYZ-FM" and "facility" not in h and h["title"] == "A Song: Part 2" and h["services"] == {0: "Rock", 1: ""} and h["mer"] == 13.4
    monkeypatch.setattr(radio, "hd_run", lambda iq, n: h if n == 0 else dict(sync=True, services={}, title="Other", artist="Band"))
    i = radio.item(95.7, dict(pi="1234", text="old text"), radio.hd_decode(np.ones(100, np.complex64)))
    assert i["title"] == "WXYZ" and i["line"] == "Somebody, A Song: Part 2" and i["fields"]["HD2 now"] == "Band, Other" and i["fields"]["HD Radio"] == "HD1 Rock, HD2"
    monkeypatch.setattr(radio, "hd_run", lambda iq, n: radio.hd_parse("")); assert radio.hd_decode(np.ones(100, np.complex64)) is None


def test_turns_cover_the_band_and_skip_empty_parts():
    W = radio.windows(); assert len(W) == 10 and W[0][0] == 89.0 and W[-1][1][-1] == 107.9
    st = dict(decoded=dict(windows={})); now = 1e9; seen = []
    for k in range(40):
        w = radio.next_window(st, now); seen.append(w[0]); st["windows"][f"{w[0]:g}"] = dict(ts=now); st["decoded"]["windows"][f"{w[0]:g}"] = dict(n=0 if w[0] > 100 else 3); now += 90
    assert len(set(seen[:10])) == 10 and all(seen[10:].count(w[0]) < 3 for w in W if w[0] > 100) and all(seen[10:].count(w[0]) >= 4 for w in W if w[0] < 100)


def test_worker_runs_scheduled_listeners(tmp_path, monkeypatch):
    """A listener on its own clock: outside the shared turns, off at 0, gives way, keeps its own gain, decoded in two steps."""
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "HUSH_LEAD_S", 0); db = scanner.open_db()
    gains, ran = [], []
    rx = types.SimpleNamespace(gain=20.0, caps=types.SimpleNamespace(bw_max=2), set_bandwidth=lambda b: None, set_gain=gains.append)
    def fn(rx, b, secs, state): state["n"] = state.get("n", 0) + 1; ran.append(secs); return "recording"
    fn.schedule = ("radio_s", "radio_every_s"); fn.gain = "own"
    def decode(rec, state): assert rec == "recording"; state["d"] = state.get("d", 0) + 1; return [dict(ts=1.0, freq_mhz=89.5, model="WXYZ", id="89.5", line="Song")]
    fn.decode = decode; monkeypatch.setitem(scanner.receivers.LISTENERS, "fm", [("radio", fn)])
    ctx = types.SimpleNamespace(pending=lambda: 0, submit=lambda f, *a: f(*a)); busy = [False]
    w = types.SimpleNamespace(settings=dict(listen_s=5), listen_state=dict(i=0, last=-1e9), db=db, dev="rtl0", rx=rx, ctx=ctx, wanted=lambda: busy[0])
    scanner.Worker.listen(w, ["fm"]); assert not ran                                     # its settings are missing: off
    w.settings.update(radio_s=12, radio_every_s=90); busy[0] = True; scanner.Worker.listen(w, ["fm"]); assert not ran
    busy[0] = False; scanner.Worker.listen(w, ["fm"]); scanner.Worker.listen_own(w, ["fm"]); assert ran == [12] and gains == [20.0]
    assert scanner.meta_get(db, "listen:rtl0:fm:radio") == dict(n=1) and scanner.meta_get(db, "listen:rtl0:fm:radio:decoded") == dict(d=1) and scanner.meta_get(db, "listen_stats")["rtl0:fm"]["decodes"] == 1
    assert db.execute("SELECT source, freq, model, dev_id FROM decodes").fetchall() == [("radio", 89.5, "WXYZ", "89.5")]
    scanner.meta_set(db, "listen_now", dict(band="fm", turns=3)); scanner.Worker.listen(w, ["fm"]); assert len(ran) == 4 and not scanner.meta_get(db, "listen_now")


def test_live_while_listening():
    L = radio.Live(89.5, 240e3); z = fm_station(station_bits(repeat=3))
    for i in range(0, len(z), 32768): L.t = 0.0; L.feed(z[i:i + 32768])
    assert L.item["title"] == "WABC JAZZ 88" and L.due()["line"] == L.item["line"] and L.due() is None


def test_runs_on_a_pi5_and_a_pc_but_not_an_old_pi(monkeypatch):
    for model, want in (("Raspberry Pi 5 Model B", True), ("", True), ("Raspberry Pi 3 Model B", False)):
        monkeypatch.setattr(radio.usbutil, "pi_model", lambda: model); assert radio.available() is want


def test_the_fm_band_follows_the_location(monkeypatch):
    monkeypatch.setattr(radio, "US", True); monkeypatch.setattr(radio, "REGION", "")
    def us(home): radio.place(home); return radio.US
    assert us(None) and us((39.7, -105.0)) and us((53.5, -113.5)) and us((21.3, -157.9))
    assert not us((52.5, 13.4)) and radio.channels(0, 0)[:2] == [87.6, 87.7] and not us((-33.9, 151.2)) and not us((-23.5, -46.6))
    monkeypatch.setattr(radio, "REGION", "eu"); assert not us((39.7, -105.0))
    monkeypatch.setattr(radio, "REGION", "us"); assert us((52.5, 13.4))
