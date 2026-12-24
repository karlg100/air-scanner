"""Unknown signals: noticing, capturing, decoding, and the classifiers added for them. All signals are synthetic."""
import json, os, shutil, time
import numpy as np
import pytest

import classify, iqanalyse, iqdemod, scanner, unknowns as U

FS, FC = 250e3, 434.28
need_rtl433 = pytest.mark.skipif(not shutil.which("rtl_433"), reason="rtl_433 not installed")
MSG = "101100111000111101010101110010101111000011001010"


def pwm(bits=MSG, one=225, zero=415, period=640, reps=3, gap=8000):
    us = lambda t: int(round(t * FS / 1e6)); out = []
    for _ in range(reps):
        for b in bits: p = us(one if b == "1" else zero); out += [1] * p + [0] * (us(period) - p)
        out += [0] * us(gap)
    return np.array(out, float)


def bursts434():
    """Like the real one: 140 us pulses every 308 us with some 300 us marks, about 99 ms long."""
    us = lambda t: int(round(t * FS / 1e6))
    return np.array(([1] * us(140) + [0] * us(168)) * 200 + ([1] * us(300) + [0] * us(168)) * 80, float)


def fsk(baud=9600, dev=20e3, n=400, seed=3):
    bits = "10" * 24 + "0010110111010100" + "".join(np.random.default_rng(seed).choice(["0", "1"], n))
    f = np.repeat([1.0 if b == "1" else -1.0 for b in bits], int(FS / baud))
    return np.exp(2j * np.pi * np.cumsum(f * dev) / FS)


def caps(sig, count=4, n=65536, f=434.35, snr=30, seed=0):
    r = np.random.default_rng(seed); out = []
    for i in range(count):
        x = np.zeros(n, complex); a = 3000 + 700 * i
        if sig is not None: s = sig[:n - a]; x[a:a + len(s)] = s
        x = x * np.exp(2j * np.pi * (f - FC) * 1e6 * np.arange(n) / FS) * 40
        x += (r.normal(size=n) + 1j * r.normal(size=n)) * 40 / 10 ** (snr / 20)
        out.append(dict(x=x.astype(np.complex64), ts=1e9 + i))
    return out


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "IQ_DIR", str(tmp_path / "iq"))
    os.makedirs(tmp_path / "iq"); c = scanner.open_db(); yield c; c.close()


def box(lo=434.34, hi=434.36, label="Remote or sensor at 434.350 MHz?", kind="known", now=None, **kw):
    now = now or time.time()
    return dict(dict(kind=kind, label=label, lo=lo, hi=hi, center=(lo + hi) / 2, confidence="possible", evidence="20 dB over its surroundings", peak_db=20.0,
                     duty=0.1, t0=now - 600, t1=now, chunks=3), **kw)


def capture(db, k, sig, **kw):
    """Store a capture for a case the way the scanner does, analysis included."""
    c = caps(sig, **kw); q = U.request(db, k, 1.92, scanner.IQ_DIR, "rtl0")
    meta = dict(lo=q["lo"], hi=q["hi"]); iqanalyse.write_sigmf(os.path.join(scanner.IQ_DIR, q["id"]), c, FS, FC, meta)
    scanner.iq_store(q, c, FS, FC, meta, "rtl0", scanner.DB_PATH)
    return U.case(db, k["id"]), q


def a_case(db, **kw):
    U.observe(db, "ism433", [box(**kw)]); return U.cases(db)[0]


def test_only_unnamed_signals_open_a_case_and_only_once(db):
    now = time.time()
    U.observe(db, "ism433", [box(), box(433.41, 433.43, "Interference comb", "comb"), box(433.9, 433.94, "Acurite", "decoded", confidence="decoded"),
                             box(434.0, 434.02, "faint", "unknown_burst", chunks=1, peak_db=7.0), box(434.1, 434.12, "old", "unknown_burst", now=now - 900)])
    assert [k["center"] for k in U.cases(db)] == [434.35]
    U.observe(db, "ism433", [box(434.342, 434.362, now=now + 60, peak_db=25.0)])
    assert U.is_unknown(box(label="433.92 MHz device (OOK/FSK remote or sensor)", confidence="likely", guess=True))       # named by its frequency only
    k, = U.cases(db); assert k["seen"] == 2 and k["level"] == 25.0 and k["state"] == "waiting"
    U.set_state(db, k["id"], "dismissed", "the fridge"); U.observe(db, "ism433", [box(now=now + 120)])
    assert [(x["state"], x["note"]) for x in U.cases(db)] == [("dismissed", "the fridge")]


