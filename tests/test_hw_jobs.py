"""Hardware jobs (identify, flash, reset) in the supervisor: one at a time, nothing else touches the device meanwhile, and every job ends."""
import json, sys, threading, time
from types import SimpleNamespace
import pytest

import espflash, rxd, scanner


@pytest.fixture
def sup(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db"))
    s = rxd.Supervisor(); gate = threading.Event()
    def flash(c, job): job.update(msg="writing"); assert gate.wait(10); job.msg = "written"
    def identify(c, job): job.msg = "an ESP32"
    def reset(c, job, hard): raise RuntimeError("no answer")
    s.drivers = dict(fake=SimpleNamespace(flash=flash, identify=identify, reset=reset)); s.gate = gate
    s.cands = {"fake:1": SimpleNamespace(uid="fake:1", driver="fake", label="Board")}
    yield s
    gate.set(); s.db.close()


def ask(s, action, target="fake:1"):
    n = s.db.execute("INSERT INTO rx_cmd (ts, target, action, args) VALUES (?,?,?,'{}')", (time.time(), target, action)).lastrowid; s.db.commit(); s.commands(); return n


def state(s, n):
    r = s.db.execute("SELECT state, result FROM rx_cmd WHERE id = ?", (n,)).fetchone(); return r[0], json.loads(r[1])


def ended(s, n):
    end = time.time() + 10
    while state(s, n)[0] == "running" and time.time() < end: time.sleep(0.01)
    return state(s, n)


def test_one_job_at_a_time_and_no_power_cut_while_flashing(sup):
    n = ask(sup, "flash"); assert "fake:1" in sup.locked and sup.busy()                # at once: the next look around must not start a scanner on it
    for action in ("identify", "power_cycle"): st, why = state(sup, ask(sup, action)); assert st == "error" and "busy" in why
    sup.gate.set(); assert ended(sup, n) == ("done", "written")
    assert not sup.locked and not sup.busy()
    j = scanner.meta_get(sup.db, "rx_job"); assert j["state"] == "done" and time.time() - j["finished"] < 10       # the page drops it 2 minutes later
    assert [t for (t,) in sup.db.execute("SELECT text FROM events")] == ["Board: flash done · written"]


def test_a_quick_job_keeps_its_own_result(sup, monkeypatch):
    real = sup.command
    def slow(*a):
        r = real(*a); end = time.time() + 10
        while sup.busy() and time.time() < end: time.sleep(0.01)
        time.sleep(0.1); return r                                  # the job is over before command() is
    monkeypatch.setattr(sup, "command", slow)
    assert state(sup, ask(sup, "identify")) == ("done", "an ESP32") and state(sup, ask(sup, "reset")) == ("error", "no answer")


def test_a_job_cut_off_by_a_restart_is_not_shown_as_running(sup):
    scanner.meta_set(sup.db, "rx_job", dict(state="running", uid="fake:1", action="flash"))
    sup.db.execute("INSERT INTO rx_cmd (ts, target, action, state) VALUES (1, 'fake:1', 'flash', 'running')"); sup.db.commit()
    s = rxd.Supervisor(); j = scanner.meta_get(s.db, "rx_job")
    assert j["state"] == "error" and "interrupted" in j["msg"] and s.db.execute("SELECT state FROM rx_cmd").fetchall() == [("error",)]


def test_a_receiver_someone_listens_with_counts_as_working(sup, monkeypatch):
    monkeypatch.setattr(rxd.BD, "RECEIVERS", dict(a={}, b={})); key = rxd.BD.meta_keys("b")[0]
    monkeypatch.setattr(sup, "running", lambda rid: up); now = time.time()
    for st, last, up, working in (("listening", now - 7200, True, True), ("listening", now, False, False), ("ok", now, True, True), ("ok", now - 600, True, False), ("error", now, True, False)):
        scanner.meta_set(sup.db, key, dict(state=st, last_ok=last)); assert sup.other_working("a") is working, st


def test_a_silent_flash_tool_is_given_up_on():
    t = time.time(); rc, lines = espflash._run([sys.executable, "-c", "import time; print('start', flush=True); time.sleep(60)"], timeout=1)
    assert time.time() - t < 10 and rc != 0 and lines == ["start", "timed out"]
    assert espflash._run([sys.executable, "-c", "print('a'); print('b')"], timeout=30) == (0, ["a", "b"])
