"""The decoder process: a capture that kills it ends as failed, and the next one gets a new process."""
import json, os, signal, sqlite3, subprocess, sys, threading, time, types
import numpy as np
import pytest

import scanner


def die(): os._exit(9)
def fine(): return 7


def until(cond):
    end = time.time() + 20
    while time.time() < end:
        if cond(): return True
        time.sleep(0.05)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "_POOL", dict(ex=None, pending=[]))
    c = scanner.open_db(); yield c
    if scanner._POOL["ex"]: scanner._POOL["ex"].shutdown()
    c.close()


def test_a_decoder_that_dies_is_replaced_and_the_request_fails(db):
    q = dict(id="x1", state="analysing"); scanner.meta_set(db, "iq_req", q)
    scanner.submit_iq(q, die); assert until(lambda: scanner.meta_get(db, "iq_req")["state"] == "failed") and "try again" in scanner.meta_get(db, "iq_req")["error"]
    assert until(lambda: scanner._POOL["ex"]._broken)
    f = scanner.pool().submit(fine); assert f.result(20) == 7 and not scanner._POOL["pending"]
    scanner.meta_set(db, "iq_req", dict(id="x2", state="queued")); scanner.submit_iq(q, die); time.sleep(1)
    assert scanner.meta_get(db, "iq_req") == dict(id="x2", state="queued")                   # someone else's request is left alone


def test_a_decoder_ends_when_its_scanner_was_killed(tmp_path):
    code = "import os, time, scanner; scanner.ORPHAN_S = 0; print(scanner.pool().submit(os.getpid).result(), flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", code], cwd=os.path.dirname(scanner.__file__), env=dict(os.environ, AIRSCAN_DB=str(tmp_path / "x.db")), stdout=subprocess.PIPE, text=True)
    pid = int(p.stdout.readline()); p.send_signal(signal.SIGKILL); p.wait(); p.stdout.close()
    def gone():
        try: return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "Z"
        except OSError: return True
    assert until(gone)


def test_a_recording_whose_file_is_gone_ends_with_the_reason(db, tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "IQ_DIR", str(tmp_path)); db.execute("CREATE TABLE IF NOT EXISTS unknown_caps (sid TEXT)")
    q = dict(id="20260101-000000", ts=1e9, lo=2436.0, hi=2438.0, state="analysing"); scanner.meta_set(db, "iq_req", q)
    scanner.rec_store(q, None, 8e6, 2437.0, dict(tried=3), {}, "sdr5", scanner.DB_PATH)
    assert scanner.meta_get(db, "iq_req")["state"] == "done" and "analysis failed" in json.load(open(tmp_path / "20260101-000000.json"))["error"]


def test_satdump_leaves_only_its_pictures(tmp_path, monkeypatch):
    exe = tmp_path / "satdump"; exe.write_text('#!/bin/sh\nmkdir -p "$4/MSU-MR"\nprintf png > "$4/MSU-MR/rgb_221.png"\nprintf raw > "$4/big.cadu"\n'); exe.chmod(0o755)
    monkeypatch.setenv("AIRSCAN_SATDUMP", str(exe)); bb, img = tmp_path / "baseband", tmp_path / "images"; bb.mkdir()
    monkeypatch.setattr(scanner, "BB_DIR", str(bb)); monkeypatch.setattr(scanner, "IMG_DIR", str(img)); (bb / "p.cu8").write_bytes(b"x"); said = {}
    scanner.satdump_decode(str(bb / "p.cu8"), dict(id="p", pipeline="meteor", fs=1e6, mhz=137.9, started=1, file="p.cu8"), said.update)
    assert said["state"] == "decoded" and said["pictures"] == ["p-sat1"] and (img / "p-sat1.png").exists() and os.listdir(bb) == ["p.cu8"]
    for name, age in (("old-satdump", 5 * 3600), ("now-satdump", 60)): (bb / name).mkdir(); os.utime(bb / name, (time.time() - age,) * 2)
    scanner.prune_baseband(); assert sorted(os.listdir(bb)) == ["now-satdump", "p.cu8"]


def test_live_listening_ends_when_its_decoder_has_died(tmp_path, monkeypatch, db):
    """The decode thread dies with its queue full: ending the session must not wait for it for good."""
    monkeypatch.setattr(scanner, "SENSOR_LIVE_S", 0.1); monkeypatch.setattr(scanner.screenctl, "hold", lambda *a: None); monkeypatch.setattr(scanner.screenctl, "release", lambda *a: None)
    monkeypatch.setattr(threading, "excepthook", lambda a: None); real = scanner.open_db
    def no_db(**k):
        if "decode" in threading.current_thread().name: raise sqlite3.OperationalError("disk I/O error")
        return real(**k)
    monkeypatch.setattr(scanner, "open_db", no_db)
    class Rx:
        gain = 30.0; caps = types.SimpleNamespace(rates={250000: 250e3}, bw_max=1.9)
        def set_gain(self, g): pass
        def tune(self, f): return f
        def stream(self, *a, chunk=65536):
            while True: time.sleep(0.01); yield np.zeros(chunk, np.complex64), None
    a = dict(id="s1", rx="rtl0", mhz=433.92, band="ism433", mode="sensors", until=time.time() + 4); scanner.meta_set(db, "audio", a)
    w = types.SimpleNamespace(rx=Rx(), settings={}, dev="rtl0", db=db, stop=False, state=lambda *_, **k: None)
    t = threading.Thread(target=scanner.Worker.run_sensors, args=(w, a), daemon=True)
    w.db = real(check_same_thread=False); t.start(); t.join(25); assert not t.is_alive()
