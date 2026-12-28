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


class Link:
    """A made-up soundbar: its own scrambler start, channels and header."""
    def __init__(self, seed=1, carriers=(5730.318, 5732.318), cycle=4.52e-3):
        r = np.random.default_rng(seed); self.carriers, self.cycle = carriers, cycle; self.mask = S.scramble(r.integers(0, 2, 64)); self.head = r.integers(0, 2, 260).astype(np.uint8)

    def packet(self, a, b, bass, left=(8, 8, 5), top=False, copy=None):
        """Samples of the two speakers (48 whole numbers each) and the bass (16), and how many bits are left out -> the scrambled bits of three blocks. copy: the bass of the packet before, in a sixth block."""
        out = []
        for k, (x, n) in enumerate(zip((a, b, bass), left)):
            w = rng.integers(0, 2, 456).astype(np.uint8); v = np.asarray(x, int) >> (max(0, 8 - n) if k < 2 else 0); size = 8 if k < 2 else 24; bits = 16 - n if k == 2 else min(16 - n, 8)
            assert (np.abs(v + .5) < 2 ** (bits - 1)).all(), "doesn't fit"
            q = w[:384].reshape(-1, size); at = 0 if k == 2 and top else size - bits; q[:, at:at + bits] = v[:, None] >> np.arange(bits - 1, -1, -1) & 1
            w[384:396] = np.array(list(f"{(0, 0x80, 0x100)[k] | n | (0x800 if k == 2 and top else 0):012b}"), int); out.append(check_bits(w, [0] * 4))
        if copy is not None:
            for h in (0x01e, 0x09d, 0x12e):
                w = rng.integers(0, 2, 456).astype(np.uint8); w[384:396] = np.array(list(f"{h:012b}"), int)
                if h == 0x12e: w[:384].reshape(16, 24)[:, 4:20] = np.asarray(copy, int)[:, None] >> np.arange(15, -1, -1) & 1
                out.append(check_bits(w, [0] * 4))
        b = np.concatenate(out); return b ^ self.mask[:len(b)]

    def burst(self, bits, ch, noise=.05, cut=None, fs=FS, tuned=S.MHZ):
        head = self.head.copy(); head[:60] = rng.integers(0, 2, 60)
        b = np.concatenate([head, bits, rng.integers(0, 2, 200).astype(np.uint8)]); step = {tuple(g): i for i, g in enumerate(S.GRAY)}
        ph = np.cumsum([0] + [45 + 90 * step[tuple(p)] for p in b.reshape(-1, 2)]); t = np.arange(int((len(ph) + 8) * fs / S.RATE)) / fs * S.RATE - 4; x = np.zeros(len(t), complex)
        sp = 40; grid = np.arange(-6 * sp, 6 * sp + 1) / sp; f = np.linspace(-.7, .7, 281); H = np.cos(np.pi / 2 * np.clip((np.abs(f) - .3) / .4, 0, 1))
        h = (H[:, None] * np.cos(2 * np.pi * f[:, None] * grid)).sum(0); h /= h.max()
        for i, p in enumerate(ph): d = t - i; on = np.abs(d) < 6; x[on] += np.exp(1j * np.radians(p)) * np.interp(d[on], grid, h)
        x *= np.exp(2j * np.pi * (self.carriers[ch] - tuned) * 1e6 * np.arange(len(x)) / fs); x += noise * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))
        return x[:int(cut * fs)] if cut else x

    def song(self, n, noise=.05, cut=596e-6, drop=(), tuned=S.MHZ, start=1000, copies=False):
        """n packets: 440 Hz on one speaker, 660 Hz on the other, loud 100 Hz bass -> frames (first sample number, int8 pairs, lost) in 4-bit steps."""
        r = 48 / self.cycle; t = np.arange(48 * n) / r; a, b = (np.round(100 * np.sin(2 * np.pi * f * t)).astype(int) for f in (440, 660)); c = np.round(900 * np.sin(2 * np.pi * 100 * t[::3])).astype(int); out = []
        for k in range(n):
            if k in drop: continue
            x = self.burst(self.packet(a[48 * k:48 * k + 48], b[48 * k:48 * k + 48], c[16 * k:16 * k + 16], copy=(c[16 * k - 16:16 * k] if k else c[:16]) if copies and k % 4 else np.zeros(16, int) if copies else None), k % len(self.carriers), noise, cut, tuned=tuned[k % 2] if isinstance(tuned, tuple) else tuned); x = np.stack([x.real, x.imag], 1) * 5 + .5
            out.append((int(k * self.cycle * FS) + start, np.clip(np.round(x), -8, 7).astype(np.int8), 0))
        return out


