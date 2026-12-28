"""Recordings without gaps: the ESP32-C5's REC stream, its analysis, and the way through the scanner."""
import json, sqlite3, struct
from types import SimpleNamespace
import numpy as np
import pytest
import espsdr, iqdemod, iqrec, scanner
from receivers import esp_sdr, sim
from receivers.base import Candidate
from conftest import AtOnce

FS = 8e6


class Port:
    """The serial port of a board that answers REC with `frames` [(index, int8 pairs as sent: I, -Q)]."""
    def __init__(self, frames, status="ok", junk=b"", drop=(), lost=lambda q: 0):
        self.sent = b""; words = lambda b: int(np.frombuffer(b, "<u4").sum(dtype=np.uint64)) & 0xffffffff
        s = b'REC {"mhz":5731,"hz":8000000,"ms":50,"squelch_db":6.0,"floor_dbfs":-43.0,"dc":[0,0],"fifo":100}\n' + junk
        for q, (at, iq) in enumerate(frames):
            b = iq.tobytes()
            if q not in drop: s += struct.pack("<4sIQHBBIII", b"IQR1", q, at, len(iq), 65, 0, words(b), lost(q), 0) + b
        self.data = s + b"RECEND " + json.dumps(dict(status=status, detail=0, samples=400000, us=50000, kept=sum(len(q) for _, q in frames), lost=64, unfinished=0)).encode() + b"\n"
    in_waiting = property(lambda self: min(len(self.data), 777))
    def write(self, b): self.sent += b
    def read(self, n): r, self.data = self.data[:n], self.data[n:]; return r
    def readline(self): i = self.data.index(b"\n") + 1; return self.read(i)


def test_the_stream_is_read_and_joined():
    r = np.random.default_rng(1); iq = lambda n: r.integers(-128, 128, (n, 2)).astype(np.int8)
    a, b, c = iq(128), iq(64), iq(192); d = SimpleNamespace(s=Port([(0, a), (128, b), (1000, c)], junk=b"zz"))
    _, fr, end = espsdr.rec_run(d, 50, 4, 6, raw=True); S = iqrec.merge([f[:2] for f in fr])
    assert d.s.sent == b"REC 50 4 60\n" and [(at, len(q)) for at, q in S] == [(0, 192), (1000, 192)] and end["missing_frames"] == 0
    assert (S[1][1][:, 0] == c[:, 0]).all() and (S[1][1][:, 1] == -np.maximum(c[:, 1].astype(int), -127)).all()   # the board sends -Q
    d = SimpleNamespace(s=Port([(0, a), (128, b), (1000, c)], drop={1}))
    _, fr, end = espsdr.rec_run(d, 50, 4, 6)
    assert end["missing_frames"] == 1 and fr[1][0] == 1000 and np.allclose(fr[1][1], c[:, 0] - 1j * c[:, 1].astype(float))


def test_the_receiver_stops_at_the_size_limit_and_reports_what_was_lost():
    rx = SimpleNamespace(d=SimpleNamespace(s=Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)])), P=esp_sdr.PROFILES["esp32c5"], cand=SimpleNamespace(address="/"))
    fr, info = esp_sdr.EspSdrReceiver.record(rx, 4, 0.05, max_samples=300)
    assert info["ended"] == "size limit" and rx.d.s.sent.endswith(b"\n\n") and info["lost"] == 64 and info["fs"] == 8e6 and fr[0][1].dtype == np.int8
    rx.d.s = Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)], drop={4})
    assert esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)[1]["lost"] == 64 + 128             # a frame that never arrived counts too
    rx.d.s = Port([(k * 1000, np.zeros((128, 2), np.int8)) for k in range(9)], lost=lambda q: 30000 * (q >= 5) + 64 * (q == 2))
    assert info["full_from"] is None and esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)[1]["full_from"] == 4128
    with pytest.raises(ValueError): esp_sdr.EspSdrReceiver.record(rx, 0, 1)
    got = []; rx.caps = SimpleNamespace(features={"gapfree4"}); rx.d.s = Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)])
    fr, info = esp_sdr.EspSdrReceiver.record(rx, 5, 86400, bits=4, burst_us=580, max_samples=300, on_frame=lambda *f: got.append(f))
    assert rx.d.s.sent == b"REC 0 5 60 4 580\n" and not fr and len(got) == 9 and info["kept"] == 9 * 128      # a day is "until stopped": the board takes an hour at most


