"""Lightning detection from synthetic I/Q: flashes are found, and what else makes impulses in a house isn't taken for one.
No storm was recorded for these: the flash is made to the published shape (a leader's impulses, then return strokes)."""
import json, time, types
import numpy as np
import pytest

from receivers import lightning as L

FS = 2.4e6


class Scene:
    def __init__(self, seconds=3, rms=4, seed=1):
        self.r = np.random.default_rng(seed); n = int(seconds * FS)
        self.x = ((self.r.standard_normal(n) + 1j * self.r.standard_normal(n)) * rms).astype(np.complex64)

    def imp(self, t, a, us=1.5):
        i, m = int(t * FS), max(2, int(us * 1e-6 * FS))
        if 0 <= i < len(self.x) - m: self.x[i:i + m] += (self.r.standard_normal(m) + 1j * self.r.standard_normal(m)) * a

    def flash(self, t0, a=60, strokes=4):
        r = self.r
        for u in t0 + np.sort(r.random(500)) ** 0.6 * 0.04: self.imp(u, a * r.lognormal(-0.7, 0.6))         # stepped leader
        t = t0 + 0.04
        for _ in range(strokes):
            for u in t + np.abs(r.normal(0, 4e-4, 300)): self.imp(u, a * r.lognormal(0.3, 0.6))             # return stroke
            for u in t + r.random(60) * 0.02: self.imp(u, a * r.lognormal(-0.5, 0.6))
            t += r.uniform(0.03, 0.09)

    def result(self, t0=1000.0, redraws=()):
        x = np.clip(np.round(self.x.real), -128, 127) + 1j * np.clip(np.round(self.x.imag), -128, 127)
        d = L.Detector(FS)
        for i in range(0, len(x), 131072): d.feed(x[i:i + 131072].astype(np.complex64))
        return d.result(t0, redraws)


@pytest.mark.parametrize("a", [100, 30, 12])
def test_a_flash_is_found_near_and_far(a):
    s = Scene(); s.flash(1.1, a); r = s.result()
    assert len(r["flashes"]) == 1, r
    f = r["flashes"][0]; assert abs(f["ts"] - 1001.1) < 0.05 and 0.05 < f["duration_s"] < 0.6 and f["impulses"] > 30


def test_two_flashes_are_two():
    s = Scene(); s.flash(0.5); s.flash(1.8); assert len(s.result()["flashes"]) == 2


def test_noise_and_a_transmitter_are_not_lightning():
    assert Scene().result() | dict(threshold_db=0) == dict(flashes=[], rejected={}, seconds=3.0, clipped_pct=0.0, busy_pct=0.0, threshold_db=0)
    s = Scene(); b = slice(int(1.0 * FS), int(1.3 * FS)); s.x[b] += (90 * np.exp(0.6j * np.arange(b.stop - b.start))).astype(np.complex64)
    assert not s.result()["flashes"]


def _switch(s): [s.imp(1 + u, 80) for u in s.r.random(150) * 0.006]
def _dimmer(s): [s.imp(k / 120 + j * 2e-5, 80) for k in range(360) for j in range(5)]
def _dimmer_briefly(s): [s.imp(1 + k / 120 + j * 2e-5, 80) for k in range(60) for j in range(5)]
def _motor(s): [s.imp(u, 80 * s.r.lognormal(0, 0.5)) for u in 0.3 + np.sort(s.r.random(6000)) * 2.4]
def _supply(s): [s.imp(1 + k / 300, 80) for k in range(90)]
def _fence(s): [s.imp(0.2 + k * 0.5 + u, 80) for k in range(6) for u in s.r.random(200) * 0.05]


@pytest.mark.parametrize("make", [_switch, _dimmer, _dimmer_briefly, _motor, _supply, _fence])
def test_household_impulses_are_not_lightning(make):
    s = Scene(); make(s); r = s.result(); assert not r["flashes"], r