LG = Link()


def tones(y, *want, fs=31250):
    """How much of the sound is at each of these frequencies."""
    y = y[len(y) // 4:].astype(float); f = np.fft.rfftfreq(len(y), 1 / fs); P = np.abs(np.fft.rfft(y * np.hanning(len(y)))) ** 2
    return [P[np.abs(f - q) < 25].sum() / P.sum() for q in want]


def play(frames, channel=0, tuned=S.MHZ):
    L = S.Live(FS, tuned); L.channel = channel; return L, np.concatenate([p for f in frames + [(10 ** 9, np.zeros((9, 2), np.int8), 0)] if (p := L.feed(*f)) is not None])


def test_the_scrambler_is_found_from_one_packet():
    for seed in (1, 2, 3):
        l = Link(seed); b = np.r_[rng.integers(0, 2, 214), l.packet(np.arange(48), -np.arange(48), np.arange(16)), rng.integers(0, 2, 60)].astype(np.uint8); at, start = S.locate(b)
        assert at == 214 and (S.scramble(start) == l.mask).all()
    assert S.locate(rng.integers(0, 2, 1800).astype(np.uint8)) is None


def test_errors_are_mended():
    b = LG.packet(np.arange(48), -np.arange(48), np.arange(16)) ^ LG.mask[:1368]; d = np.full(684, 20.)
    assert S.repair(b.copy(), d)[1:] == ([True] * 3, 0)
    w = b.copy(); w[[3, 77, 200, 455, 460, 900]] ^= 1; got, ok, n = S.repair(w, d)
    assert ok == [True] * 3 and n == 6 and (got == b).all()
    w = b.copy(); w[:456] ^= rng.integers(0, 2, 456).astype(np.uint8); assert S.repair(w, d)[1] == [False, True, True]


def test_each_channel_can_be_played():
    frames = LG.song(60)
    for ch, want in ((0, None), (1, 440), (2, 660), (3, 100)):
        L, y = play(frames, ch); assert L.names == ["Speaker 1", "Speaker 2", "Subwoofer"] and np.abs(y).max() > 8000
        assert L.stat["packets"] >= 55 and L.stat["missed"] == L.stat["bad_blocks"] == 0 and abs(len(y) - (L.stat["packets"] - 1) * LG.cycle * 31250) < 3
        got = tones(y, 440, 660, 100); assert got[(440, 660, 100).index(want)] > .97 if want else min(got) > .1 and sum(got) > .97
    c = L.state(); assert c["channels"][2]["name"] == "Subwoofer" and c["channels"][2]["db"] > c["channels"][0]["db"] + 12 and c["carriers"] == [5730.32, 5732.32]


def test_speakers_that_are_upside_down_do_not_cancel():
    t = np.arange(48 * 120) / (48 / LG.cycle); a = np.round(90 * np.sin(2 * np.pi * 440 * t)).astype(int); z = np.zeros(16, int); out = {}
    for sign in (1, -1):
        L = S.Live(FS); got = []
        for k in range(120):
            q = a[48 * k:48 * k + 48]; x = LG.burst(LG.packet(q, sign * q, z), k % 2, cut=596e-6); x = np.clip(np.round(np.stack([x.real, x.imag], 1) * 5), -8, 7).astype(np.int8)
            if (p := L.feed(int(k * LG.cycle * FS) + 1000, x)) is not None: got.append(p)
        y = np.concatenate(got); out[sign] = y; assert tones(y, 440)[0] > .97 and L.turn[1] == sign and L.gain[0] > 150
    assert abs(out[1][-3000:].std() / out[-1][-3000:].std() - 1) < .2


def test_noise_and_missing_packets():
    L, y = play(LG.song(60, noise=.25, drop={21, 35})); assert L.stat["packets"] >= 48 and L.stat["missed"] >= 2 and sum(tones(y, 440, 660, 100)) > .8


def test_nothing_belongs_to_one_soundbar():
    """Another start, header, packet time and other channels, some elsewhere in the band."""
    for l, tuned in ((Link(7, (5729.9, 5731.9), 4.0e-3), S.MHZ), (Link(8, (5777.1, 5778.9, 5778.0)), 5778.), (Link(9, (5730.35,)), S.MHZ)):
        L, y = play(l.song(60, tuned=tuned), 1, tuned); assert len(L.reader.link["carriers"]) == len(l.carriers) and np.allclose(L.reader.link["carriers"], sorted(l.carriers), atol=.02)
        assert L.stat["packets"] >= 50 and tones(y, 440)[0] > .97 and abs(L.reader.link["cycle"] - l.cycle) < 2e-6
    a = LG.song(30); b = Link(5).song(90, start=int(31 * LG.cycle * FS)); L, y = play(a + b); assert (L.reader.mask == Link(5).mask).all() and L.stat["packets"] > 50       # and the next soundbar


def test_numbers_of_any_size():
    x = np.round(90 * np.sin(np.arange(48) / 5)).astype(int); s = np.round(30000 * np.sin(np.arange(16) / 3)).astype(int); read = lambda *a, **k: [S.samples(b) for b in (LG.packet(*a, **k) ^ LG.mask[:1368]).reshape(3, 456)]
    a, b, c = read(x, x * 2, s, (8, 7, 0)); assert (a[1] == x).all() and np.abs(b[1] - x * 2).max() <= 1 and (c[1] == s).all() and [a[0], b[0], c[0]] == [0, 0x80, 0x100]
    a, b, c = read(x // 8, x // 90, s // 10000, (11, 14, 13), top=True); assert (a[1] == x // 8).all() and (b[1] == x // 90).all() and (c[1] == s // 10000).all() and c[0] == 0x100       # very quiet


def test_half_of_the_packets_on_a_channel_out_of_reach():
    """The bass comes in whole, at its right pitch: a packet repeats that of the one before, and what isn't repeated is bridged."""
    frames = LG.song(160, cut=1.4e-3, copies=True); assert len(frames[0][1]) > 4000
    for ch in (0, 3):
        L, y = play(frames[::2], ch); assert L.half > .4 and L.state()["half"] and abs(L.reader.link["cycle"] - LG.cycle) < 1e-6 and tones(y, 100)[0] > .97
    L, y = play(frames, 1); assert not L.state()["half"] and tones(y, 440)[0] > .97
    L, y = play([f for k, f in enumerate(frames) if k < 80 or k % 2], 3); assert L.half > .4 and tones(y, 100)[0] > .97                 # it moves away while we listen


def test_a_packet_right_behind_another_sender():
    """A Wi-Fi beacon every 307 ms ran into the packet that was due: one long burst, with the packet at its end."""
    frames = LG.song(400, cut=1.1e-3); n = 4400; other = np.clip(np.round(rng.normal(0, 4, (n, 2))), -8, 7).astype(np.int8)
    for k in range(60, 400, 34): i, x, lost = frames[k]; frames[k] = (i - n, np.concatenate([other, x]), lost)
    L, y = play(frames, 1); assert L.stat["missed"] == 0 and L.stat["packets"] >= 390 and tones(y, 440)[0] > .97


def test_a_recording_that_hops_between_two_far_channels():
    l = Link(4, (5730.318, 5786.57)); frames = [(i, x, n, k % 2) for k, (i, x, n) in enumerate(l.song(160, cut=1.4e-3, copies=True, tuned=(S.MHZ, 5787)))]
    L = S.Live(FS); [L.feed(*f[:3]) for f in frames[:80:2]]; assert L.half > .4                                # hears one channel only
    far = [f[:3] for f in frames[1:12:2]]; start = L.reader.link["start"]; at = S.same_link(FS, 5787, far, start); assert abs(at - 5786.57) < .02
    assert S.same_link(FS, 5787, LG.song(3, tuned=5731), start) is None
    L.hop(5787); L.channel = 1; y = np.concatenate([p for f in frames if (p := L.feed(*f)) is not None]); y = y[len(y) // 3:]
    assert not L.state()["half"] and L.state()["carriers"] == [5730.32, 5786.57] and tones(y, 440)[0] > .97


def test_the_scanner_finds_the_second_channel_by_itself(tmp_path, monkeypatch):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); s.settimeout(3); monkeypatch.setenv("AIRSCAN_AUDIO_PORT", str(s.getsockname()[1]))
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "t.db")); db = scanner.open_db(); scanner.meta_set(db, "audio", a := dict(id="hop", rx="sdr5", mhz=5731, mode="soundlink", channel=1, until=time.time() + 90))
    far = 5786.57; l = Link(5, (5730.318, far)); song = l.song(400, cut=1.4e-3, copies=True, tuned=(5731, 5787)); hops = []; seen = []
    class Rx:
        caps = SimpleNamespace(features={"gapfree", "gapfree4", "gapfree_hop"}, rates={5: 4e6}, gain=(0, 83, 60), bw_max=48); gain = 60; at = None; d = SimpleNamespace(spi=True)
        def __getattr__(self, k): return lambda *v: None
        def tune(self, f): self.at = f; seen.append(f)
        def record(self, code, secs, sq, keep, bits, burst_us, on_frame=None, hop=None):
            if not on_frame: return ([f[:2] for f in l.song(9, cut=1.4e-3, tuned=self.at)[1::2]] if abs(self.at - far) < 1.6 else [], {})
            assert self.at == 5731; hops.append(hop); frames = [(*f, *([k % 2] if hop else [])) for k, f in enumerate(song) if hop or k % 2 == 0]
            for f in frames: on_frame(*f)
            if hop: time.sleep(3); scanner.meta_set(db, "audio", None)
            end = time.monotonic() + 15
            while keep() and time.monotonic() < end: time.sleep(.05)
            assert time.monotonic() < end
    w = SimpleNamespace(rx=Rx(), dev="sdr5", db=db, stop=False, state=lambda *a, **k: None); scanner.Worker.run_soundlink(w, a); s.close()
    st = scanner.meta_get(db, "audio_state"); assert hops[0] is None and hops[1][0] == 5787 and abs(hops[1][1] - 4520) < 2 and len(hops) == 2
    assert not st["half"] and abs(st["other"] - far) < .02 and st["carriers"] == [5730.32, 5786.57] and w.link_other == 5787 and seen[-1] == 5731


