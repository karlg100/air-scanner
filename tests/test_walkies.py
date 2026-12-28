"""Walkie-talkies: the channels, the privacy codes, scanning with recordings, and the page's requests."""
import json, os, sqlite3, time, types, wave
import numpy as np
import pytest
import follow as F, walkies as W
from test_follow import Rx, voice, FS


def dcs_signal(code, n, fs, dev=600):
    b = [1 if F.dcs_word(code) >> i & 1 else -1 for i in range(23)]
    return dev * np.array(b)[(np.arange(n) / fs * 134.4).astype(int) % 23]


def scan(scene, chans, secs, tmp, **k):
    """Follow mode as scanner.run_follow wires it, on the simulated band."""
    rx = Rx(scene); src = W.Source(str(tmp)); src.L = chans; calls, states = [], []
    def on_call(c):
        src.ended(c); calls.append(c)
    fo = F.Follower(rx, lambda: src.chans(lambda f: True), src.audio, on_call, lambda **s: states.append(s), stop=lambda: rx.t > secs, on_drop=src.drop, **src.options)
    old, F.time = F.time, types.SimpleNamespace(monotonic=lambda: rx.t, time=lambda: rx.t, sleep=lambda s: None)
    try: fo.run()
    finally: F.time = old
    return calls, states, src


def test_channel_plan():
    ch = {c["name"]: c["mhz"] for c in W.channels(None) if c["group"] == "frs"}
    assert len(ch) == 22 and (ch["Channel 1"], ch["Channel 7"], ch["Channel 8"], ch["Channel 14"], ch["Channel 15"], ch["Channel 22"]) == (462.5625, 462.7125, 467.5625, 467.7125, 462.55, 462.725)
    all_ = W.channels(None, every=True); assert len({c["mhz"] for c in all_}) == len(all_)
    import bands as BD
    for c in all_:                                                                  # the band table names them the same
        if c["group"] == "frs": assert any(lo <= c["mhz"] <= hi and n.endswith("channel " + c["name"].split()[1]) for lo, hi, n, _ in BD.BANDS["frs"]["known"][:22]), c


def test_settings():
    s = W.change(None, dict(group="ham", on=True)); s = W.change(s, dict(group="murs", on=False)); s = W.change(s, dict(mhz=462.5625, mute=True)); s = W.change(s, dict(add="462.6", name=" Our  shop "))
    v = W.settings(s); assert "ham" in v["groups"] and "murs" not in v["groups"] and v["muted"] == [462.5625] and v["record"]
    c = {x["mhz"]: x for x in W.channels(s)}; assert c[462.6]["name"] == "Our shop" and c[462.5625]["muted"] and 151.82 not in c and 146.52 in c
    s = W.change(W.change(W.change(s, dict(remove=462.6)), dict(mhz=462.5625, mute=False)), dict(record=False)); v = W.settings(s); assert not v["extra"] and not v["muted"] and not v["record"]
    for bad in (dict(group="x"), dict(add="abc"), dict(add=5000), dict(add="nan")):
        with pytest.raises(ValueError): W.change(s, bad)


def test_privacy_codes():
    assert len(W.NUMBERED) == 38 and (W.NUMBERED[0], W.NUMBERED[1], W.NUMBERED[11], W.NUMBERED[37]) == (67.0, 71.9, 100.0, 250.3) and len(W.code_list()) == len(F.CTCSS) + 83
    assert [W.code_value(x) for x in ("67", "67.0 Hz", "DCS 23", "d023n", "")] == [67.0, 67.0, "023", "023", None] and all(W.code_key(W.code_value(v)) == v for v, _ in W.code_list())
    assert W.code(None, "065") == "DCS 065 (no. 10)" and ["DCS 065", "DCS 065 (no. 10)"] in W.code_list()          # as a real radio numbers it
    for bad in ("68", "DCS 999", "hello"):
        with pytest.raises(ValueError): W.code_value(bad)
    s = W.change(W.change(None, dict(mhz=462.5625, code="67.0")), dict(mhz=462.5625, code="DCS 132")); src = W.Source("x"); src.L = W.channels(s)
    assert {c["mhz"]: c["tones"] for c in src.chans(lambda f: True)}[462.5625] == {67.0, "132"}
    s = W.change(s, dict(mhz=462.5625, code="67.0", on=False)); assert W.settings(s)["codes"] == {"462.56250": ["DCS 132"]}
    assert not W.settings(W.change(s, dict(mhz=462.5625, code="")))["codes"]