def test_capture_waits_until_a_sweep_shows_the_signal(db):
    k = a_case(db); f = 433.0 + np.arange(400) * 0.005; quiet = np.full(400, 20.0); loud = quiet.copy(); loud[np.abs(f - 434.35) < 0.008] = 38
    assert U.due(db, "ism433", f, quiet) is None and U.due(db, "ism915", f, loud) is None
    assert U.due(db, "ism433", f, loud)["id"] == k["id"]
    U.missed(db, k["id"]); assert U.due(db, "ism433", f, loud) is None                       # rests after a miss
    assert U.due(db, "ism433", f, loud, now=time.time() + 400)["id"] == k["id"]


class FakeRx:
    def __init__(self, sig, on_capture=lambda n: None):
        from receivers.base import Caps
        self.caps = Caps(ranges=[(24, 1766)], rates={250000: FS}, bw_max=1.92, max_iq=65536, chip="fake"); self.gain = 30
        self.c = caps(sig, 40); self.i = 0; self.on = on_capture; self.iq_plan = lambda lo, hi: (FC, 250000, FS, 0.2)
    def set_bandwidth(self, b): pass
    def tune(self, f): return f
    def capture_iq(self, fc, code, n): self.i += 1; self.on(self.i); return self.c[self.i % 40]["x"], FS, None


def worker(db, rx, monkeypatch):
    w = scanner.Worker("rtl0", type("D", (), dict(title="fake", name="fake")), "k"); w.rx = rx; w.settings = {}
    class Now:                                     # run the decoder process's work at once
        def submit(self, fn, *a):
            fn(*a); return type("F", (), dict(done=lambda s: True))()
    monkeypatch.setitem(scanner._POOL, "ex", Now()); monkeypatch.setitem(scanner._POOL, "pending", [])
    return w


def sweep():
    import bands
    f = bands.BANDS["ism433"]["freq"]; x = np.full(len(f), 20.0); x[np.abs(f - 434.35) < 0.02] = 45; return x


def test_worker_captures_and_decodes_without_touching_the_pages_request(db, monkeypatch):
    k = a_case(db); scanner.meta_set(db, "iq_req", dict(id="20260101-000000", state="done")); w = worker(db, FakeRx(bursts434()), monkeypatch)
    w.settings = dict(unknown_iq=False); w.capture_unknown("ism433", sweep()); assert w.rx.i == 0         # switched off
    w.settings = {}; w.capture_unknown("ism433", sweep())
    k = U.case(db, k["id"]); assert k["state"] == "needs_ai" and "on-off keyed" in k["result"]["summary"]
    assert scanner.meta_get(db, "iq_req")["id"] == "20260101-000000"
    n = w.rx.i; w.capture_unknown("ism433", sweep()); assert w.rx.i == n                                  # not again straight away


def test_automatic_capture_gives_way_to_a_listener(db, monkeypatch):
    k = a_case(db); play = lambda n: scanner.meta_set(db, "audio", dict(id="1", rx="rtl0", mhz=162.55, until=time.time() + 60)) if n == 1 else time.sleep(0.6)
    w = worker(db, FakeRx(bursts434(), play), monkeypatch); w.capture_unknown("ism433", sweep())
    assert w.rx.i <= 3 and os.listdir(scanner.IQ_DIR) == [] and U.captures(db, scanner.IQ_DIR, k["id"]) == []
    k = U.case(db, k["id"]); assert k["state"] == "waiting" and k["tries"] == 0 and k["next_try"] == 0
    w.capture_unknown("ism433", sweep()); assert w.rx.i <= 3                                              # still listening
    db.execute("DELETE FROM meta WHERE key = 'audio'"); db.commit()
    w.capture_unknown("ism433", sweep()); assert U.case(db, k["id"])["state"] == "needs_ai"


def test_silence_is_a_miss_not_a_capture(db, monkeypatch):
    k = a_case(db); w = worker(db, FakeRx(None), monkeypatch); monkeypatch.setattr(U, "SECONDS", (0.3,)); w.capture_unknown("ism433", sweep())
    k = U.case(db, k["id"]); assert k["state"] == "waiting" and k["tries"] == 1 and k["next_try"] > time.time() + 200 and os.listdir(scanner.IQ_DIR) == []