def test_four_bit_samples_are_unpacked():
    r = np.random.default_rng(5); x = np.stack([200 * np.cos(np.arange(192) * .3) + 12, 200 * np.sin(np.arange(192) * .3) - 20], 1); x[64:128] /= 20     # 10-bit units, the middle block weak
    k = np.array([10, 3, 10] + [0] * 29, np.uint8); step = 2 * 2 ** (k[:3] / 2).repeat(64)[:, None]
    c = np.clip(np.floor((x - [12, -20]) / step), -8, 7).astype(int) + 8; data = k.tobytes() + (c[:, 0] | c[:, 1] << 4).astype(np.uint8).tobytes()
    got = espsdr.rec_unpack4(data, [12, -20]).reshape(-1, 2) * 4.0
    assert np.abs(got - np.round(x)).max() < 36 and np.abs(got - x)[64:128].max() < 6
    p = Port([]); a, _, z = p.data.partition(b"RECEND"); w = int(np.frombuffer(data, "<u4").sum(dtype=np.uint64)) & 0xffffffff
    p.data = a.replace(b'"dc":[0,0]', b'"dc":[12,-20]') + struct.pack("<4sIQHBBIII", b"IQR4", 0, 640, 192, 65, 0, w, 0, 0) + data + b"RECEND" + z
    _, fr, end = espsdr.rec_run(SimpleNamespace(s=p), 50, 4, 6, bits=4)
    assert p.sent == b"REC 50 4 60 4\n" and end["bad_frames"] == 0 and fr[0][0] == 640 and np.allclose(fr[0][1], got[:, 0] / 4 - 1j * got[:, 1] / 4)


def test_periods_survive_missing_and_extra_bursts():
    r = np.random.default_rng(2); t = 3 + 4.52 * np.arange(400) + r.normal(0, 0.004, 400)
    T, share, jit = iqrec.period(np.delete(t, r.choice(400, 60, False)))
    assert abs(T - 4.52) < 1e-4 and share > 0.99 and jit < 0.01
    assert iqrec.period(np.sort(r.uniform(0, 1000, 200))) is None and iqrec.period(t[:4]) is None


def link(seconds=0.5):
    """Two channels and two transmitters taking turns, like the soundbar link at 5.73 GHz."""
    r = np.random.default_rng(3); S = []; pad = 128
    noise = lambda n: 2 * (r.standard_normal(n) + 1j * r.standard_normal(n))
    i8 = lambda x: np.clip(np.round(np.stack([x.real, x.imag], 1)), -127, 127).astype(np.int8)
    for k in range(int(seconds / 4.52e-3)):
        for lag, us, a, ch in ((0, 99, 60, k % 2), (460e-6, 88, 20, 1 - k % 2)):
            n = int(us * 1e-6 * FS); x = noise(n + 2 * pad); f = (-0.65e6, 1.35e6)[ch]
            x[pad:pad + n] += a * np.exp(2j * np.pi * f * np.arange(n) / FS); S.append((int((k * 4.52e-3 + lag + 1e-3) * FS) - pad, i8(x)))
    return S, i8(noise(160000) + 3 - 2j)


def test_a_link_is_taken_apart_into_its_kinds_of_burst():
    S, ref = link(); info = dict(samples=int(0.5 * FS), lost=0, squelch_db=6, ended="")
    r = iqrec.analyse(S, ref, FS, 5731.0, 5728.2, 5734.3, dict(ts=1e9), info); K = r["recording"]["kinds"]
    assert r["recording"]["bursts"] == len(S) and r["captures"] == len(S) and r["recording"]["looked_at"] <= iqrec.MAX_LOOKED_AT
    want = sorted((ch, us) for ch in (5730.35, 5732.35) for us in (88, 99)); got = sorted((round(k["center_mhz"] - 0.35) + 0.35, k["dur_us"]) for k in K)
    assert len(got) == 4 and all(abs(g[0] - w[0]) < 0.01 and abs(g[1] - w[1]) < 1.5 for g, w in zip(got, want)), K
    assert all(abs(k["every_ms"] - 9.04) < 0.002 and k["on_time_pct"] == 100 for k in K)
    assert max(p["i"] for p in r["per_capture"]) > iqrec.MAX_LOOKED_AT      # numbered as in the file
    json.dumps(r, default=str)
    half = iqrec.analyse(S, ref, FS, 5731.0, 5728.2, 5734.3, dict(ts=1e9), dict(info, lost=len(S) * 960, full_from=int(0.25 * FS)))["recording"]
    assert half["complete_s"] == 0.25 and sum(k["count"] for k in half["kinds"]) == sum(at + len(x) < 0.25 * FS + 200 for at, x in S) and half["bursts"] == len(S) and 45 < half["signal_kept_pct"] < 55
    none = iqrec.analyse([], ref, FS, 5731.0, 5728.2, 5734.3, dict(ts=1e9), info)
    assert none["recording"]["bursts"] == 0 and none["recording"]["signal_kept_pct"] == 100 and none["verdict"] is None