def test_scan_one_channel_with_one_code(tmp_path):
    """Two families on channel 3: only ours is played and recorded, from its first words; the other one is only listed."""
    ch = [c for c in W.channels(W.change(None, dict(mhz=462.6125, code="DCS 132"))) if c["mhz"] == 462.6125]
    calls, _, _ = scan([(462.6125, 0.5, 4, lambda n, fs: voice(n, fs) + dcs_signal("132", n, fs)), (462.6125, 12, 15, lambda n, fs: voice(n, fs) + dcs_signal("023", n, fs)),
                        (462.6125, 30, 33, lambda n, fs: voice(n, fs, 67.0))], ch, 37, tmp_path)
    assert [(c["dcs"], c["tone"], c["played"], bool(c.get("file"))) for c in calls] == [("132", None, True, True), ("023", None, False, False), (None, 67.0, False, False)]
    with wave.open(str(tmp_path / calls[0]["file"])) as w: assert 3.1 < w.getnframes() / w.getframerate() < 3.9


def test_dcs_codes():
    assert [F.dcs_word(c) for c in ("023", "025", "026")] == [0x763813, 0x6B7815, 0x65D816]      # the published words
    rng = np.random.default_rng(2); n = int(2.2 * FS); talk = voice(n, FS) / 5000
    talk = talk - F.audio.FIR(F.audio.lowpass(300, FS, 801))(talk.astype(np.float32))                # radios take the lows out of the speech first
    for c in F.DCS:
        d = F.ToneDetector(); y = np.roll(dcs_signal(c, n, FS) / 5000, rng.integers(0, n)) + talk + rng.normal(size=n) * 0.05
        for i in range(0, n, 1024): d.feed(y[i:i + 1024])
        assert (d.dcs, d.tone) == (c, None)
    d = F.ToneDetector(); y = voice(int(20 * FS), FS, 94.8) / 5000
    for i in range(0, len(y), 1024): d.feed(y[i:i + 1024])
    assert (d.dcs, d.tone) == (None, 94.8)


def test_codes_under_a_deep_voice():
    """A bassy voice close to the microphone: its pitch is no tone, and the code under it is still read."""
    n = int(5 * FS); t = np.arange(n) / FS; got = []
    for seed in range(8):
        rng = np.random.default_rng(seed); wander = lambda d, lo, hi: np.interp(t, np.arange(0, 6, d), rng.uniform(lo, hi, len(np.arange(0, 6, d))))
        ph = 2 * np.pi * np.cumsum((110, 200)[seed % 2] * (1 + wander(0.35, -0.12, 0.12))) / FS
        s = sum(np.sin(k * ph) / k ** 1.2 for k in range(1, 14)) * np.clip(wander(0.12, -0.4, 1), 0, 1); s = s / np.abs(s).max() * 4000 + rng.normal(size=n) * 100
        for sent in (0, dcs_signal("065", n, FS, 450)):
            d = F.ToneDetector()
            for i in range(0, n, 1024): d.feed((s + sent)[i:i + 1024] / 5000)
            got.append((d.dcs, d.tone))
    assert got == [(None, None), ("065", None)] * 8


