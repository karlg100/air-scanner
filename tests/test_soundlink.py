"""The soundbar's wireless link: a made-up transmission through noise, 4-bit samples and lost packets comes out as sound."""
import json, socket, sqlite3, threading, time
from types import SimpleNamespace
import numpy as np
import pytest
import media, scanner, soundlink as S

FS = 4e6
rng = np.random.default_rng(3)


def check_bits(b, white):
    """Fill in the last 36 bits so that the block's syndromes are those of the fixed pattern."""
    unit = lambda i: sum(int(t[i]) << 9 * k for k, t in enumerate(S._S)); b = b.copy(); b[420:] = 0
    want = sum((x ^ y) << 9 * k for k, (x, y) in enumerate(zip(S.syndromes(b), white))); rows = [[unit(i), 1 << i] for i in range(420, 456)]; pivots = []
    for bit in range(36):
        r = next(r for r in rows if r[0] >> bit & 1 and all(r is not p for _, p in pivots))
        for o in rows:
            if o is not r and o[0] >> bit & 1: o[0] ^= r[0]; o[1] ^= r[1]
        pivots.append((bit, r))
    pick = 0
    for bit, r in pivots:
        if want >> bit & 1: pick ^= r[1]
    for i in range(420, 456): b[i] = pick >> i & 1
    return b


def packet(a, b, bass, size=7):
    """Samples of the two channels (48 whole numbers each) and the bass (16) -> the bits of a packet's first three blocks."""
    out = []
    for k, x in enumerate((a, b, bass)):
        v = np.asarray(x, int) & 0xff; t = np.unpackbits(v.astype(np.uint8)).reshape(-1, 8)
        w = rng.integers(0, 2, 456).astype(np.uint8); signs = S.SIGNS[k] > 0; t = t ^ ~signs
        if k < 2: w[:384] = t.ravel()
        else: q = w[:384].reshape(16, 24); q[:, 16:] = t
        w[384:396] = np.array(list(f"{S.SIZE[k] ^ (size if k < 2 else 7):012b}"), int)
        out.append(check_bits(w, S.WHITE[k]))
    return np.concatenate(out)


def burst(bits, ch, noise=.05, cut=None, fs=FS):
    pre = rng.integers(0, 2, 68).astype(np.uint8); known = np.array([int(c) for c in S.KNOWN], np.uint8); tail = rng.integers(0, 2, 260 - 68 - len(known)).astype(np.uint8)
    b = np.concatenate([pre, known, tail, bits, rng.integers(0, 2, 200).astype(np.uint8)]); step = {tuple(g): i for i, g in enumerate(S.GRAY)}
    ph = np.cumsum([0] + [45 + 90 * step[tuple(p)] for p in b.reshape(-1, 2)]); t = np.arange(int((len(ph) + 8) * fs / S.RATE)) / fs * S.RATE - 4; x = np.zeros(len(t), complex)
    sp = 40; grid = np.arange(-6 * sp, 6 * sp + 1) / sp; f = np.linspace(-.7, .7, 281); H = np.cos(np.pi / 2 * np.clip((np.abs(f) - .3) / .4, 0, 1))
    h = (H[:, None] * np.cos(2 * np.pi * f[:, None] * grid)).sum(0); h /= h.max()
    for i, p in enumerate(ph): d = t - i; on = np.abs(d) < 6; x[on] += np.exp(1j * np.radians(p)) * np.interp(d[on], grid, h)
    x *= np.exp(2j * np.pi * (S.CARRIERS[ch] - S.MHZ) * 1e6 * np.arange(len(x)) / fs); x += noise * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))
    if cut: x = x[:int(cut * fs)]
    return x


def song(n, noise=.05, cut=596e-6, drop=()):
    """n packets: 440 Hz on one channel, 660 Hz on the other -> frames (first sample number, int8 pairs, lost) in 4-bit steps."""
    r = 48 / S.CYCLE; t = np.arange(48 * n) / r; a, b = np.round(30 * np.sin(2 * np.pi * 440 * t)), np.round(30 * np.sin(2 * np.pi * 660 * t)); out = []
    for k in range(n):
        if k in drop: continue
        x = burst(packet(a[48 * k:48 * k + 48], b[48 * k:48 * k + 48], np.zeros(16)), k % 2, noise, cut); x = np.stack([x.real, x.imag], 1) * 5 + .5
        out.append((int(k * S.CYCLE * FS) + 1000, np.clip(np.round(x), -8, 7).astype(np.int8), 0))
    return out