def test_over_usb_only_the_first_packets_are_whole(tmp_path, monkeypatch):
    """Whole ones show that half are missing, and what is learned from them lasts when the rest is cut short."""
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "t.db")); db = scanner.open_db(); scanner.meta_set(db, "audio", a := dict(id="usb", rx="sdr5", mhz=5731, mode="soundlink", until=time.time() + 90))
    song = Link(6, (5730.318, 5786.57)).song(900, cut=1.4e-3, copies=True); seen = []
    class Rx:
        caps = SimpleNamespace(features={"gapfree", "gapfree4"}, rates={5: 4e6}, gain=(0, 83, 60), bw_max=48); gain = 60
        def __getattr__(self, k): return lambda *v: None
        def record(self, code, secs, sq, keep, bits, burst_us, on_frame):
            seen.append(burst_us); part = song[:700:2] if len(seen) == 1 else song[700::2]
            for i, x, n in part: on_frame(i, x[:int(burst_us * 4)], n)
            if len(seen) == 2: time.sleep(4); scanner.meta_set(db, "audio", None)
            end = time.monotonic() + 15
            while keep() and time.monotonic() < end: time.sleep(.05)
            assert time.monotonic() < end
    scanner.Worker.run_soundlink(SimpleNamespace(rx=Rx(), dev="sdr5", db=db, stop=False, state=lambda *a, **k: None), a)
    st = scanner.meta_get(db, "audio_state"); assert seen == [2600, 620] and st["half"] and st["packets"] > 430 and st["missed"] > 400


