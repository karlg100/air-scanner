"""What the page's API stores: changes made at the same moment all count, and the hardware list says what a receiver is doing."""
import json, socket, threading, time
import pytest

import bands as BD, scanner, web


@pytest.fixture
def db(tmp_path, monkeypatch):
    p = str(tmp_path / "a.db"); monkeypatch.setattr(scanner, "DB_PATH", p); monkeypatch.setattr(web, "DB_PATH", p)
    c = scanner.open_db(); yield c
    c.close()


def together(*fns):
    go = threading.Barrier(len(fns)); bad = []
    def run(f):
        go.wait()
        try: f()
        except Exception as e: bad.append(e)
    T = [threading.Thread(target=run, args=(f,)) for f in fns]; [t.start() for t in T]; [t.join() for t in T]
    assert not bad, bad


def test_changes_at_the_same_moment_are_all_kept(db):
    def add(i):
        def upd(cur): time.sleep(0.02); return (cur or []) + [i]
        return lambda: web._meta_rw("recordings", upd)
    together(*map(add, range(8))); assert sorted(scanner.meta_get(db, "recordings")) == list(range(8))


def test_recordings_added_at_the_same_moment_do_not_replace_each_other(db, monkeypatch):
    monkeypatch.setattr(web.time, "time", lambda t=time.time(): t)                 # all in the same millisecond
    together(*[lambda n=n: web.recording_save(dict(mhz=145.8, mode="nfm", label=f"r{n}", daily="03:33", minutes=1)) for n in range(8)])
    r = scanner.meta_get(db, "recordings"); assert {x["label"] for x in r} == {f"r{n}" for n in range(8)}
    together(*[lambda i=x["id"]: web.recording_delete(dict(id=i)) for x in r]); assert scanner.meta_get(db, "recordings") == []
    assert len(web.new_id()) <= 16


def test_a_page_that_still_plays_does_not_bring_back_a_stopped_session(db, monkeypatch):
    a = dict(id="s1", rx="rtl0", mhz=98.5, mode="wfm", until=time.time() + 5); scanner.meta_set(db, "audio", a); real = web._audio_meta
    def slow(c=None):
        r = real(c)
        if threading.current_thread() is t: time.sleep(0.4)
        return r
    monkeypatch.setattr(web, "_audio_meta", slow); t = threading.Thread(target=web.audio_extend, args=("s1",)); t.start(); time.sleep(0.1)
    web.audio_stop(); t.join(); assert scanner.meta_get(db, "audio") is None


def test_a_listening_receiver_is_fine_and_an_airpcap_is_listed(db, monkeypatch):
    now = time.time(); scanner.meta_set(db, "rxd", dict(ts=now)); scanner.meta_set(db, "rx_ids", {"esp_sdr:x": "sdr5"})
    scanner.meta_set(db, "rx_inventory", dict(devices=[dict(id="sdr5", uid="esp_sdr:x", driver="esp_sdr", title="ESP-SDR", running=True, pid=1, cand=dict(label="ESP32-C5", state="ready", address="-", details=[]))]))
    scanner.meta_set(db, BD.meta_keys("sdr5")[0], dict(state="listening", doing="soundbar link", last_ok=now - 900))
    monkeypatch.setattr(web, "_usb", lambda: [("cace:0102", "AirPcap")]); monkeypatch.setattr(web, "_services", lambda *n: dict.fromkeys(n, "active"))
    d = {x["id"]: x for x in web.hw_status(force=True)["devices"]}
    assert d["sdr5"]["state"] == "ok" and d["sdr5"]["summary"] == "soundbar link · sweeps paused" and "airpcap" in d
    web._HW["t"] = 0


def test_each_get_has_one_answer(db):
    """/api/aircraft sent its answer, and then an error after it on the same connection."""
    srv = web.ThreadingHTTPServer(("127.0.0.1", 0), web.H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        s = socket.create_connection(srv.server_address); s.sendall(b"GET /api/aircraft HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"); s.settimeout(5); got = b""
        try:
            while x := s.recv(65536): got += x
        except TimeoutError: pass
        assert got.count(b"HTTP/1.") == 1 and b" 200 " in got.split(b"\r\n")[0] and "receivers" in json.loads(got.split(b"\r\n\r\n", 1)[1])
    finally: srv.shutdown(); srv.server_close()
