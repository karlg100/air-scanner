"""Follow mode against a simulated band: voices with tones, a digital channel, noise, on a sample-accurate clock."""
import types
import numpy as np
import pytest
import audio, follow as F
import radio_tx as TX

FS = F.FS


def voice(n, fs, tone=None, seed=0):
    """Speech-like discriminator signal (Hz of deviation): a wandering buzz with syllables, plus a CTCSS tone."""
    t = np.arange(n) / fs; f0 = 125 + 25 * np.sin(2 * np.pi * 0.7 * t + seed); ph = 2 * np.pi * np.cumsum(f0) / fs
    s = sum(np.sin(k * ph) * a for k, a in ((1, .3), (3, .5), (5, .7), (8, .5), (12, .3))) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)) * 1100
    return s + (600 * np.sin(2 * np.pi * tone * t) if tone else 0)


class Rx:
    """A dongle on a scene of (MHz, start s, end s, signal(n, fs)); its clock is the samples read."""
    def __init__(self, scene, snr=25):
        self.caps = types.SimpleNamespace(rates={2400000: 2.4e6, 250000: 250e3}); self.t = 0.0; self.scene = scene; self.rng = np.random.default_rng(3); self.amp = 10 ** (snr / 20)
        self.S = [(f, a, b, np.cumsum(g(int((b - a) * 1.2e5), 1.2e5)) / 1.2e5) for f, a, b, g in scene]

    def _x(self, fc, fs, n):
        t = self.t + np.arange(n) / fs; self.t += n / fs
        x = (self.rng.normal(size=n) + 1j * self.rng.normal(size=n)) * np.sqrt(fs / 12.5e3 / 2)          # noise power 1 per 12.5 kHz
        for f, a, b, ph in self.S:
            on = (t >= a) & (t < b)
            if not on.any() or abs(f - fc) * 1e6 > fs / 2: continue
            p = np.interp((t[on] - a) * 1.2e5, np.arange(len(ph)), ph)
            x[on] += self.amp * np.exp(2j * np.pi * (p + (f - fc) * 1e6 * t[on]))
        return x.astype(np.complex64)

    def capture_iq(self, fc, rate, n=None): x = self._x(fc, self.caps.rates[rate], n); self.t += 0.01; return x, self.caps.rates[rate], None

    def stream(self, fc, rate, seconds, chunk=8192):
        self.t += 0.05
        while True: yield self._x(fc, self.caps.rates[rate], chunk), None


def follow(scene, chans, secs, **k):
    rx = Rx(scene); out, calls, states = [], [], []
    fo = F.Follower(rx, lambda: chans, out.append, calls.append, lambda **s: states.append(s), stop=lambda: rx.t > secs, **k)
    clock = fo.rest; fo.away = {}; F_time = types.SimpleNamespace(monotonic=lambda: rx.t, time=lambda: rx.t, sleep=lambda s: None)
    old, F.time = F.time, F_time
    try: fo.run()
    finally: F.time = old
    return (np.concatenate(out) if out else np.zeros(0, np.int16)), calls, states


CH = [dict(mhz=155.1, name="Police", modes="a"), dict(mhz=155.9, name="EMS", modes="a"), dict(mhz=453.8, name="Fire", modes="a")]


def test_it_moves_to_whoever_talks_and_names_the_tone():
    pcm, calls, states = follow([(155.1, 0.5, 4, lambda n, fs: voice(n, fs, 94.8)), (453.8, 8, 12, lambda n, fs: voice(n, fs, 151.4)), (155.9, 16, 18, voice)], CH, 22)
    assert [(c["mhz"], c["tone"], c["kind"]) for c in calls] == [(155.1, 94.8, "analog"), (453.8, 151.4, "analog"), (155.9, None, "analog")]
    assert 3.0 < calls[0]["secs"] < 3.6 and calls[0]["start"] < 0.9                 # little is lost at the start
    assert np.abs(pcm).max() > 8000 and {"playing", "scanning"} <= {s["state"] for s in states}
    x = pcm[FS_i(0.5):FS_i(2.5)].astype(float); S = np.abs(np.fft.rfft(x * np.hanning(len(x)))); f = np.fft.rfftfreq(len(x), 1 / FS)
    assert S[(f > 90) & (f < 100)].max() < 0.1 * S.max()                            # the tone itself isn't heard


