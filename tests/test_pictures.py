"""The Pictures page: which kinds can be received here, and how each try ended."""
import json, sqlite3
import numpy as np
import antennas, imaging, media, pictures as P, recorder, web

RTL = {"rtl0": ("RTL-SDR", [(0.1, 1766)])}
C5 = {"sdr5": ("ESP32-C5", [(2200, 2650), (5150, 5900)])}
fit = lambda ant: (lambda d, lo, hi: antennas.fit(ant if d == "rtl0" else "wifi", lo, hi))


def by_kind(*a, **k): return {s["kind"]: s for s in P.sources(*a, **k)}


def test_what_can_be_received_depends_on_receivers_and_antenna():
    s = by_kind(RTL, C5, fit("uhf433"), {}, False)
    assert s["video"]["state"] == "ready" and s["wefax"]["state"] == s["sstv"]["state"] == "weak" and s["satellite"]["state"] == "no"
    assert any("SatDump" in n for n in s["satellite"]["need"])
    s = by_kind(RTL, {}, fit("longwire"), dict(sats=True), True, home=(40, -100))
    assert s["wefax"]["state"] == "ready" and not s["wefax"]["need"] and s["video"]["state"] == "no"
    up = by_kind({"rtl0": ("upconverter", [(0.1, 65)])}, {}, fit("longwire"), {}, False)["sstv"]
    assert (up["state"], up["mhz"], up["mode"]) == ("ready", 14.23, "usb") and s["sstv"]["mhz"] == 145.8
    assert by_kind({"r": ("no HF", [(24, 1766)])}, {}, fit("vhf"), {}, False)["wefax"]["state"] == "no"


def test_next_fax_start_goes_over_midnight():
    day = 1798243200                                                     # a UTC midnight
    assert P.next_start(day + 3600, ("02:30", "17:20")) == day + 9000 and P.next_start(day + 80000, ("02:30", "17:20")) == day + 86400 + 9000


def test_fax_station_follows_the_location():
    near = lambda *home: P.fax_near(home)[0]["name"]
    assert (near(40.0, -75.0), near(47.6, -122.3), near(52.5, 13.4), near(-33.9, 151.2), near(20.8, -156.3)) == ("Boston", "Point Reyes", "Pinneberg", "Charleville", "Honolulu")
    at = lambda home: by_kind(RTL, {}, fit("longwire"), {}, False, now=1798243200, home=home)["wefax"]
    assert at((52.5, 13.4))["next"]["name"] == "Pinneberg" and at((52.5, 13.4))["next"]["at"] == 1798243200 + 4.5 * 3600 and not at((52.5, 13.4))["need"]
    assert at(None)["next"] is None and "location" in at(None)["need"][0]                # not known: none is suggested
    L = recorder.presets((52.5, 13.4)); assert L[0]["label"] == "Germany: DDK Pinneberg 7880 kHz" and len(L) == len(P.FAX) + 1 == len(recorder.presets())
    assert {round(p["mhz"] * 1000 + 1.9, 1) for p in L[:-1]} <= {round(f, 1) for _n, f in media.FAX}


def test_tries_are_kept_newest_first(tmp_path):
    c = sqlite3.connect(tmp_path / "x.db"); c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    for i in range(P.KEEP + 5): P.note(c, kind="wefax", mhz=6.3386, got=0, why=str(i))
    t = P.tries(dict(c.execute("SELECT key, value FROM meta")))
    assert len(t) == P.KEEP and t[0]["why"] == str(P.KEEP + 4) and t[0]["ts"]


def test_reasons_name_what_was_missing(tmp_path):
    d = imaging.Decoder("auto", str(tmp_path), "t", 6.3386); d.feed(np.random.default_rng(0).integers(-3000, 3000, 60000).astype(np.int16)); d.close()
    assert not d.toned and not d.began
    assert "no fax tones" in P.why_none("wefax", 6.3386, 1200) and "20 minutes" in P.why_none("wefax", 6.3386, 1200)
    assert "SSTV" in P.why_none("sstv", 145.8, 40) and "shortwave" not in P.why_none("sstv", 145.8, 40)
    assert "start tone was heard" in P.why_none("wefax", 6.3, 60, tone=True)


def on_air(pcm, mode, snr_db=15, seed=0):
    """The I/Q a receiver tuned `offset` below the station gets when it sends this sound, by FM or in the upper sideband."""
    import audio as A
    r = np.random.default_rng(seed); a = pcm / 32768.0; up = A.FS_IN // A.FS_AUDIO
    if mode == "nfm": z = np.exp(2j * np.pi * 3000 / A.FS_IN * np.cumsum(np.repeat(a / 0.4, up)))
    else:
        S = np.fft.fft(a); S[len(S) // 2:] = 0; z = np.fft.ifft(S) * 2; t = np.arange(len(a) * up) / up
        z = np.interp(t, np.arange(len(a)), z.real) + 1j * np.interp(t, np.arange(len(a)), z.imag)
    z = z * np.exp(2j * np.pi * A.MODES[mode]["offset"] / A.FS_IN * np.arange(len(z))) * 0.2
    n = 0.2 * 10 ** (-snr_db / 20) * np.sqrt(A.FS_IN / 6400 / 2)                      # noise power in a voice channel
    return (z + n * (r.normal(size=len(z)) + 1j * r.normal(size=len(z)))).astype(np.complex64)


def test_from_the_air_to_the_page(tmp_path, monkeypatch):
    """A listening session on a sent SSTV picture leaves it on the Pictures page, also when tuned in late; noise leaves a reason."""
    import socket, time
    from types import SimpleNamespace
    import audio as A, scanner
    from test_imaging import sstv_audio, read_png, check_bars
    db_path = str(tmp_path / "t.db"); img = str(tmp_path / "images"); monkeypatch.setenv("AIRSCAN_AUDIO_PORT", "9")
    monkeypatch.setattr(scanner, "DB_PATH", db_path); monkeypatch.setattr(web, "DB_PATH", db_path)
    monkeypatch.setattr(scanner, "IMG_DIR", img); monkeypatch.setattr(web, "IMG_DIR", img)
    db = scanner.open_db(); pcm = sstv_audio(8)[0]; late = pcm[int(9 * A.FS_AUDIO):]
    for i, (mode, mhz, x) in enumerate([("nfm", 145.8, on_air(pcm, "nfm")), ("usb", 14.23, on_air(late, "usb")), ("usb", 14.23, on_air(late[:200000] * 0, "usb"))]):
        class Rx:
            caps = SimpleNamespace(rates={A.RATE_CODE: A.FS_IN})
            def stream(self, fc, rate, secs, chunk):
                assert abs(fc - (mhz - A.MODES[mode]["offset"] / 1e6)) < 1e-9
                for k in range(0, len(x), chunk): yield x[k:k + chunk], None
        a = dict(id=f"s{i}", rx="rtl0", mhz=mhz, mode=mode, decoder="sstv", until=time.time() + 600); scanner.meta_set(db, "audio", a)
        scanner.Worker.run_audio(SimpleNamespace(rx=Rx(), dev="rtl0", db=db, stop=False, state=lambda *a, **k: None), a)
    p = web.pictures_page()
    assert [(t["got"], t["mhz"]) for t in p["tries"]] == [(0, 14.23), (1, 14.23), (1, 145.8)] and "noise" in p["tries"][0]["why"]
    assert sorted(m["mhz"] for m in p["pictures"]) == [14.23, 145.8] and all(m["mode"] == "Robot 36" and m["ready"] for m in p["pictures"])
    for m in p["pictures"]: check_bars(read_png(f"{img}/{m['file']}"), 320)