def test_a_drifting_dc_offset_makes_no_bursts():
    S, ref = link(); n = len(S)
    S = [(at, np.clip(x + np.round([12 * i / n, -8 * i / n]).astype(int), -127, 127).astype(np.int8)) for i, (at, x) in enumerate(S)]       # noise: 2 a component
    r = iqrec.analyse(S, ref, FS, 5731.0, 5728.2, 5734.3, dict(ts=1e9), dict(samples=int(0.5 * FS), lost=0, squelch_db=6, ended=""))["recording"]
    assert r["bursts"] == n and len(r["kinds"]) == 4, r["kinds"]


def test_a_burst_late_in_a_long_stretch_is_looked_at():
    r = np.random.default_rng(4); n = 300000; x = 2 * (r.standard_normal(n) + 1j * r.standard_normal(n)); ref = np.clip(np.stack([x.real, x.imag], 1), -127, 127).astype(np.int8)
    x[250000:250800] += 50 * np.exp(2j * np.pi * 0.5e6 * np.arange(800) / FS); S = [(0, np.clip(np.stack([x.real, x.imag], 1), -127, 127).astype(np.int8))]
    res = iqrec.analyse(S, ref, FS, 5731.0, 5728.2, 5734.3, dict(ts=1e9), dict(samples=n, lost=0, squelch_db=0, ended=""))
    ex = res["groups"][0]["examples"][0]; assert ex["cap"] == 0 and abs(ex["start"] - 250000) < 20


def test_a_recording_goes_to_the_receiver_that_can_make_one(monkeypatch):
    import web
    rx = dict(a=dict(rx=[(2300, 2600)]), b=dict(rx=[(2200, 2650)], features=["gapfree"]))
    monkeypatch.setattr(web.BD, "RECEIVERS", rx); monkeypatch.setattr(web, "_load_rx", lambda m: None); monkeypatch.setattr(web.BD, "read_assign", lambda m: {"wifi": "a"})
    assert web.iq_pick_device(2436, 2442, {}) == "a" and web.iq_pick_device(2436, 2442, {}, "gapfree") == "b" and web.iq_pick_device(5200, 5210, {}, "gapfree") is None


def test_a_recording_goes_through_the_scanner_to_the_demodulator(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "IQ_DIR", str(tmp_path)); dbp = str(tmp_path / "a.db"); db = sqlite3.connect(dbp)
    monkeypatch.setattr(scanner, "DB_PATH", dbp)
    q = dict(id="20260101-000000", ts=1e9, lo=2436.0, hi=2438.0, seconds=0.2, gapfree=True, squelch_db=6, msps=2.4, state="queued")
    db.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT); CREATE TABLE unknown_caps (sid TEXT)")
    db.execute("INSERT INTO meta VALUES ('iq_req', ?)", (json.dumps(q),)); db.commit()
    monkeypatch.setattr(scanner, "pool", lambda: None); monkeypatch.setitem(scanner._POOL, "ex", AtOnce()); monkeypatch.setitem(scanner._POOL, "pending", [])
    w = scanner.Worker.__new__(scanner.Worker); w.rx = sim.SimReceiver(Candidate("sim", "sim0", "", "sim"), {}); w.drv = SimpleNamespace(title="sim"); w.stop = False; w.dev = "sim0"; w.db = db
    assert w.run_iq(q)
    res = json.load(open(tmp_path / "20260101-000000.json")); K = res["recording"]["kinds"]
    assert json.loads(db.execute("SELECT value FROM meta").fetchone()[0])["state"] == "done" and res["recording"]["heard_pct"] == 100
    assert len(K) == 2 and all(abs(k["every_ms"] - 4.5) < 0.01 and abs(k["center_mhz"] - 2437.6) < 0.02 for k in K)
    seg = json.load(open(tmp_path / "20260101-000000.sigmf-meta"))["captures"]
    assert seg[1]["core:global_index"] > seg[1]["core:sample_start"] > 0 and seg[0]["core:datetime"].endswith("Z")
    S = iqdemod.load(str(tmp_path), q["id"]); assert iqdemod.pick(S) and len(S["segs"]) == res["captures"]
    w.rx.caps.features = set()
    with pytest.raises(RuntimeError): w.run_iq(q)