def FS_i(s): return int(s * FS)


def test_tone_filter():
    ch = [dict(mhz=155.1, name="Ours", modes="a", tones={94.8})]
    pcm, calls, _ = follow([(155.1, 0.5, 4, lambda n, fs: voice(n, fs, 94.8)), (155.1, 12, 15, lambda n, fs: voice(n, fs, 127.3))], ch, 19)
    assert calls[0]["played"] and calls[0]["tone"] == 94.8 and any(c["tone"] == 127.3 and not c["played"] for c in calls[1:])
    assert 5 * FS < len(pcm) < 7 * FS                                               # the call and its hang time, from its first word


def on_air(levels, kind):
    def g(n, fs): x = TX.modulate(levels, fs, kind); return np.r_[x, np.zeros(max(0, n - len(x)))][:n]
    return g


VOWEL, F0 = TX.vowel(108)


def test_p25_is_played_with_who_is_talking():
    ch = [dict(mhz=155.1, name="Next town", modes="p")]
    pcm, calls, states = follow([(155.1, 0.5, 2.8, on_air(TX.p25_call(0x37F, 1001, 4021, VOWEL), "p25"))], ch, 7)
    assert [(c["kind"], c["played"], c["why"]) for c in calls] == [("P25", True, "end")]
    i = calls[0]["info"]; assert (i["nac"], i["tg"], i["unit"], i["enc"]) == ("37F", 1001, 4021, False)
    said = np.abs(pcm).reshape(-1, 64).max(1) > 300; assert 1.7 < np.ptp(np.flatnonzero(said)) * 64 / FS < 2.3 and any(s.get("info", {}) and s["info"].get("unit") == 4021 for s in states)
    x = pcm[FS_i(0.6):FS_i(1.6)].astype(float); S = np.abs(np.fft.rfft(x * np.hanning(len(x)))); f = np.fft.rfftfreq(len(x), 1 / FS)
    assert abs(f[np.argmax(S)] - 5 * F0) < 5 and np.abs(pcm).max() > 8000             # the vowel's strongest harmonic, at its own pitch


def test_digital_that_cannot_be_played_is_logged_and_left():
    ch = [dict(mhz=155.1, name="Both", modes="apm")]
    for lv, kind, why in ((TX.p25_call(0x37F, 1001, 4021, VOWEL, alg=0x84), "p25", "encrypted"), (TX.dmr_call(91, 3101, frames=6), "dmr", "digital")):
        pcm, calls, _ = follow([(155.1, 0.5, 2.8, on_air(lv, kind))], ch, 6)
        assert calls and calls[0]["kind"] == kind.upper() and calls[0]["why"] == why and calls[0]["info"]["unit"] in (4021, 3101) and len(pcm) == 0
    ctl = TX.p25_control(0x1C2, [(0x3B, 0xBEE00 << 36 | 0x1A2 << 24), (0x3A, 2 << 32 | 7 << 24)]) * 45
    pcm, calls, _ = follow([(155.1, 0.2, 3.5, on_air(ctl, "p25"))], ch, 9)
    assert [(c["why"], c["info"]["system"], c["info"]["site"]) for c in calls] == [("control", "BEE00-1A2", "2-7")] and len(pcm) == 0
    s = F.SyncDetector(); s.feed(voice(int(20 * FS), FS, 94.8) / 5000); assert s.kind is None
    rng = np.random.default_rng(0); s.feed(rng.normal(size=int(20 * FS))); assert s.kind is None


def test_noise_and_skip():
    noise = lambda n, fs: np.random.default_rng(1).normal(size=n) * 60000
    pcm, calls, _ = follow([(155.1, 0, 12, noise)], CH[:1], 12); assert not calls and len(pcm) == 0
    k = {"n": 0}
    def skip(): k["n"] += 1; return k["n"] > 30
    pcm, calls, _ = follow([(155.1, 0.2, 20, voice)], CH[:1], 20, skip=skip); assert [c["why"] for c in calls] == ["skipped"] and len(pcm) < 2 * FS


def test_tones():
    for t in (67.0, 69.3, 94.8, 151.4, 203.5, 254.1):
        d = F.ToneDetector(); y = voice(int(2 * FS), FS, t, seed=2) / 5000
        for i in range(0, len(y), 1024): d.feed(y[i:i + 1024])
        assert d.tone == t
    assert F.tone_value("94.8 PL") == 94.8 and F.tone_value("293 NAC") is None and F.tone_value("023 DPL") is None and F.tone_value("") is None