def tones(y, fs=31250):
    y = y[len(y) // 4:].astype(float); f = np.fft.rfftfreq(len(y), 1 / fs); P = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2
    near = lambda q: P[np.abs(f - q) < 25].sum(); return near(440) / P[f > 60].sum(), near(660) / P[f > 60].sum()


def play(frames):
    L = S.Live(FS); return L, np.concatenate([p for f in frames + [(10 ** 9, np.zeros((9, 2), np.int8), 0)] if (p := L.feed(*f)) is not None])


def test_errors_are_mended():
    b = packet(np.arange(48), -np.arange(48), np.arange(16)); d = np.full(684, 20.)
    assert S.repair(b.copy(), d)[1:] == ([True] * 3, 0)
    w = b.copy(); w[[3, 77, 200, 455, 460, 900]] ^= 1; got, ok, n = S.repair(w, d)
    assert ok == [True] * 3 and n == 6 and (got == b).all()
    w = b.copy(); w[:456] ^= rng.integers(0, 2, 456).astype(np.uint8); assert S.repair(w, d)[1] == [False, True, True]


def test_a_transmission_becomes_sound():
    L, y = play(song(40)); a, b = tones(y)
    assert L.stat["packets"] == 40 and L.stat["missed"] == L.stat["bad_blocks"] == 0 and abs(len(y) - 40 * S.CYCLE * 31250) < 3
    assert .3 < a < .7 and .3 < b < .7 and a + b > .95 and np.abs(y).max() > 8000
    L, y = play(song(40, noise=.25, drop={11, 25})); a, b = tones(y)                       # noise, and two packets missing: the length still fits
    assert L.stat["packets"] >= 36 and abs(len(y) - 40 * S.CYCLE * 31250) < 3 and a + b > .8


def test_numbers_of_any_size_join_up():
    x = np.round(100 * np.sin(np.arange(192) / 20)) + 45; snd = S.Sound(); got = []; sizes = (7, 8, 7, 8)
    for n in range(4):
        v = x[48 * n:48 * n + 48]; v = np.round(v / 2) if sizes[n] == 8 else v % 128; bits = packet(v, v, np.zeros(16), sizes[n])
        got.append(snd._steps(0, 48, S.samples(0, bits[:456])))
    y = np.cumsum(np.concatenate(got)); assert np.abs(y - (x - x[0])).max() <= 2                      # 8 bits count double
    assert S.samples(0, packet(np.zeros(48), np.zeros(48), np.zeros(16), 2)[:456]) is None and np.abs(snd._steps(0, 48, None)).max() < 8
    new = S.Sound(); new._steps(0, 48, (np.full(48, 108.), 128)); assert np.abs(new._steps(0, 48, (np.full(48, 492.), 512))).max() == 0     # -20 in both sizes
    d = snd._steps(0, 48, (x[:48] % 128 + 0, 128)); assert np.abs(d).max() < 12                         # and back from a gap without a step


def test_other_bursts_are_left_alone():
    L = S.Live(FS); r = np.random.default_rng(1)
    for k in range(6): assert L.feed(k * 18000, r.integers(-8, 8, ((400, 2500)[k % 2], 2)).astype(np.int8)) is None
    assert L.stat["packets"] == 0
    x = burst(rng.integers(0, 2, 1368).astype(np.uint8), 0, cut=596e-6); x = np.clip(np.round(np.stack([x.real, x.imag], 1) * 5), -8, 7).astype(np.int8)     # looks like a packet, but no block is right
    for k in range(3): assert L.feed(200000 + k * 18080, x) is None
    assert L.stat["packets"] == 0


def test_the_scanner_plays_it(tmp_path, monkeypatch):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); s.settimeout(3); monkeypatch.setenv("AIRSCAN_AUDIO_PORT", str(s.getsockname()[1]))
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "t.db")); db = scanner.open_db(); calls = []; frames = song(1300, drop=[k for k in range(20, 1300) if k % 90])
    a = dict(id="abc", rx="sdr5", mhz=5731, mode="soundlink", until=time.time() + 60); scanner.meta_set(db, "audio", a)
    class Rx:
        caps = SimpleNamespace(features={"gapfree", "gapfree4"}, rates={4: 8e6, 5: 4e6}, gain=(0, 83, 60), bw_max=48); gain = 60
        def __getattr__(self, k): return lambda *v: calls.append((k, *v))
        def record(self, code, secs, sq, keep, bits, burst_us, on_frame):
            calls.append(("record", code, bits, burst_us))
            for f in frames: on_frame(*f)
            scanner.meta_set(db, "audio", None); end = time.monotonic() + 8
            while keep() and time.monotonic() < end: time.sleep(.05)
            assert time.monotonic() < end
    w = SimpleNamespace(rx=Rx(), dev="sdr5", db=db, stop=False, state=lambda *a, **k: None)
    got = []
    def listen():
        try:
            while True: got.append(s.recv(65536))
        except TimeoutError: pass
    t = threading.Thread(target=listen); t.start(); scanner.Worker.run_soundlink(w, a); t.join()
    assert got[0][:7] == b"ASA1abc" and sum(map(len, got)) > 70000 and max(map(len, got)) < 9000     # long bridged gaps go out in pieces
    st = scanner.meta_get(db, "audio_state"); assert st["state"] == "stopped" and st["packets"] >= 29 and st["missed"] > 1000
    assert ("tune", 5731) in calls and ("record", 5, 4, 580) in calls and calls[-2:] == [("set_bandwidth", 48), ("set_gain", 60)]