class FakeSpi:
    """The board's end of the SPI link: `stream` in blocks, some of them damaged on the way."""
    def __init__(self, stream, size, damage=()):
        import spilink
        self.hz, self.speeds = spilink.SPEEDS[0], spilink.SPEEDS; self.bad = []; self.closed = False; self.slower = lambda: spilink.Link.slower(self); self.damaged = lambda n: spilink.Link.damaged(self, n); self.close = lambda: setattr(self, "closed", True)
        self.blocks = []; self.sized = lambda head: self.sizes.append(head.get("spi")); self.sizes = []; self.size = spilink.BLOCK
        for q, at in enumerate(range(0, len(stream), size)):
            b = stream[at:at + size]; raw = struct.pack("<4sIII16x", b"SPB1", q, len(b), 0x31425053 ^ q ^ len(b) ^ 0x5A5AA5A5) + b
            self.blocks.append(spilink.parse((b"\0" if q in damage else b"") + raw + bytes(spilink.BLOCK)))
    def start(self): self.bad = []; self.n = 0
    def block(self, timeout):
        if not self.blocks: return None
        b = self.blocks.pop(0); self.n += 1
        if b is None: self.bad.append(self.n - 1); return b""
        return b[1]


def split_port(n, damage=()):
    p = Port([(k * 128, np.full((128, 2), k, np.int8)) for k in range(n)]); nl = p.data.index(b"\n") + 1; end = p.data.index(b"RECEND")
    spi = FakeSpi(p.data[nl:end], 700, damage); p.data = p.data[:nl] + p.data[end:]
    return p, spi


def test_frames_come_over_spi_while_the_replies_stay_on_usb():
    p, spi = split_port(20)
    _, fr, end = espsdr.rec_run(SimpleNamespace(s=p, spi=spi), 50, 4, 6, raw=True)
    assert p.sent == b"REC 50 4 60 8 0 1\n" and [f[0] for f in fr] == [128 * k for k in range(20)] and end["bad_blocks"] == end["bad_frames"] == 0
    p, spi = split_port(20, damage={2}); got = {f[0] for f in espsdr.rec_run(SimpleNamespace(s=p, spi=spi), 50, 4, 6, raw=True)[1]}
    assert 128 * 19 in got and 128 * 5 not in got and len(got) >= 14           # only what the damaged block held, and a neighbour or two


def test_the_ready_line_let_go_at_the_end_is_no_damage():
    p, spi = split_port(20); n = len(spi.blocks); spi.blocks.append(None); p.data = p.data.replace(b'"detail"', b'"spi_blocks": %d, "detail"' % n)
    assert espsdr.rec_run(SimpleNamespace(s=p, spi=spi), 50, 4, 6)[2]["bad_blocks"] == 0 and spi.bad == [n]


def test_a_damaged_recording_slows_the_link_down_and_the_last_step_is_usb():
    import spilink
    for hz, after in ((spilink.SPEEDS[0], spilink.SPEEDS[1]), (spilink.SPEEDS[-1], None)):
        p, spi = split_port(20, damage={2}); spi.hz = hz
        rx = SimpleNamespace(d=SimpleNamespace(s=p, spi=spi), P=esp_sdr.PROFILES["esp32c5"], cand=SimpleNamespace(address="/"))
        info = esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)[1]
        assert info["lost"] > 64 and (spi.hz == after if after else rx.d.spi is None and spi.closed)