def test_conversations_are_recorded_and_interference_is_not(tmp_path):
    flat = lambda n, fs: np.zeros(n)
    ch = W.channels(None)
    calls, states, src = scan([(462.6125, 8.5, 12, lambda n, fs: voice(n, fs) + dcs_signal("132", n, fs)), (462.6125, 13.5, 16, lambda n, fs: voice(n, fs, seed=1) + dcs_signal("132", n, fs)),
                               (467.875, 0, 60, flat), (151.94, 20, 23, lambda n, fs: voice(n, fs, 67.0)), (151.94, 30, 31, flat)], ch, 40, tmp_path)
    said = [c for c in calls if c["voice"]]
    assert [(c["name"], c["tone"], c["dcs"]) for c in said] == [("FRS/GMRS channel 3", None, "132"), ("MURS 3", 67.0, None)]          # the answer belongs to the first
    assert all(c["mhz"] != 467.875 for c in calls) and any(s.get("resting") for s in states)                                             # a bare carrier is left alone
    assert [c.get("file") for c in calls if not c["voice"]] == [None]                                                                      # the button pressed, nobody spoke
    with wave.open(str(tmp_path / said[0]["file"])) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2"); s = len(x) / w.getframerate(); assert w.getframerate() == 15625
    assert 6.8 < s < 8 and np.abs(x).max() > 8000 and len(os.listdir(tmp_path)) == 2, s


def test_a_click_is_not_added_to_the_next_recording(tmp_path):
    ch = [c for c in W.channels(None) if c["mhz"] == 462.5625]
    calls, _, src = scan([(462.5625, 0.5, 0.75, voice), (462.5625, 6, 9, voice)], ch, 13, tmp_path)
    assert len(calls) == 1 and not src.buf
    with wave.open(str(tmp_path / calls[0]["file"])) as w: assert 2.7 < w.getnframes() / w.getframerate() < 3.5


def test_long_talk_is_one_recording_and_a_stuck_button_ends_it(tmp_path):
    def g(n, fs): x = voice(n, fs); x[int(12 * fs):] = 0; return x
    calls, _, _ = scan([(462.5625, 0.5, 48, g)], [c for c in W.channels(None) if c["mhz"] == 462.5625], 47, tmp_path)
    assert calls[0]["why"] == "stuck" and 28 < calls[0]["secs"] < 46 and calls[0]["file"]


def test_flat_speech_is_not_cut_off_and_a_silent_button_is_forgiven(tmp_path):
    """As with a real radio by the antenna: words, a flat stretch, words again; and a silent press just before somebody speaks."""
    def flat_middle(n, fs): x = voice(n, fs); t = np.arange(n) / fs; return np.where((t > 1.5) & (t < 7), 1100 * np.sin(2 * np.pi * 500 * t), x)
    ch = [c for c in W.channels(None) if c["mhz"] == 462.5875]
    calls, _, _ = scan([(462.5875, 0.5, 10, flat_middle), (462.5875, 15, 20.5, lambda n, fs: np.zeros(n)), (462.5875, 23, 26, voice)], ch, 30, tmp_path)
    assert [bool(c.get("file")) for c in calls] == [True, True] and calls[0]["secs"] > 8.5 and 22.9 < calls[1]["start"] < 24, calls


def test_faint_copies_of_a_strong_radio_are_left_out():
    n = F.LOOK_N; t = np.arange(n) / 2.4e6; rng = np.random.default_rng(1); at = lambda mhz, db: 10 ** (db / 20) * np.exp(2j * np.pi * (mhz - 462.51) * 1e6 * t)
    x = (rng.normal(size=n) + 1j * rng.normal(size=n)) * 7 + at(462.675, 60) + at(462.5625, 12); fr = [462.5625, 462.675]
    assert F.look(x, 2.4e6, 462.51, fr)[462.5625] > F.OPEN_DB
    v = F.look(x, 2.4e6, 462.51, fr, ghost_db=40); assert v[462.5625] is None and v[462.675] > 40
    y = x - at(462.675, 60) + at(462.675, 46); assert F.look(y, 2.4e6, 462.51, fr, ghost_db=40)[462.5625] > F.OPEN_DB          # an ordinary neighbour hides nobody