def test_the_touchscreen_is_not_lightning():
    def drawn(even):
        s = Scene(); b = slice(int(1.2 * FS), int(1.3 * FS)); n = b.stop - b.start
        g = np.ones(n) if even else np.repeat(s.r.random(n // 2400 + 1) > 0.5, 2400)[:n] * np.repeat(s.r.lognormal(0, 0.6, n // 2400 + 1), 2400)[:n]
        s.x[b] += ((s.r.standard_normal(n) + 1j * s.r.standard_normal(n)) * 25 * g).astype(np.complex64); return s
    assert drawn(True).result()["rejected"] == {"solid block": 1}                      # even where nothing reported a redraw
    assert drawn(False).result()["flashes"]                                            # an uneven one passes for a flash ...
    assert drawn(False).result(redraws=[1001.2])["rejected"] == {"touchscreen": 1}     # ... unless the screen says when it drew


def test_storm_needs_more_than_one_flash():
    f = lambda t, turn, p=20: dict(ts=t, turn=turn, peak_db=p); now = 10000
    assert L.storm([], now) is None and L.storm([f(now - 3600, 1)], now) is None
    assert L.storm([f(now - 60, 1)], now)["level"] == "possible"
    assert L.storm([f(now - 60, 1), f(now - 59, 1), f(now - 58, 1)], now)["level"] == "possible"      # all in one turn
    s = L.storm([f(now - 600 + 60 * k, k, 12 + 2 * k) for k in range(8)], now)
    assert s["level"] == "likely" and s["n"] == 8 and "getting stronger" in s["line"]


class Rx:
    gain = 30
    def __init__(self, scene, loud_above=99):
        self.x, self.loud = scene.x, loud_above
        self.caps = types.SimpleNamespace(rates={2400000: 2.4e6, 250000: 250e3}, bw_max=1.92)
    def tune(self, f): self.fc = f; return f
    def set_gain(self, g): self.gain = g
    def set_bandwidth(self, b): pass
    def capture_iq(self, fc, rate, n=None, bw=None): return self.x[:n] * (10 if self.gain > self.loud else 1), 2.4e6, None
    def stream(self, fc, rate, seconds, chunk=131072):
        for i in range(0, len(self.x), chunk): yield self.x[i:i + chunk], None


def test_listener_turns_the_gain_down_and_reports_flashes(monkeypatch):
    from receivers import rtl433
    monkeypatch.setattr(rtl433, "fast", lambda: True)
    s = Scene(); s.flash(1.2, 40); rx = Rx(s, loud_above=36)
    got = L.listen(rx, "lightning", 3)
    assert rx.gain == 36 and rx.fc == 53.0 and len(got) == 1 and got[0]["freq_mhz"] == 53.0 and got[0]["impulses"] > 30


def test_it_listens_more_often_after_a_flash(tmp_path, monkeypatch):
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); db = scanner.open_db()
    assert L.every(db) == L.LISTEN_EVERY_S
    db.execute("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", (time.time() - 60, "rtl0", "lightning", "lightning", 53.0, "Lightning", "1", None, None, json.dumps(dict(peak_db=20))))
    assert L.every(db) == L.STORM_EVERY_S
    db.execute("UPDATE decodes SET ts = ts - 7200"); assert L.every(db) == L.LISTEN_EVERY_S


def test_lightning_has_its_own_turn_beside_rtl433(tmp_path, monkeypatch):
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "HUSH_LEAD_S", 0)
    clock = [1000.0]; monkeypatch.setattr(scanner.time, "monotonic", lambda: clock[0]); seen = []
    def turn(rx, b, s): seen.append(b); return []
    def own(rx, b, s): seen.append(b); return []
    own.every = lambda db: 120
    for b, fn in (("ism433", turn), ("ism915", turn), ("lightning", own)): monkeypatch.setitem(scanner.receivers.LISTENERS, b, [(b if fn is own else "rtl", fn)])
    w = types.SimpleNamespace(settings=dict(listen_s=1, listen_every_s=60), listen_state=dict(i=0, last=-1e9), db=scanner.open_db(), dev="rtl0",
                              rx=types.SimpleNamespace(gain=None, caps=types.SimpleNamespace(bw_max=2), set_bandwidth=lambda b: None))
    for _ in range(24): scanner.Worker.listen(w, ["ism433", "ism915", "lightning"]); clock[0] += 10
    assert seen.count("lightning") == 2 and seen.count("ism433") == 2 and seen.count("ism915") == 2, seen
