"""Time shares: the clock that shares a receiver's time, the record of what it did, the settings, and the scanner following them."""
import json, sqlite3, time, types
import numpy as np
import pytest
import bands as BD, receivers, scanner, timeshare as T, web


def run(clock, w, turn, seconds, t=0.0, off=()):
    """A receiver that does nothing but what the clock says. -> {job: [start times]}, {job: seconds}"""
    at, used = {k: [] for k in w}, dict.fromkeys(w, 0.0); end = t + seconds
    while t < end:
        k = clock.pick({j: x for j, x in w.items() if not any(j == n and a <= t < b for n, a, b in off)}, t)
        d = turn[k](len(at[k])) if callable(turn[k]) else turn[k]
        at[k].append(t); used[k] += d; clock.used(k, d, w[k]); t += d
    return at, used


W = {"sweep": 30, "fm": 15, "air": 15, "315": 30, "433": 8, "pager": 2, "off": 0}
TURN = {"sweep": 1.2, "fm": lambda n: 60 if n % 3 == 2 else 12, "air": 4, "315": 10, "433": 10, "pager": 10}


def test_every_job_gets_its_share_whatever_its_turns_are_like():
    at, used = run(T.Clock(), W, TURN, 6 * 3600)
    for k, s in W.items(): assert abs(100 * used[k] / sum(used.values()) - s) < 0.6, (k, used)
    assert not at["off"]
    gaps = np.diff(at["315"]); assert np.median(gaps) < 45 and gaps.max() < 120             # half its time, no long waits
    assert max(v[0] for k, v in at.items() if v) < 60                                       # after a start everyone has a turn within a minute