RULE = dict(name="Odd 434 remote", sweep=dict(lo=434.3, hi=434.4), iq=dict(modulation="ook", pulse_us=[140, 300]))


def test_classifier_for_the_434_burst(db):
    k, q = capture(db, a_case(db), bursts434()); assert k["state"] == "needs_ai"
    assert not U.test_rule(db, scanner.IQ_DIR, dict(RULE, iq=dict(modulation="ook", pulse_us=[500])), k["id"])["fits"]
    with pytest.raises(ValueError, match="doesn't fit"): U.save_rule(db, scanner.IQ_DIR, dict(RULE, iq=dict(modulation="fsk", symbol_rate_kbaud=9.6)), k["id"])
    r = U.save_rule(db, scanner.IQ_DIR, RULE, k["id"]); assert r["solved_cases"] == [k["id"]]
    # the sweeps' own guess now carries the name; the same shape elsewhere keeps a question mark, and is captured to find out
    from classifiers import Ctx, learned
    g = classify.Grid(433.0, 0.005, 400); M = np.zeros((5, 400))
    dets = [box(), box(434.38, 434.40), box(433.9, 433.92)]
    c = Ctx(g, M, M, None, "ism433", dets, None, None, classify._det, learned=U.rules(db)); learned.find(c)
    assert [(d["label"], d["confidence"]) for d in dets] == [("Odd 434 remote", "likely"), ("Odd 434 remote?", "possible"), ("Remote or sensor at 434.350 MHz?", "possible")]
    assert U.is_unknown(dets[1]) and not U.is_unknown(dets[0])
    U.observe(db, "ism433", [dict(box(434.38, 434.40), kind="learned", label="Odd 434 remote?")])
    k2 = next(x for x in U.cases(db) if x["state"] == "waiting"); k2, _ = capture(db, k2, bursts434(), f=434.39)
    assert k2["state"] == "solved" and k2["rule_id"] == r["id"]
    U.delete_rule(db, r["id"]); assert {x["state"] for x in U.cases(db)} == {"needs_ai"}


def test_fsk_is_measured_and_a_classifier_tells_rates_apart(db):
    k, _ = capture(db, a_case(db), fsk()); R = k["result"]
    assert k["state"] == "needs_ai" and R["mode"] == "fsk" and abs(R["symbol_rate_kbaud"] - 9.6) < 0.2 and abs(R["deviation_khz"] - 20) < 3
    rule = lambda b: dict(name="telemetry", sweep=dict(lo=434.3, hi=434.4), iq=dict(modulation="fsk", symbol_rate_kbaud=b, tolerance=0.05))
    assert U.test_rule(db, scanner.IQ_DIR, rule(9.6), k["id"])["fits"] and not U.test_rule(db, scanner.IQ_DIR, rule(4.8), k["id"])["fits"]


@need_rtl433
def test_flex_decoder_reads_the_message_and_reaches_the_decodes(db):
    k, _ = capture(db, a_case(db), pwm()); assert k["state"] == "needs_ai"                    # a look-alike without a checksum isn't proof
    assert k["result"]["packets"][0]["bits"] == MSG
    rule = dict(name="Shed sensor", sweep=dict(lo=434.3, hi=434.4), flex="n=ignored,m=OOK_PWM,s=225,l=415,r=4000,bits>=40,get=@0:{8}:id")
    t = U.test_rule(db, scanner.IQ_DIR, rule, k["id"]); assert t["fits"], t
    assert t["case"]["captures"][0]["decoded"][0]["rows"][0]["id"] == 0b10110011
    r = U.save_rule(db, scanner.IQ_DIR, rule, k["id"])
    capture(db, U.case(db, k["id"]), pwm()); assert db.execute("SELECT DISTINCT model FROM decodes").fetchall() == [("Shed-sensor",)]
    from receivers import rtl433
    try:
        rtl433.learn(U.rules(db)); assert rtl433.LEARNED["flex"][0].startswith("n=Shed-sensor,m=OOK_PWM")
        assert rtl433.extra_windows("ism433", rtl433.LISTEN["ism433"]) == [(434.38, 250e3)] and rtl433.extra_windows("ism915", rtl433.LISTEN["ism915"]) == []
    finally: rtl433.learn([])
    U.delete_rule(db, r["id"])


@need_rtl433
def test_bad_flex_specs_are_refused(db):
    for flex, why in (("m=NOPE,s=1", "refuses"), ("m=OOK_PWM,s=1;reboot", "flex: an"), ("m=OOK_PWM,s=225,l=415,r=4000,zz=1", "refuses")):
        with pytest.raises(ValueError, match=why): U.check_rule(dict(name="x", sweep=dict(lo=1, hi=2), flex=flex))