def test_a_detection_there_gets_a_listen_button():
    d = [dict(kind="learned", lo=5729.6, hi=5733.0, label="Soundbar"), dict(kind="learned", lo=98.4, hi=98.6, label="x"), dict(kind="unknown_burst", lo=5800, hi=5803, label="?")]
    media.tag(d); assert d[0]["media"]["mode"] == "soundlink" and d[0]["media"]["playable"] and "media" not in d[1] and not d[2]["media"]["playable"]


def test_every_look_of_it_gets_the_button():
    """As the live sweeps showed it: 4.06 and 4.4 MHz wide, first unnamed, then named by the learned classifier."""
    for lo, hi in ((5729.219, 5733.281), (5729.219, 5733.594), (5730.2, 5730.5), (5728.6, 5734.2)):
        for kind in ("learned", "unknown_burst", "wideband", "cw", "known"):
            d = [dict(kind=kind, lo=lo, hi=hi, label="?")]; media.tag(d); assert d[0]["media"]["playable"] and d[0]["media"]["mode"] == "soundlink" and d[0]["media"]["mhz"] == S.MHZ, (lo, hi, kind)
    d = [dict(kind="learned", lo=5749.844, hi=5750.156, label="?")]; media.tag(d); assert "media" not in d[0]
    d = [dict(kind="wideband", lo=5800, hi=5804, label="?")]; media.tag(d); assert "media" not in d[0]


def test_the_web_page_picks_the_right_receiver(tmp_path, monkeypatch):
    web = pytest.importorskip("web"); R = dict(a=dict(name="A", rx=[(24, 6000)], spectrum="host"), b=dict(name="B", rx=[(4900, 6000)], spectrum="onboard", features=["gapfree4"]))
    got = {}; monkeypatch.setattr(web, "_load_rx", lambda m: None); monkeypatch.setattr(web, "rx_status", lambda m, d: dict(state="ok")); monkeypatch.setattr(web.BD, "RECEIVERS", R)
    monkeypatch.setattr(web, "_audio_request", lambda req, force=False: got.update(req))
    c = sqlite3.connect(tmp_path / "w.db"); c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"); c.commit(); monkeypatch.setattr(web, "db", lambda: sqlite3.connect(tmp_path / "w.db"))
    assert [web.audio_ranges(R[k]) for k in "ab"] == [[[24, 6000]], [[S.LO, S.HI]]] and web.audio_ranges(dict(rx=[(1850, 2850)], features=["gapfree4"])) == []
    assert web.audio_receivers(5731) == ["b"] and web.audio_receivers(5800) == ["a"]
    r = web.audio_start(dict(mhz=5730.35, mode="auto")); assert r["rx"] == "b" and got["mode"] == "soundlink" and got["mhz"] == 5731 and r["label"] == "Soundbar link" and json.dumps(got)