def test_silence_before_the_music():
    z = np.zeros(48, int); quiet = [(int(k * LG.cycle * FS) + 1000, np.clip(np.round(np.stack([x.real, x.imag], 1) * 5), -8, 7).astype(np.int8), 0) for k in range(12) for x in [LG.burst(LG.packet(z, z, z[:16], (15, 15, 15)), k % 2, cut=596e-6)]]
    L, y = play(quiet + LG.song(60, start=int(12 * LG.cycle * FS) + 1000), 1); assert L.stat["bad_blocks"] == 0 and L.stat["packets"] > 60 and tones(y[len(y) // 3:], 440)[0] > .9
    L = S.Live(FS); [L.feed(*f) for f in quiet]; [setattr(c, "kind", 0x40) for c in L.channels]; y = np.concatenate([p for f in LG.song(60, start=int(12 * LG.cycle * FS) + 1000) if (p := L.feed(*f)) is not None])
    assert [c.kind for c in L.channels] == [0, 0x80, 0x100] and L.stat["bad_blocks"] < 20                                    # misjudged at first, put right by the packets after it


def test_a_lost_block_is_bridged():
    c = S.Channel(0, 4.52e-3, 31250); x = np.round(100 * np.sin(np.arange(480) / 12)); y = np.concatenate([c.add(None if k == 5 else x[48 * k:48 * k + 48].astype(int)) for k in range(10)]); assert np.abs(np.diff(y)).max() < 12


def test_other_bursts_are_left_alone():
    L = S.Live(FS); r = np.random.default_rng(1)
    for k in range(6): assert L.feed(k * 18000, r.integers(-8, 8, ((400, 2500)[k % 2], 2)).astype(np.int8)) is None
    assert L.stat["packets"] == 0
    x = LG.burst(rng.integers(0, 2, 1368).astype(np.uint8), 0, cut=596e-6); x = np.clip(np.round(np.stack([x.real, x.imag], 1) * 5), -8, 7).astype(np.int8)     # looks like a packet, but no block is right
    for k in range(3): assert L.feed(200000 + k * 18080, x) is None
    assert L.stat["packets"] == 0


def test_the_scanner_plays_it(tmp_path, monkeypatch):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("127.0.0.1", 0)); s.settimeout(3); monkeypatch.setenv("AIRSCAN_AUDIO_PORT", str(s.getsockname()[1]))
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "t.db")); db = scanner.open_db(); calls = []; frames = LG.song(1300, drop=[k for k in range(20, 1300) if k % 90])
    a = dict(id="abc", rx="sdr5", mhz=5731, mode="soundlink", channel=2, until=time.time() + 60); scanner.meta_set(db, "audio", a)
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
    st = scanner.meta_get(db, "audio_state"); assert st["state"] == "stopped" and st["packets"] >= 25 and st["missed"] > 1000 and st["channel"] == 2 and len(st["channels"]) == 3
    assert ("tune", 5731) in calls and ("record", 5, 4, 2600) in calls and calls[-2:] == [("set_bandwidth", 48), ("set_gain", 60)]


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
    d = [dict(kind="learned", lo=5800, hi=5804, label="Soundbar's wireless speaker link")]; media.tag(d); assert d[0]["media"]["mode"] == "soundlink" and d[0]["media"]["mhz"] == 5802       # named so, on other channels


