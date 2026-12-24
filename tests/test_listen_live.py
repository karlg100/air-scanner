"""Listen live on a sensor band: a press anywhere in a gapless stream is decoded and stored while listening goes on."""
import json, sqlite3, threading, time, types
import numpy as np
import pytest

import scanner
from receivers import rtl433
from test_fixed_code import FS, need_rtl433, on_air


class Rx:
    gain, tuned = 30.0, None
    caps = types.SimpleNamespace(rates={250000: 250e3, 1024000: 1.024e6}, bw_max=1.9)
    def set_gain(self, g): self.gain = g
    def tune(self, f): self.tuned = f; return f
    def __init__(self, x): self.x = x
    def stream(self, fc, rate, seconds, chunk=65536):
        for i in range(0, 10 ** 10, chunk): time.sleep(0.02); k = i % (len(self.x) - chunk); yield self.x[k:k + chunk], None


@need_rtl433
def test_a_press_is_stored_while_listening(tmp_path, monkeypatch):
    p = str(tmp_path / "s.db"); monkeypatch.setattr(scanner, "DB_PATH", p); monkeypatch.setattr(scanner, "SENSOR_LIVE_S", 2.0)
    held = []; monkeypatch.setattr(scanner.screenctl, "hold", lambda *a: held.append(1)); monkeypatch.setattr(scanner.screenctl, "release", lambda *a: held.append(0))
    db = scanner.open_db(); a = dict(id="s1", rx="rtl0", mhz=433.92, band="ism433", mode="sensors", until=time.time() + 60); scanner.meta_set(db, "audio", a)
    w = types.SimpleNamespace(rx=Rx(on_air()), settings={}, dev="rtl0", db=db, stop=False, state=lambda *_, **k: None); seen = []
    def end():
        c = sqlite3.connect(p, timeout=10); t = time.time()
        while time.time() - t < 15 and not seen: time.sleep(0.2); seen.extend(c.execute("SELECT model, dev_id FROM decodes").fetchall())     # there before it's stopped
        c.execute("DELETE FROM meta WHERE key = 'audio'"); c.commit(); c.close()
    th = threading.Thread(target=end); th.start(); scanner.Worker.run_sensors(w, a); th.join()
    assert set(seen) == {("Generic-Remote", str(0xA5C3))}
    assert w.rx.gain == 30.0 and w.rx.tuned == 433.92 and held[0] == 1 and held[-1] == 0
    st = scanner.meta_get(db, "audio_state"); assert st["state"] == "stopped" and st["messages"] >= 1
    assert scanner.meta_get(db, "listen_stats")["rtl0:ism433"]["secs"] >= 2


@need_rtl433
def test_a_press_across_the_cut_is_kept_whole(tmp_path, monkeypatch):
    p = str(tmp_path / "s.db"); monkeypatch.setattr(scanner, "DB_PATH", p); monkeypatch.setattr(scanner, "SENSOR_LIVE_S", 2.0); cuts, sizes = [], []
    press = on_air(repeats=5); quiet = on_air(amp=0, repeats=80)[:int(1.9 * FS)]             # the press runs from 2.10 to 2.23 s, over the end of the first 2 s of blocks (2.16)
    x = np.concatenate([quiet, press, on_air(amp=0, repeats=200)]); real = rtl433.decode_stream
    monkeypatch.setattr(rtl433, "decode_stream", lambda blocks, *a, **k: cuts.append(real(blocks, *a, **k)) or cuts[-1])
    class Once(Rx):
        def stream(self, fc, rate, seconds, chunk=65536):
            sizes.append(chunk)
            for i in range(0, len(self.x) - chunk, chunk): yield self.x[i:i + chunk], None
    db = scanner.open_db(); a = dict(id="s1", rx="rtl0", mhz=433.92, band="ism433", mode="sensors", until=time.time() + 60); scanner.meta_set(db, "audio", a)
    w = types.SimpleNamespace(rx=Once(x), settings={}, dev="rtl0", db=db, stop=False, state=lambda *_, **k: None); scanner.Worker.run_sensors(w, a)
    assert [d["id"] for c in cuts for d in c] == [0xA5C3] and sizes[0] % 256 == 0


def test_where_a_stream_can_be_cut():
    rng = np.random.default_rng(1); n = rng.exponential(1, 3000) * 0.1 + 1
    assert rtl433.quiet_end(n) and not rtl433.quiet_end(np.r_[n, 50, n[:20]]) and rtl433.quiet_end(np.r_[n, 50, n[:200]]) and not rtl433.quiet_end(n[:50])


def test_the_live_bands_need_only_one_window():
    for b in rtl433.LIVE: assert len(rtl433.LISTEN[b]) == 1 and rtl433.live_window(Rx(None), b)[0] == rtl433.LISTEN[b][0][0]


def test_starting_it_from_the_page(tmp_path, monkeypatch):
    import web
    monkeypatch.setattr(web, "DB", str(tmp_path / "w.db"), raising=False); got = []
    monkeypatch.setattr(web, "audio_receivers", lambda f: ["rtl0"]); monkeypatch.setattr(rtl433, "available", lambda: True)
    monkeypatch.setattr(web, "db", lambda: sqlite3.connect(":memory:").execute("CREATE TABLE meta (key, value)").connection)
    monkeypatch.setattr(web, "_audio_meta", lambda c=None: (None, None)); monkeypatch.setattr(web, "_audio_request", lambda r, f=False: got.append(r))
    r = web.audio_start(dict(mode="sensors", band="ism433")); assert got[0]["mhz"] == 433.92 and r["rx"] == "rtl0" and not r["quiet"]
    assert web.audio_start(dict(mode="sensors", band="ism315", minutes=5))["until"] > time.time() + 290
    with pytest.raises(ValueError, match="band"): web.audio_start(dict(mode="sensors", band="ism915"))
    monkeypatch.setattr(web, "_audio_meta", lambda c=None: (dict(mode="wfm", until=time.time() + 60), None))
    with pytest.raises(ValueError, match="in use"): web.audio_start(dict(mode="sensors", band="ism433"))