def test_a_large_share_comes_round_soon_after_a_start():
    small = [f"s{i}" for i in range(6)]; w = {"sweep": 33, "315": 30, "fm": 9.5, "air": 9.5, "lightning": 6, **dict.fromkeys(small, 1.7)}
    turn = {"sweep": 0.4, "315": 10, "fm": 35, "air": 4, "lightning": 11, **dict.fromkeys(small, 11)}
    class Clock(T.Clock):
        def pick(self, w, t): return super().pick(w, t, turn)
    at, used = run(Clock(), w, turn, 900); waits = np.diff([0.0] + at["315"]); assert waits.max() < 90, waits
    assert abs(100 * sum(1 for t in at["315"] if t < 440) * 10 / 440 - 30) < 7                # its share holds in the first minutes too
    assert max(at[s][0] for s in small) < 700 and len({round(at[s][0]) // 60 for s in small}) >= 4      # the small ones come one by one, not in a row


def test_a_job_that_was_away_does_not_catch_up():
    at, used = run(T.Clock(), W, TURN, 7200, off=[("315", 600, 4200)])
    after = [t for t in at["315"] if 4200 <= t < 4800]; assert 15 <= len(after) <= 26        # 30% of 600 s, not all of it


def test_a_job_that_has_to_wait_leaves_its_turn_to_others():
    c = T.Clock(); w = {"a": 50, "b": 50}; assert c.pick(w, 0) == "a"
    c.rest("a", 5); assert c.pick(w, 1) == "b"; c.rest("b", 9); assert c.pick(w, 2) is None and c.pick(w, 5) == "a"


def test_ledger_and_usage(tmp_path, monkeypatch):
    db = sqlite3.connect(tmp_path / "x.db"); clock = [100000.0]; monkeypatch.setattr(T.time, "time", lambda: clock[0]); monkeypatch.setattr(T.time, "monotonic", lambda: clock[0])
    L = T.Ledger("rtl0"); L.t_flush = 0
    for k in range(60):
        clock[0] += 10; L.add("listen:a:b", 10); clock[0] += 50; L.add("sweep", 50)
    clock[0] += 600; L.add("you", 600); L.flush(db, True); L.flush(db, True)
    U, span = T.usage(db, "rtl0", 100000 - 1, clock[0])
    assert abs(U["you"]["pct"] - 600 / 42) < 1 and U["listen:a:b"]["turns"] == 60 and U["listen:a:b"]["longest_s"] == 50 and abs(U["sweep"]["pct"] / U["listen:a:b"]["pct"] - 5) < 0.05
    assert db.execute("SELECT max(secs) FROM (SELECT sum(secs) secs FROM rx_time GROUP BY t0)").fetchone()[0] <= T.BUCKET_S + 1e-6       # a long one is spread out
    assert T.usage(db, "nobody", 0) == ({}, 0.0)


JOBS = dict(jobs=[dict(id="sweep", kind="sweep", title="Sweeps", ready=True)] + [dict(id=f"listen:{b}:x", kind="listen", band=b, title=b, turn_s=10, usual=u, adjustable=True, ready=True) for b, u in (("ism315", 4), ("fm", 12), ("adsb", 12))],
            bands=[dict(id="fm", title="FM", every=1), dict(id="ism315", title="315", every=1)])


def db_with_jobs(tmp_path, monkeypatch):
    p = str(tmp_path / "s.db"); monkeypatch.setattr(scanner, "DB_PATH", p); monkeypatch.setattr(web, "DB_PATH", p); db = scanner.open_db()
    for k, v in {"rx_caps": {"rtl0": dict(name="RTL-SDR", rx=[[24, 1766]], rates={"0": 2.4e6}, bw_max=2.4, spectrum="host")}, "rx_seen": ["rtl0"], "band_assign": {"fm": "rtl0", "ism315": "rtl0"}, "time_jobs:rtl0": JOBS}.items(): scanner.meta_set(db, k, v)
    return db


def test_setting_shares_over_the_api(tmp_path, monkeypatch):
    db = db_with_jobs(tmp_path, monkeypatch); r, = web.scan_time()["receivers"]
    assert not r["on"] and {j["id"]: j["share"] for j in r["jobs"]} == {"sweep": 72, "listen:ism315:x": 4, "listen:fm:x": 12, "listen:adsb:x": 12}
    assert T.config(dict(db.execute("SELECT key, value FROM meta")), "rtl0") is None                    # looking changes nothing
    r, = web.scan_time_set(dict(rx="rtl0", shares={"sweep": 40, "listen:ism315:x": 30}, turns={"listen:ism315:x": 15}, every={"fm": 5}))["receivers"]
    S = {j["id"]: j["share"] for j in r["jobs"]}; assert r["on"] and S["listen:ism315:x"] == 30 and S["listen:fm:x"] == S["listen:adsb:x"] == 15 and abs(sum(S.values()) - 100) < .1
    assert next(j for j in r["jobs"] if j["id"] == "listen:ism315:x")["turn_s"] == 15 and r["bands"][0]["every"] == 5
    web.scan_time_set(dict(rx="rtl0", on=False)); r, = web.scan_time_set(dict(rx="rtl0", shares={"listen:ism315:x": 28}))["receivers"]     # from automatic: the others keep their proportions
    assert {j["id"]: j["share"] for j in r["jobs"]} == {"sweep": 54, "listen:ism315:x": 28, "listen:fm:x": 9, "listen:adsb:x": 9}
    web.scan_time_set(dict(rx="rtl0", shares={"sweep": 40, "listen:ism315:x": 30}))
    for bad in (dict(shares={"listen:nope:x": 5}), dict(shares={"sweep": 0}), dict(shares={"sweep": -5}), dict(shares={"sweep": "x"}), dict(shares={"sweep": float("nan")}), dict(shares=[1]), dict(turns={"listen:fm:x": 300}), dict(every={"fm": 0}), dict(every={"wifi": 2})):
        with pytest.raises(ValueError): web.scan_time_set(dict(rx="rtl0", **bad))
    with pytest.raises(ValueError): web.scan_time_set(dict(rx="sdr5", on=True))
    r, = web.scan_time_set(dict(rx="rtl0", on=False))["receivers"]; assert not r["on"] and r["set_before"]
    r, = web.scan_time_set(dict(rx="rtl0"))["receivers"]; assert r["on"] and {j["id"]: j["share"] for j in r["jobs"]} == S         # kept, and back on


def test_the_scanner_follows_the_shares(tmp_path, monkeypatch):
    """The real worker with a made-up receiver, on a clock that only moves when the receiver works."""
    db = db_with_jobs(tmp_path, monkeypatch); clock = [1e6]; log = []
    fake = types.SimpleNamespace(**{k: getattr(time, k) for k in ("localtime", "gmtime", "strftime")}, time=lambda: clock[0], monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(scanner, "time", fake); monkeypatch.setattr(T, "time", fake); monkeypatch.setattr(scanner, "HUSH_LEAD_S", 0)
    def listener(name, broken=False):
        def fn(rx, band, secs):
            log.append((name, clock[0], secs)); clock[0] += 1 if broken else secs
            if broken: raise RuntimeError("no")
            return []
        return fn
    air = listener("air"); air.schedule = ("air_s", "air_every_s"); air.every = lambda db, usual: usual / 4 if 1003600 < clock[0] < 1007200 else usual
    gone = listener("gone"); gone.available = lambda: False
    monkeypatch.setattr(receivers, "LISTENERS", {"ism315": [("rtl_433", listener("315")), ("bad", listener("bad", True))], "fm": [("air", air), ("gone", gone)]})
    rx = types.SimpleNamespace(gain=30.0, set_gain=lambda g: None, set_bandwidth=lambda b: None, caps=types.SimpleNamespace(bw_max=2.4), jobs=lambda: [],
                               tasks=lambda bands: [dict(id="survey", title="Survey", run=lambda ctx: (log.append(("survey", clock[0], 0)), clock.__setitem__(0, clock[0] + 9)), turn_s=9, every_s=120)])
    w = scanner.Worker("rtl0", types.SimpleNamespace(title="fake", name="fake"), "k"); w.rx = rx; w.settings = dict(listen_s=10, listen_every_s=60, air_s=4, air_every_s=40)
    w.apply_settings = w.state = w.capture_unknown = lambda *a, **k: None; w.raw_jobs = lambda mine: clock.__setitem__(0, clock[0] + 0.5)
    def sweep(band, primary): log.append(("sweep " + band, clock[0], 0)); clock[0] += 2.0; n = len(BD.BANDS[band]["freq"]); return np.zeros(n), np.ones(n), 1
    w.sweep_band = sweep
    w.cycle(); said = scanner.meta_get(db, "time_jobs:rtl0"); ids = [j["id"] for j in said["jobs"]]                 # by itself: as before, and it says what it has
    assert set(ids) == {"sweep", "listen:ism315:rtl_433", "listen:ism315:bad", "listen:fm:air", "listen:fm:gone", "task:survey"} and not next(j for j in said["jobs"] if j["id"] == "listen:fm:gone")["ready"]
    assert not [x for x in log if x[0] == "survey"]
    T.save(db, dict(rx="rtl0", shares={"sweep": 40, "listen:ism315:rtl_433": 30, "listen:fm:air": 10, "listen:fm:gone": 5, "listen:ism315:bad": 5, "task:survey": 10}, turns={"listen:ism315:rtl_433": 20}, every={"fm": 5}), said)
    log.clear(); start = clock[0]
    while clock[0] < start + 3500: w.cycle()
    n = lambda name: [t for k, t, _ in log if k == name and t < start + 3500]
    assert {s for k, _, s in log if k == "315"} == {20} and not n("gone") and len(n("bad")) < 65
    share = lambda name, d: 100 * len(n(name)) * d / 3500
    assert abs(share("315", 20) / share("air", 4) - 3) < .3 and abs(share("survey", 9) / share("air", 4) - 1) < .25 and share("315", 20) > 30         # what the others can't use goes to those that can
    assert 4 <= len(n("sweep ism315")) / len(n("sweep fm")) <= 6
    log.clear(); start = 1003700
    while clock[0] < 1007100: w.cycle()
    assert len([1 for k, *_ in log if k == "air"]) * 4 / 3400 > 0.25                                       # a storm: four times its share
    w.ledger.flush(db, True); U, _ = T.usage(db, "rtl0", 1e6, clock[0]); assert abs(sum(u["pct"] for u in U.values()) - 100) < 4 and U["round"]["turns"] > 100
    w2 = scanner.Worker("rtl0", w.drv, "k"); assert T.config(w2._meta(), "rtl0")["shares"]["listen:ism315:rtl_433"] > 28    # a restart reads them again
    receivers.LISTENERS["ism315"].pop(); T.save(db, dict(rx="rtl0", on=False), said); log.clear(); w.cycle(); assert [k for k, *_ in log if "sweep" in k] == ["sweep ism315", "sweep fm"]


def test_every_builtin_listener_says_what_it_is_for():
    receivers.load()
    for band, L in receivers.LISTENERS.items():
        for name, fn in L: assert getattr(fn, "titles", {}).get(band) or getattr(fn, "title", None), (band, name)