def test_rules_are_data_and_checked():
    ok = dict(name="x", sweep=dict(lo=1, hi=2)); assert U.check_rule(ok)["name"] == "x"
    for bad in (None, dict(ok, code="import os"), dict(ok, name="<>"), dict(ok, sweep=dict(lo=2, hi=1)), dict(ok, sweep=dict(lo="a", hi=1)), dict(ok, iq=dict(modulation="ook")),
                dict(ok, iq=dict(modulation="am", pulse_us=[1])), dict(ok, iq=dict(modulation="ook", bits_contain="12")), dict(ok, sweep=dict(lo=float("nan"), hi=1))):
        with pytest.raises(ValueError): U.check_rule(bad)


def test_a_recognised_capture_is_identified_and_its_name_shown(db):
    v = lambda label, conf, f=434.35, decs=(): U.verdict(dict(verdict=dict(label=label, conf=conf, why="w")), f - 0.05, f + 0.05, list(decs))
    assert v("narrow carrier (CW, spur or unmodulated)", "likely") is None and v("Bluetooth (GFSK 1 Mbit/s: BLE 1M or Classic BR)", "likely") is None
    assert v("Bluetooth LE advertising", "decoded", 2402)[0] == "Bluetooth LE advertising" and v("LTE / NR (15 kHz)", "likely", 740)
    assert v("x", "possible", decs=[dict(model="Acurite-Tower", mic="CHECKSUM")])[0] == "Acurite-Tower" and v("x", "possible", decs=[dict(model="Govee-Water", mic="PARITY")]) is None
    k = a_case(db); U._set(db, k["id"], state="identified", result=json.dumps(dict(label="Acurite-Tower", how="rtl_433")))
    d, = U.annotate([box()], U.cases(db)); assert d["label"] == "Acurite-Tower" and d["confidence"] == "likely" and d["case"] == k["id"]


def test_captures_have_their_own_limit_and_old_cases_go(db):
    k = a_case(db); q = [capture(db, U.case(db, k["id"]), bursts434(), count=2)[1]["id"] for _ in range(3)]
    assert len(set(q)) == 3
    U.evict(db, scanner.IQ_DIR, keep=1); kept = [p["samples_kept"] for p in U.captures(db, scanner.IQ_DIR, k["id"])]
    assert kept == [True, False, False]
    U.prune(db, scanner.IQ_DIR, time.time() + 1); assert U.cases(db) == [] and os.listdir(scanner.IQ_DIR) == []


def test_picture(db):
    k, q = capture(db, a_case(db), fsk()); rows, notes = iqdemod.picture(iqdemod.load(scanner.IQ_DIR, q["id"]), cap=0)
    assert rows.dtype == np.uint8 and rows.shape[1] == 1000 and rows.std() > 10 and notes["width_us"] > 1e5


def test_manual_and_automatic_captures_never_share_an_id(db, monkeypatch):
    import web
    monkeypatch.setattr(web, "DB_PATH", scanner.DB_PATH); monkeypatch.setattr(web, "IQ_DIR", scanner.IQ_DIR)
    monkeypatch.setattr(web, "iq_pick_device", lambda lo, hi, m: "rtl0"); monkeypatch.setitem(web.BD.RECEIVERS, "rtl0", dict(name="RTL", bw_max=1.92))
    t = time.time(); monkeypatch.setattr(U.time, "time", lambda: t)                      # all in the same second
    k = a_case(db)
    a = U.request(db, k, 1.92, scanner.IQ_DIR, "sim0")["id"]; m = web.iq_request(dict(lo=434.2, hi=434.5))["id"]
    b = U.request(db, k, 1.92, scanner.IQ_DIR, "sim0")["id"]
    assert len({a, m, b}) == 3


def test_packet_length_is_the_real_one_not_the_stored_previews():
    p = dict(bits="10" * 400, hex="aa" * 100, n_bits=800)
    f = U._features(0, dict(mode="ook", packets=[p], **p))
    assert len(f["packets"][0]["bits"]) == 512 and U.summarise([f])["packets"][0]["n_bits"] == 800
    q = dict(modulation="ook")
    assert U.segment_misfit(dict(q, min_bits=700), f) is None and U.segment_misfit(dict(q, max_bits=600), f)


