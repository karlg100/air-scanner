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


def test_a_weak_flash_is_found_between_the_computers_own_noise():
    def noisy():                                                       # USB frames: noise for 45% of every millisecond, 9 dB up
        s = Scene(); n = len(s.x); on = (np.arange(n) % 2400) < 1080
        s.x += ((s.r.standard_normal(n) + 1j * s.r.standard_normal(n)) * 12 * s.r.lognormal(0, 0.5, n // 40 + 1).repeat(40)[:n] * on).astype(np.complex64); return s
    s = noisy(); r = s.result(); assert not r["flashes"] and r["threshold_db"] < 11
    s = noisy(); s.flash(1.1, 14); assert len(s.result()["flashes"]) == 1


def _usb_runs(s):
    """As recorded beside a Pi 5: 10 to 20 ms in which impulses fill one part of every millisecond, and single ticks at one moment."""
    for a, ms, part in ((0.0, 12, .4), (0.05, 15, .5), (0.09, 10, .25), (0.16, 14, .45), (0.2, 2, .15), (0.25, 13, .4)):
        at = s.r.random() * 1e-3
        for k in range(ms):
            for u in s.r.random(20) * part * 1e-3: s.imp(1 + a + k * 1e-3 + at + u, 30)
    for k in (0, 4, 6, 10, 13, 14, 21, 22, 24): s.imp(2.0001 + k * 1e-3, 30)


def test_usb_transfers_that_come_and_go_are_not_lightning():
    s = Scene(); _usb_runs(s); r = s.result(); assert not r["flashes"], r


def test_two_short_lumps_are_not_lightning():
    s = Scene()
    for a in (0.0, 0.054):
        for u in s.r.random(100) * 5e-3: s.imp(1 + a + u, 30)
    r = s.result(); assert not r["flashes"], r


def test_a_flash_among_usb_transfers_is_still_found():
    s = Scene(); _usb_runs(s); s.flash(2.5, 40); r = s.result()
    assert len(r["flashes"]) == 1 and abs(r["flashes"][0]["ts"] - 1002.5) < 0.1, r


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


def test_single_impulses_strung_together_are_not_lightning():
    s = Scene()
    for k in range(12): s.imp(1 + k * 0.058 + s.r.random() * 0.02, 40)          # as heard live beside the Pi: one a millisecond, over 0.66 s
    r = s.result(); assert not r["flashes"] and r["rejected"], r


def test_the_last_turns_with_a_flash_are_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRSCAN_DB", str(tmp_path / "a.db")); raw = [np.full((4, 2), 128, np.uint8)] * 2
    for t in range(5): L.keep(raw, dict(ts=1e9 + t, fs=2.4e6))
    names = sorted(f.name for f in (tmp_path / "lightning").iterdir())
    assert len(names) == 2 * L.KEEP and names[-1].endswith("44.json") and (tmp_path / "lightning" / names[0]).stat().st_size == 16


def test_listener_turns_the_gain_down_and_reports_flashes(monkeypatch, tmp_path):
    monkeypatch.setenv("AIRSCAN_DB", str(tmp_path / "a.db"))
    from receivers import rtl433
    monkeypatch.setattr(rtl433, "fast", lambda: True)
    s = Scene(); s.flash(1.2, 40); rx = Rx(s, loud_above=36)
    got = L.listen(rx, "lightning", 3)
    assert rx.gain == 36 and rx.fc == 53.0 and len(got) == 1 and got[0]["freq_mhz"] == 53.0 and got[0]["impulses"] > 30


@pytest.fixture
def db(tmp_path, monkeypatch):
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); return scanner.open_db()


def _flash(ts, turn, p=20): return dict(ts=ts, turn=turn, peak_db=p, duration_s=0.3, impulses=400, bursts=4, freq_mhz=53.0)


def test_a_storm_is_one_thing_and_is_tagged_once_per_step(db):
    now = time.time(); events = lambda: [r[0] for r in db.execute("SELECT text FROM events ORDER BY id")]
    assert L.every(db, 120) == 120
    L.store(db, "rtl0", "lightning", []); assert not events()
    L.store(db, "rtl0", "lightning", [_flash(now - 300, 1)])
    assert L.every(db, 120) == L.STORM_EVERY_S and len(events()) == 1 and events()[0].startswith("Possible lightning")
    L.store(db, "rtl0", "lightning", [_flash(now - 200, 2), _flash(now - 199, 2)])
    L.store(db, "rtl0", "lightning", [_flash(now - 100, 3)])
    assert len(events()) == 2 and events()[1].startswith("Lightning likely nearby: 3 flashes")
    rows = db.execute("SELECT dev_id, source, model FROM decodes WHERE band = 'lightning'").fetchall()
    assert len(rows) == 4 and len({r[0] for r in rows}) == 1 and rows[0][1] == "lightning"
    db.execute("UPDATE decodes SET ts = ts - 7200"); assert L.every(db, 120) == 120
    L.store(db, "rtl0", "lightning", [_flash(now, 9)])
    assert len({r[0] for r in db.execute("SELECT dev_id FROM decodes")}) == 2 and events()[-1].startswith("Possible lightning")


def test_the_worker_lets_a_listener_choose_its_interval_and_store(db, monkeypatch):
    import scanner
    monkeypatch.setattr(scanner, "HUSH_LEAD_S", 0); clock = [1000.0]; monkeypatch.setattr(scanner.time, "monotonic", lambda: clock[0])
    seen = []; kept = []; every = [120]
    def own(rx, b, s): seen.append(clock[0]); return [dict(model="x")]
    own.schedule = ("lightning_s", "lightning_every_s"); own.every = lambda db, usual: min(usual, every[0]); own.store = lambda db, dev, b, decs, source: kept.append(decs)
    monkeypatch.setitem(scanner.receivers.LISTENERS, "lightning", [("lightning", own)])
    w = types.SimpleNamespace(settings=dict(lightning_s=1, lightning_every_s=120), listen_state=dict(i=0, last=-1e9), db=db, dev="rtl0", wanted=lambda: False,
                              rx=types.SimpleNamespace(gain=None, caps=types.SimpleNamespace(bw_max=2), set_bandwidth=lambda b: None))
    for _ in range(24): scanner.Worker.listen(w, ["lightning"]); clock[0] += 10
    assert len(seen) == 2 and len(kept) == 2
    every[0] = 20
    for _ in range(24): scanner.Worker.listen(w, ["lightning"]); clock[0] += 10
    assert len(seen) == 14