def test_the_web_page_picks_the_right_receiver(tmp_path, monkeypatch):
    web = pytest.importorskip("web"); R = dict(a=dict(name="A", rx=[(24, 6000)], spectrum="host"), b=dict(name="B", rx=[(4900, 6000)], spectrum="onboard", features=["gapfree4"]))
    got = {}; monkeypatch.setattr(web, "_load_rx", lambda m: None); monkeypatch.setattr(web, "rx_status", lambda m, d: dict(state="ok")); monkeypatch.setattr(web.BD, "RECEIVERS", R)
    monkeypatch.setattr(web, "_audio_request", lambda req, force=False: got.update(req))
    c = sqlite3.connect(tmp_path / "w.db"); c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"); c.commit(); monkeypatch.setattr(web, "db", lambda: sqlite3.connect(tmp_path / "w.db"))
    assert [web.audio_ranges(R[k]) for k in "ab"] == [[[24, 6000]], [[S.LO, S.HI]]] and web.audio_ranges(dict(rx=[(1850, 2850)], features=["gapfree4"])) == []
    assert [web.audio_ranges(R[k], link=True) for k in "ab"] == [[], [[5725, 5875]]]             # a recognised link can be anywhere in the band
    assert web.audio_receivers(5731) == ["b"] and web.audio_receivers(5800) == ["a"]
    r = web.audio_start(dict(mhz=5730.35, mode="auto")); assert r["rx"] == "b" and got["mode"] == "soundlink" and got["mhz"] == 5731 and r["label"] == "Soundbar link" and json.dumps(got)
    assert r["channel"] == 0 and web.audio_start(dict(mhz=5790, mode="soundlink", channel=2))["mhz"] == 5790 and got["channel"] == 2
    for bad in (dict(mhz=5730.35, channel="x"), dict(mhz=100, mode="soundlink")):
        with pytest.raises(ValueError): web.audio_start(bad)


def test_the_channel_changes_while_it_plays(tmp_path, monkeypatch):
    web = pytest.importorskip("web"); c = sqlite3.connect(tmp_path / "w.db"); c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"); c.commit()
    monkeypatch.setattr(web, "db_rw", lambda change=False: sqlite3.connect(tmp_path / "w.db")); monkeypatch.setattr(web, "db", lambda: sqlite3.connect(tmp_path / "w.db"))
    with pytest.raises(ValueError): web.audio_channel(dict(channel=1))
    a = dict(id="abc", rx="b", mhz=5731, mode="soundlink", channel=0, until=0); c.execute("INSERT INTO meta VALUES ('audio', ?)", (json.dumps(a),)); c.commit()
    assert web.audio_channel(dict(id="abc", channel=3))["channel"] == 3 and json.loads(c.execute("SELECT value FROM meta").fetchone()[0]) == dict(a, channel=3)
    assert "channel" not in scanner.SessionWatch.KEYS                       # so the receiver plays on
    for bad in (dict(id="old", channel=1), dict(id="abc", channel=-1)):
        with pytest.raises(ValueError): web.audio_channel(bad)