def test_a_dead_spi_link_leaves_usb_for_the_next_recording():
    p, spi = split_port(20); spi.block = lambda timeout: (_ for _ in ()).throw(OSError("SPI is gone"))
    rx = SimpleNamespace(d=SimpleNamespace(s=p, spi=spi, sync=lambda: None), P=esp_sdr.PROFILES["esp32c5"], cand=SimpleNamespace(address="/"))
    with pytest.raises(OSError): esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)
    assert rx.d.spi is None and spi.closed
    rx.d.s = Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)])
    assert len(esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)[0]) == 9


def test_a_board_without_psram_gets_its_small_blocks_read():
    import spilink, sys
    class Small(spilink.Link):
        """A board that offers 4 KiB blocks: clocking more than that out of it would mix two of them."""
        def __init__(self, ring): self.ring = ring; self.buf = bytearray(spilink.BLOCK); self.hz = self.speeds[0]; self.late = True; self.spi = self.gpio = None
        def start(self): self.expect = self.at = 0; self.bad = []
        def fetch(self):
            assert self.size == 4096; n = min(4064, 64 * 1024 - self.at); q = self.at // 4064
            b = (self.ring * 2)[self.at % len(self.ring):][:n]; self.at += n
            return (struct.pack("<4sIII16x", b"SPB1", q, n, 0x31425053 ^ q ^ n ^ 0x5A5AA5A5) + b).ljust(4096, b"\0")
        def block(self, timeout): return spilink.parse(self.fetch())[1]
    n = 23296; ring = (np.arange(n // 4, dtype=np.uint64) * 2654435761 & 0xffffffff).astype("<u4").tobytes(); link = Small(ring); sent = []
    lines = [b"SPITEST " + json.dumps(dict(kib=64, mode=1, spi=4096, ring=n)).encode() + b"\n", b'SPITESTEND {"cut":0}\n']
    r = spilink.test(SimpleNamespace(s=SimpleNamespace(write=sent.append, readline=lambda: lines.pop(0))), link, 64)
    assert r["ok"] and r["wrong"] == 0 and link.size == 4096
    before = sys.getswitchinterval(); idle = SimpleNamespace(size=4096, block=lambda t: None); R = spilink.Reader(idle)
    assert sys.getswitchinterval() < 1e-3; R.close(); assert sys.getswitchinterval() == before
    link.sized({}); assert link.size == spilink.BLOCK
    with pytest.raises(RuntimeError): link.sized(dict(spi=1 << 20))


def test_recordings_can_be_slower_than_captures():
    from receivers.base import Receiver
    P = esp_sdr.PROFILES["esp32c5"]; rx = SimpleNamespace(caps=SimpleNamespace(rates=P["rates"], bw_max=48, bw_min=11, features={"gapfree", "gapfree4", "gapfree_slow"}), P=P, cand=SimpleNamespace(address="/"))
    plan = lambda lo, hi, m, slower=esp_sdr.REC_SLOW: Receiver.slow_plan(rx, lo, hi, m, slower)[1:3]
    assert plan(5730.8, 5731.2, 1) == (7, 1e6) and plan(5730.4, 5731.6, 1) == (6, 2e6) and plan(5730.2, 5731.8, 1) == (5, 4e6)      # the filter's edges are left out
    assert plan(5730.8, 5731.2, 8) == (4, 8e6) and plan(5730.8, 5731.2, 1, None) == (5, 4e6)
    rx.d = SimpleNamespace(s=Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)]))
    assert esp_sdr.EspSdrReceiver.record(rx, 6, 0.05, 0, bits=4)[1]["fs"] == 2e6 and rx.d.s.sent == b"REC 50 6 0 4\n"
    rx.caps.features = {"gapfree"}
    with pytest.raises(ValueError): esp_sdr.EspSdrReceiver.record(rx, 6, 0.05)


def test_spi_blocks_are_checked():
    import spilink
    raw = struct.pack("<4sIII16x", b"SPB1", 7, 3, 0x31425053 ^ 7 ^ 3 ^ 0x5A5AA5A5) + b"abc" + bytes(100)
    assert spilink.parse(raw) == (7, b"abc") and spilink.parse(b"\x01" + raw[1:]) is None and spilink.parse(raw[:4] + b"\x08" + raw[5:]) is None and spilink.parse(bytes(64)) is None