def test_log_keeps_to_its_limits(tmp_path, monkeypatch):
    c = sqlite3.connect(":memory:"); now = time.time(); k = lambda t, **x: dict(dict(mhz=462.5625, name="FRS/GMRS channel 1", start=t, secs=2, tone=67.0, dcs=None, kind="analog", up=20, voice=True, info=None), **x)
    for i in range(4):
        r = k(now - 100 + i); r["file"] = W.save_wav(str(tmp_path), r, [np.full(31250, 1000, np.int16)], 31250); W.add(c, r, str(tmp_path))
    assert len(W.calls(c)) == 4 and W.heard(c)[462.5625][0] == 4 and W.calls(c)[0]["code"] == "67.0 Hz (code 1)" and not W.calls(c, mhz=151.82)
    monkeypatch.setattr(W, "KEEP_MB", 0.07); W.prune(c, str(tmp_path)); assert len(os.listdir(tmp_path)) == 2 and len(W.calls(c)) == 4 and len(W.calls(c, recorded=True)) == 2
    assert W.delete(c, str(tmp_path), [W.calls(c)[0]["id"]]) == 1 and len(os.listdir(tmp_path)) == 1
    W.prune(c, str(tmp_path), now + 31 * 86400); assert not W.calls(c) and not os.listdir(tmp_path)


def test_end_to_end(tmp_path):
    """The real supervisor and web server with the simulated receiver: scan, record, read the log, play it back in parts, delete it."""
    import socket, subprocess, sys, urllib.error, urllib.request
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
        assert len([c for c in get("walkies")["channels"] if c["on"] and c["receiver"]]) > 40
        with pytest.raises(urllib.error.HTTPError): post("audio/start", dict(mode="follow", what="walkies", mhz=155.1, code="68", quiet=True))
        post("walkies/set", dict(add=155.1, name="Site radio")); s = post("audio/start", dict(mode="follow", what="walkies", quiet=True, minutes=5)); assert s["record"] and s["label"] == "Walkie-talkies"
        until(lambda: get("walkies")["following"]["state"]["state"] == "playing"); assert get("channels")["following"] is None      # the other page doesn't claim it
        k = until(lambda: get("walkies")["calls"])[0]; assert k["name"] == "Site radio" and k["mhz"] == 155.1 and not k["file"]                   # the simulated caller sends a test tone, not speech
        post("audio/stop", {}); until(lambda: get("walkies")["following"] is None)
        post("audio/start", dict(mode="follow", what="walkies", mhz=155.1, code="67.0", quiet=True, minutes=5))                                  # his tone is 94.8: listed, not played
        k2 = until(lambda: [c for c in get("walkies")["calls"] if not c["played"]])[0]; assert k2["mhz"] == 155.1 and k2["key"] in ("94.8", None) and get("walkies")["following"]["state"]["channels"] == 1
        post("audio/stop", {}); until(lambda: get("walkies")["following"] is None)
        r = dict(k, start=time.time()); f = W.save_wav(str(tmp_path / "calls"), r, [np.full(31250, 900, np.int16)], 31250)
        c = sqlite3.connect(tmp_path / "a.db", timeout=20); W.add(c, dict(r, file=f), str(tmp_path / "calls")); c.commit(); c.close()
        q = urllib.request.Request(url + "walkies/audio?file=" + f, headers={"Range": "bytes=0-3"}); a = urllib.request.urlopen(q); assert a.status == 206 and a.read() == b"RIFF"
        assert len(urllib.request.urlopen(url + "walkies/audio?file=" + f).read()) == os.path.getsize(tmp_path / "calls" / f)
        for bad in ("../a.db", "walkie-x.wav", ""):
            with pytest.raises(urllib.error.HTTPError): urllib.request.urlopen(url + "walkies/audio?file=" + bad)
        with pytest.raises(urllib.error.HTTPError): post("walkies/delete", {})
        assert post("walkies/delete", dict(all=True))["deleted"] >= 2 and not os.listdir(tmp_path / "calls") and not get("walkies")["calls"]
    finally:
        for p in procs: p.terminate()
        for p in procs: p.wait(timeout=20)