@pytest.mark.parametrize("auto", [True, False])
def test_captures_of_a_case_hold_bursts_not_noise(db, monkeypatch, auto):
    k = a_case(db); w = worker(db, FakeRx(bursts434()), monkeypatch); quiet = caps(None, 40, seed=9); loud = w.rx.c
    w.rx.c = [loud[i] if i % 5 == 0 else quiet[i] for i in range(40)]                       # one look in five has the burst
    q = dict(U.request(db, k, 1.92, scanner.IQ_DIR, "rtl0"), seconds=1.0, n=24, auto=auto); w.run_iq(q)
    res = json.load(open(os.path.join(scanner.IQ_DIR, q["id"] + ".json")))
    assert 0 < res["active_captures"] <= w.rx.i // 5 + 1
    assert U.case(db, k["id"])["result"]["pulse_us"][0] in range(130, 151)


def test_a_few_noise_pulses_of_the_right_width_dont_fit_a_rule():
    seg = lambda *w: dict(mode="ook", pulse_widths_us=[dict(us=u, n=n) for u, n in w]); q = dict(modulation="ook", pulse_us=[140, 300])
    assert U.segment_misfit(q, seg((139, 200), (302, 80), (20, 9))) is None
    assert "widths listed" in U.segment_misfit(q, seg((8, 90), (20, 70), (60, 40), (142, 5), (290, 2)))


def timeline(starts, dur=0.098, n=60, look=0.262, step=0.27):
    """Looks as run_iq takes them (0.26 s each at 250 kS/s), with bursts at these times."""
    out = []
    for i in range(n):
        a = i * step; b = a + look; e = [(max(a, s), min(b, s + dur)) for s in starts if s < b and s + dur > a]
        out.append((a, b, e[0][0], e[-1][1]) if e else (a, b, None, None))
    return out


DRAWN = [1.5 * i + d for i, d in enumerate((0.4, 0.85, 0.1, 0.6, 0.3, 0.75, 0.05, 0.5, 0.9, 0.2, 0.65))]                  # irregular, as asked for


def test_bursts_that_come_with_screen_redraws_are_the_screen():
    for lag in (0.0, 0.05):
        m = U.screen_match(timeline([t + lag for t in DRAWN]), DRAWN); assert m["ok"] and m["bursts"] >= 9 and m["chance"] < 1e-5, m
    assert U.screen_match(timeline(DRAWN, look=0.027, step=0.033, n=300), DRAWN)["ok"]


def test_other_signals_are_not_taken_for_the_screen():
    r = np.random.default_rng(1); ok = lambda *a, **k: U.screen_match(timeline(*a, **k), DRAWN)["ok"]
    assert not ok([0], dur=99)                                                          # there all the time
    assert not ok(np.arange(0.9, 16, 1.5)) and not ok(np.arange(0.1, 16, 0.3))           # as often at other moments; often enough to hit every redraw
    even = [0.4 + 1.5 * i for i in range(11)]; step = [t + 0.05 for t in even]                              # a transmitter in step with the screen
    assert not U.screen_match(timeline(step), even)["ok"] and not ok(step)
    assert not ok(DRAWN[:2])                                                            # too few to tell
    assert U.screen_match(timeline(DRAWN), []) is None                                  # no touchscreen
    assert sum(ok(np.sort(r.uniform(0, 16, r.integers(3, 12)))) for _ in range(1000)) <= 5


def test_other_frequencies_the_screen_is_heard_on_get_checked(db):
    pager = lambda f: box(f - 0.012, f + 0.012, "Pager", confidence="likely")
    assert "screen_line" not in U.annotate([pager(929.6375)], U.cases(db))[0]            # nothing known about the screen yet
    k = a_case(db); db.execute("UPDATE unknown_signals SET state = 'identified', result = ? WHERE id = ?", (json.dumps(dict(label=U.SCREEN, how="x")), k["id"]))
    dets = U.annotate([pager(929.6375), pager(929.2), dict(pager(931.2), duty=0.9)], U.cases(db))
    assert [bool(d.get("screen_line")) for d in dets] == [True, False, False] and {d["label"] for d in dets} == {"Pager"}
    U.observe(db, "ism915", dets); new = [x for x in U.cases(db) if x["state"] == "waiting"]; assert [x["center"] for x in new] == [929.6375]
    assert "due to check" in U.annotate([pager(929.6375)], U.cases(db))[0]["evidence"]
    db.execute("UPDATE unknown_signals SET state = 'needs_ai', result = '{}' WHERE id = ?", (new[0]["id"],)); assert U.annotate([pager(929.6375)], U.cases(db))[0]["label"] == "Pager"
    db.execute("UPDATE unknown_signals SET state = 'identified', result = ? WHERE id = ?", (json.dumps(dict(label=U.SCREEN, how="x")), new[0]["id"]))
    assert U.annotate([pager(929.6375)], U.cases(db))[0]["label"] == U.SCREEN