def test_groups():
    g = F.groups([154.055, 155.58, 156.18, 453.8375, 483.15], 2.4e6)
    assert [len(x) for _, x in g] == [2, 1, 1, 1] and all(abs(f - c) >= 0.03 and abs(f - c) < 1.05 for c, x in g for f in x)


def test_end_to_end(tmp_path):
    """The real supervisor and web server with the simulated receiver: pick a channel, follow it, hear it, read the call log."""
    import json, os, socket, subprocess, sys, time, urllib.request
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    free = lambda k: (lambda s: (s.bind(("127.0.0.1", 0)), s.getsockname()[1], s.close())[1])(socket.socket(socket.AF_INET, k))
    port = free(socket.SOCK_STREAM); url = f"http://127.0.0.1:{port}/api/"
    env = dict(os.environ, AIRSCAN_DB=str(tmp_path / "a.db"), AIRSCAN_SIM="1", AIRSCAN_DRIVERS="sim", AIRSCAN_DISCOVER_S="1", AIRSCAN_MIN_CYCLE_S="1",
               AIRSCAN_HTTP_PORT=str(port), AIRSCAN_AUDIO_PORT=str(free(socket.SOCK_DGRAM)), AIRSCAN_PLUGIN_DIR=str(tmp_path / "none"))
    procs = [subprocess.Popen([sys.executable, os.path.join(root, f)], env=env, cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for f in ("rxd.py", "web.py")]
    get = lambda p: json.load(urllib.request.urlopen(url + p, timeout=30))
    post = lambda p, b: json.load(urllib.request.urlopen(urllib.request.Request(url + p, data=json.dumps(b).encode(), headers={"Content-Type": "application/json"}), timeout=30))
    def until(f, s=60):
        end = time.time() + s
        while time.time() < end:
            try:
                r = f()
                if r: return r
            except (OSError, KeyError, TypeError): pass
            time.sleep(0.5)
        pytest.fail("timed out")
    try:
        until(lambda: any(d["id"] == "sim0" and d["state"] == "ok" for d in get("hw?force=1")["devices"]))
        post("channels/add", dict(mhz=155.1, agency="Sim Police", cat="police", tone="94.8")); post("channels/add", dict(mhz=155.1, agency="Next Town", cat="police", tone="127.3"))
        post("channels/add", dict(mhz=453.8, agency="Sim Fire", cat="fire"))
        s = post("audio/start", dict(mode="follow")); r = urllib.request.urlopen(url + f"audio/stream?id={s['id']}", timeout=60)
        st = until(lambda: (lambda f: f["state"] if f["state"]["state"] == "playing" and f["state"].get("tone") else None)(get("channels")["following"]))
        assert st["name"] == "Sim Police" and st["mhz"] == 155.1                       # not Next Town, which shares it: the tone says so
        assert any(np.abs(np.frombuffer(r.read(31250), np.int16)).max() > 3000 for _ in range(40))      # silence first, then the call
        call = until(lambda: [k for k in get("channels")["calls"] if k["tone"]])[0]          # (one caught at its very end has no tone)
        # the simulated caller runs on the clock, so following may start late in a call: 0.8 s is the least that can show a tone
        assert call["name"] == "Sim Police" and call["tone"] == 94.8 and 0.8 <= call["secs"] < 5 and call["played"]
        ch = get("channels")["selected"]; assert next(c for c in ch if c["agency"] == "Sim Police")["tones"][0][0] == 94.8
        r.close(); post("audio/stop", {}); until(lambda: get("channels")["following"] is None and get("audio")["active"] is False)
        # stopping in the middle of a call still logs it
        n = len(get("channels")["calls"]); post("audio/start", dict(mode="follow", quiet=True, minutes=5))
        until(lambda: (get("channels")["following"]["state"] or {}).get("tone")); post("audio/stop", {}); until(lambda: len(get("channels")["calls"]) > n, 20)
        n = len(get("channels")["calls"]); post("audio/start", dict(mode="follow", quiet=True, minutes=5)); until(lambda: len(get("channels")["calls"]) > n)
        post("audio/skip", {}); post("audio/stop", {})
    finally:
        for p in procs: p.terminate()
        for p in procs: p.wait(timeout=20)