def test_recordings_at_2_4_ghz_go_over_usb_unless_the_wires_are_shielded():
    for mhz, on, spi_used in ((2428, False, False), (2428, True, True), (5731, False, True)):
        p, spi = split_port(20)
        if not spi_used: p = Port([(k * 128, np.zeros((128, 2), np.int8)) for k in range(9)])
        rx = SimpleNamespace(d=SimpleNamespace(s=p, spi=spi), P=esp_sdr.PROFILES["esp32c5"], cand=SimpleNamespace(address="/"), _freq=mhz, settings=dict(spi_24=on))
        fr, info = esp_sdr.EspSdrReceiver.record(rx, 4, 0.05)
        assert fr and p.sent.endswith(b" 8 0 1\n") == spi_used and rx.d.spi is spi and not spi.closed


def test_a_helper_process_lets_go_of_the_ready_line(monkeypatch):
    import os, spilink
    r, w = os.pipe(); link = spilink.Link.__new__(spilink.Link); link.spi = None; link.gpio = w; spilink._open.add(link)
    pid = os.fork()
    if not pid:
        import time; time.sleep(3); os._exit(0)
    link.close(); import select
    assert select.select([r], [], [], 1)[0] and os.read(r, 1) == b""      # nobody holds the other end any more, though the helper still runs
    os.close(r); os.waitpid(pid, 0)


class FakeEsp32:
    """An original ESP32 behind its SPI wires: Snapshots clocks `damage[k]` for the k-th block, or what the board really offers."""
    def __init__(self, damage=(), taken=True):
        import spilink, zlib
        self.link = link = spilink.Snapshots.__new__(spilink.Snapshots); self.damage = list(damage); self.sent = []; self.data = bytes(range(256)) * 4
        link.late, link.hz, link.bad, link.expect, link.spi, link.gpio = False, spilink.Snapshots.speeds[0], [], 0, None, None
        link.start = lambda: setattr(link, "expect", 0)
        def block(timeout):
            if not taken: return None
            raw = struct.pack("<4sIII16x", b"SPB1", 0, 1024, 0x31425053 ^ 1024 ^ 0x5A5AA5A5) + self.data + bytes(link.size - 32 - 1024)
            if self.damage and self.damage.pop(0): raw = b"\x55" * link.size
            got = spilink.parse(raw)
            return got[1] if got else b""
        link.block = block; self.spi = link; self.crc = zlib.crc32(self.data)
    def cmd(self, line): self.sent.append(line); return f"DATA 512 {self.crc:08x} 7"
    cap16 = espsdr.ESPSDR.cap16


def test_an_original_esp32_captures_over_spi():
    b = FakeEsp32(); x, us = b.cap16(512, 0)
    assert us == 7 and len(x) == 512 and x[1] == 2 - 3j and b.sent == ["CAPSPI 512 0"]
    b = FakeEsp32(damage=[1]); assert len(b.cap16(512, 0)[0]) == 512 and b.sent == ["CAPSPI 512 0", "CAPSPI?"]


def test_a_bad_link_to_an_original_esp32_slows_down_and_ends_on_the_serial_port():
    b = FakeEsp32(damage=[1] * 100)
    for hz in b.link.speeds[1:]:
        with pytest.raises(RuntimeError): b.cap16(512, 0)
        assert b.spi.hz == hz
    with pytest.raises(RuntimeError): b.cap16(512, 0)
    assert b.spi is None
    b.cmd = lambda line: b.sent.append(line) or f"DATA 512 {b.crc:08x} 7"; b.read_exact = lambda n: b.data[:n]
    assert len(b.cap16(512, 0)[0]) == 512 and b.sent[-1] == "CAP16 512 0"
    b = FakeEsp32(taken=False)
    with pytest.raises(RuntimeError, match="no capture"): b.cap16(512, 0)
    assert b.sent == ["CAPSPI 512 0"]


