"""A still picture from analog video: the decoder on simulated cameras, and the way through the scanner."""
import sqlite3
from types import SimpleNamespace
import numpy as np
import pytest
import scanner, video_tx as tx, videostill
from conftest import AtOnce

FS = 20e6


def likeness(pic, standard="NTSC", moving=0):
    """How alike the picture and the scene are, 1 at best; for a moving scene, at the best of all places it was."""
    a = videostill._blocks(pic.astype(float)); h, w = pic.shape
    return max(np.corrcoef(a.ravel(), videostill._blocks(tx.scene(h, w, s)).ravel())[0, 1] for s in (np.arange(0, 12) * moving if moving else [0]))


def received(standard="NTSC", emph=False, seconds=0.15, ppm=0, moving=0, interlaced=True, **air):
    v = tx.composite(standard, seconds, FS, ppm, moving, interlaced)
    return tx.pieces(tx.on_air(tx.emphasised(v, FS, standard) if emph else v, FS, **air))


@pytest.mark.parametrize("standard,kw", [("NTSC", dict(snr_db=8, seconds=0.25)), ("PAL", dict(ppm=-300, emph=True)), ("NTSC", dict(inverted=True, ppm=400, off=-1.5))])
def test_a_camera_gives_its_picture(standard, kw):
    r = videostill.decode(received(standard, **kw), FS); S = videostill.STANDARDS[standard]
    assert r["found"] and r["standard"] == standard and r["interlaced"] and r["emphasis"] == bool(kw.get("emph")) and r["inverted"] == bool(kw.get("inverted")) and not r["moving"]
    assert abs(r["line_hz"] * S["line"] * (1 + kw.get("ppm", 0) * 1e-6) / 1e6 - 1) < 2e-5
    assert r["picture"].shape == (S["rows"], S["width"]) and r["covered_pct"] > (99 if kw.get("seconds") else 70) and likeness(r["picture"]) > 0.97


def test_a_picture_without_interlace():
    r = videostill.decode(received(interlaced=False, ppm=150), FS)
    assert r["found"] and not r["interlaced"] and r["covered_pct"] > 95 and likeness(r["picture"]) > 0.97


def test_a_moving_scene_uses_fewer_fields():
    r = videostill.decode(received(moving=0.012), FS)
    assert r["found"] and r["moving"] and r["fields"] <= 4 and likeness(r["picture"], moving=0.012) > 0.9


def test_nothing_else_becomes_a_picture():
    r = np.random.default_rng(3); n = int(0.15 * FS); x = 3 * (r.standard_normal(n) + 1j * r.standard_normal(n)); i8 = lambda x: np.clip(np.round(np.stack([x.real, x.imag], 1)), -127, 127).astype(np.int8)
    assert "no TV lines" in videostill.decode(tx.pieces(i8(x)), FS)["why"]
    b = x.copy()
    for at in range(0, n - 4000, 9000): b[at:at + 3000] *= 12                      # bursts of wide noise, as Wi-Fi's
    assert not videostill.decode(tx.pieces(i8(b)), FS)["found"]
    t = np.arange(n) / FS; saw = (t * 15734.3) % 1.0                                   # repeats at the line rate, but has no fields
    y = videostill.decode(tx.pieces(i8(40 * np.exp(2j * np.pi * np.cumsum(4e6 * (saw - 0.5)) / FS) + x / 3)), FS)
    assert not y["found"] and "no vertical sync" in y["why"]
    assert "too short" in videostill.decode(tx.pieces(i8(x[:200000])), FS)["why"] and not videostill.decode([], FS)["found"]


@pytest.mark.parametrize("camera", [True, False])
def test_the_whole_way_through_the_scanner(tmp_path, monkeypatch, camera):
    import web
    monkeypatch.setattr(web, "IQ_DIR", str(tmp_path)); monkeypatch.setattr(scanner, "IQ_DIR", str(tmp_path)); monkeypatch.setattr(scanner, "IMG_DIR", str(tmp_path / "img")); monkeypatch.setattr(web, "IMG_DIR", str(tmp_path / "img"))
    dbp = str(tmp_path / "a.db"); monkeypatch.setattr(scanner, "DB_PATH", dbp); db = sqlite3.connect(dbp)
    db.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    monkeypatch.setattr(web, "db_rw", lambda change=False: sqlite3.connect(dbp)); monkeypatch.setattr(web, "db", lambda: sqlite3.connect(dbp)); monkeypatch.setattr(web, "_load_rx", lambda m: None); monkeypatch.setattr(web.BD, "read_assign", lambda m: {})
    monkeypatch.setattr(web.BD, "RECEIVERS", dict(sdr5=dict(name="ESP32-C5", rx=[(2200, 2650), (5150, 5900)], features=["gapfree"], bw_max=48)))
    with pytest.raises(ValueError, match="takes an ESP32-C5"): web.video_still(dict(mhz=1200))
    q = web.video_still(dict(mhz=5895, by="page")); assert q["still"] and q["squelch_db"] == 0 and q["device"] == "sdr5" and "program" not in q      # its upper edge is past the range's end
    calls = []; n = int(0.15 * FS); r = np.random.default_rng(1); quiet = r.integers(-4, 5, (n, 2)).astype(np.int8)
    sent = received() if camera else tx.pieces(quiet)
    def record(code, seconds, squelch_db=6, keep_going=None, **kw):
        calls.append((code, seconds, squelch_db)); ref = len(calls) == 1
        return ([(0, quiet[:100000])] if ref else sent), dict(fs=FS, ts=1e9, samples=n, lost=0 if ref else n * 5 // 8, full_from=None if ref else 3072, squelch_db=squelch_db, bits=8, ended="")
    from receivers.base import Receiver
    rx = SimpleNamespace(caps=SimpleNamespace(rates={2: 20e6, 3: 10e6, 4: 8e6}, bw_max=48, bw_min=11, chip="ESP32-C5", features={"gapfree"}), record=record, set_bandwidth=lambda b: None, tune=lambda f: f, gain=65)
    rx.slow_plan = lambda lo, hi, m: Receiver.slow_plan(rx, lo, hi, m)
    monkeypatch.setattr(scanner, "pool", lambda: None); monkeypatch.setitem(scanner._POOL, "ex", AtOnce()); monkeypatch.setitem(scanner._POOL, "pending", [])
    w = scanner.Worker.__new__(scanner.Worker); w.rx = rx; w.drv = SimpleNamespace(title="ESP-SDR"); w.stop = False; w.dev = "sdr5"; w.db = db
    assert w.run_iq(q) and calls[1] == (2, 0.25, 0)
    s = web.iq_list()["sessions"][0]; res = web.iq_result(q["id"]); pics = web.pictures()["pictures"]
    assert s["still"]["found"] is camera and res["fc"] == 5895 and "picture" not in res["still"]
    if camera: assert res["verdict"]["conf"] == "decoded" and pics[0]["ready"] and pics[0]["kind"] == "video" and pics[0]["mhz"] == 5895 and pics[0]["file"] == s["still"]["file"]
    else: assert not pics and s["still"]["why"]