def test_a_hopping_network_opens_only_a_few_cases(db):
    b = [box(f, f + 0.05, "Unidentified signal (bursts)", "unknown_burst") for f in np.arange(903, 927, 1.0)]
    U.observe(db, "ism915", b); assert len(U.cases(db)) == U.HOP_OPEN
    U.observe(db, "ism915", [box(915.5, 915.55, "Unidentified steady signal", "unknown_burst", duty=1.0)]); assert len(U.cases(db)) == U.HOP_OPEN + 1


def test_a_capture_too_weak_to_read_is_tried_again(db):
    k = a_case(db); db.execute("UPDATE unknown_signals SET tries = 2"); k = U.case(db, k["id"]); k, _ = capture(db, k, None)
    assert k["state"] == "waiting" and k["next_try"] > time.time() + 3600


def test_a_silent_recapture_keeps_what_an_earlier_one_showed(db):
    k = a_case(db); db.execute("UPDATE unknown_signals SET state = 'identified', result = ?", (json.dumps(dict(label=U.SCREEN, how="x", usable=8)),))
    k, _ = capture(db, U.case(db, k["id"]), None); assert k["state"] == "identified" and k["result"]["label"] == U.SCREEN
    assert U.annotate([box()], U.cases(db))[0]["label"] == U.SCREEN


def test_redraws_are_irregular_only_during_a_capture(tmp_path, monkeypatch):
    import screenctl
    monkeypatch.setattr(screenctl, "REDRAWS", str(tmp_path / "r")); assert screenctl.redraw_delay() == 0
    screenctl.irregular(5); d = [screenctl.redraw_delay() for _ in range(50)]; assert max(d) - min(d) > 0.4 and max(d) <= screenctl.IRREGULAR_S
    screenctl.irregular(-1); assert screenctl.redraw_delay() == 0


def test_the_strongest_burst_is_demodulated_not_the_most_frequent_noise():
    g = lambda f, n, us, snr: dict(center_mhz=f, bursts=n, dur_us=[us, us, us], bw_khz=20, snr_db=snr)
    assert U.tuning(dict(groups=[g(916.425, 60, 300.0, 9), g(916.75, 2, 8500.0, 28)]), 916.4, 917.1)[0] == 916.75


def test_a_capture_of_the_screen_is_named_and_not_captured_again(db, monkeypatch):
    import screenctl
    k = a_case(db); w = worker(db, FakeRx(bursts434()), monkeypatch); quiet = caps(None, 1)[0]; loud = w.rx.c[0]; t0 = time.time() + 0.2
    drawn = [t0 + 1.2 * i + 0.6 * (i * 7 % 10) / 10 for i in range(12)]; monkeypatch.setattr(screenctl, "redraws", lambda a, b: [t for t in drawn if a <= t <= b])
    def look(fc, code, n):
        a = time.time(); time.sleep(0.027); w.rx.i += 1
        return (loud if any(t - 0.005 < a < t + 0.098 for t in drawn) else quiet)["x"][5000:11750], FS, None       # 27 ms of it
    monkeypatch.setattr(w.rx, "capture_iq", look); w.capture_unknown("ism433", sweep())
    k = U.case(db, k["id"]); assert k["state"] == "identified" and k["result"].get("label") == U.SCREEN, k["result"].get("screen")
    d = U.annotate([box()], U.cases(db))[0]; assert d["label"] == U.SCREEN and not U.is_unknown(d)
    assert U.due(db, "ism433", *(__import__("bands").BANDS["ism433"]["freq"], sweep())) is None


def test_redraw_times_are_shared_between_processes(tmp_path, monkeypatch):
    import screenctl
    monkeypatch.setattr(screenctl, "REDRAWS", str(tmp_path / "r")); assert screenctl.redraws(0, 1e12) == []
    log = []
    for t in (1000.0, 1001.5, 1200.25): screenctl.redrawn(t, log)
    assert screenctl.redraws(0, 1e12) == [1200.25] and screenctl.redraws(0, 1100) == []