@pytest.mark.parametrize("half,delay", ((5, 0), (5, 6), (7, 9), (16, 20)))
def test_the_state_machine_reads_every_bit_of_a_block(half, delay):
    """The program on a small model of the Pi 5's programmable I/O, against a board that answers `delay` cycles after the rising clock edge."""
    import spilink
    prog = spilink.spi_program(half); data = bytes(range(37, 37 + 8)); want = [d >> 7 - k & 1 for d in data for k in range(8)]
    pc = clock = x = t = 0; select = 1; got = []; edges = []; line = []; selected = []
    while len(selected) < 2:
        w = prog[pc]; was = clock; clock = w >> 12 & 1; op = w & 0xE0FF; step = pc + 1
        if clock and not was:
            assert not select; edges.append(t); line.append((t + delay, want[len(edges) - 1]))       # one edge too many would fail here
        if op == 0x6020: x = len(want) - 1
        elif op >> 8 == 0xE0: select = w & 1; selected.append((t, len(edges)))
        elif op & 0xE0E0 == 0x40:
            if x: step = w & 31
            x -= 1
        elif op == 0: step = 0
        elif op == 0x4001: got.append([b for at, b in line if at <= t - 2][-1])                         # inputs are seen two cycles late
        t += 1 + (w >> 8 & 15); pc = 4 if pc == 11 else step
    assert len(prog) == 12 and got == want and selected[1][1] == len(want) and {b - a for a, b in zip(edges, edges[1:])} == {2 * half}


def test_the_programmable_io_is_called_as_the_kernel_has_it():
    import spilink
    assert spilink._pio(1, "<HHHxxQ", 0, 1, 32800, 0)[0] == 0x40106601 and spilink._pio(42, "<HBxI", 0, 1, 0)[0] == 0xC008662A
    assert spilink._pio(11, "<HH32H", 12, 0xFFFF, *spilink.spi_program(5), *[0] * 20)[0] == 0x4044660B


def test_a_recording_that_breaks_off_says_what_the_board_said_last():
    p = Port([]); p.data = p.data[:p.data.index(b"\n") + 1] + b"some odd text."
    with pytest.raises(TimeoutError, match="nothing for 0 s, 14 bytes so far, the last ones 'some odd text.'; the board doesn't answer"): espsdr.rec_run(SimpleNamespace(s=p, spi=None), 50, 4, stall=0)
    p = Port([]); p.data = p.data[:p.data.index(b"\n") + 1]
    with pytest.raises(TimeoutError, match="nothing for 0 s, 0 bytes so far; the board still answers"): espsdr.rec_run(SimpleNamespace(s=p, spi=None, sync=lambda: None), 50, 4, stall=0)


CRASH = b"\r\nGuru Meditation Error: Core  0 panic'ed (Load access fault).\r\nMEPC    : 0x42003958  RA      : 0x42003948\r\n" + b"4084d7c0: 0x40820000\r\n" * 50 + b"MTVAL   : 0x6385a0b8\r\nRebooting...\r\nrst:0xc (SW_CPU),boot:0x18\r\nI (99) main_task: Calling app_main()\r\n"


@pytest.mark.parametrize("spi", (False, True))
def test_a_board_that_crashes_ends_the_recording_with_its_reason(spi, monkeypatch):
    import spilink
    class NoBlocks:
        def __init__(self, link): pass
        def get(self, timeout): return None
        def close(self): pass
    monkeypatch.setattr(spilink, "Reader", NoBlocks); p = Port([]); p.data = p.data[:p.data.index(b"\n") + 1] + CRASH
    with pytest.raises(RuntimeError, match=r"restarted: Guru Meditation.*Load access fault.*MEPC    : 0x42003958, MTVAL   : 0x6385a0b8, rst:0xc \(SW_CPU\)"):
        espsdr.rec_run(SimpleNamespace(s=p, spi=SimpleNamespace(start=lambda: None, sized=lambda head: None) if spi else None), 50, 4, stall=1)


def test_a_recording_on_two_frequencies():
    p = Port([]); p.data = p.data.replace(b'"dc":[0,0]', b'"dc":[0,0],"dc2":[40,0]'); d = SimpleNamespace(s=p, spi=None)
    n = p.data.index(b"\n") + 1; body = bytes(32) + b"\x88" * 64; total = int(np.frombuffer(body, "<u4").sum(dtype=np.uint64)) & 0xffffffff
    fr = [struct.pack("<4sIQHBBIII", b"IQR4", q, 64 * q, 64, 65, 2 * q, total, 0, 0) + body for q in (0, 1)]; p.data = p.data[:n] + b"".join(fr) + p.data[n:]
    _, got, _ = espsdr.rec_run(d, 50, 5, 6, bits=4, hop=(5787, 4520, 300, 1500, 200))
    assert p.sent == b"REC 50 5 60 4 0 0 5787 4520 300 1500 200\n" and [f[2] & 2 for f in got] == [0, 2]
    assert got[1][1][0].real - got[0][1][0].real == pytest.approx(10)                # each frequency has its own offset
