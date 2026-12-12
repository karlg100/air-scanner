"""End to end without hardware: the supervisor (rxd.py) finds two emulated ESP-SDR boards (an ESP32-C5 on native USB and
a classic ESP32 on a CH340) and a fake RTL-SDR, gives them ids, starts a scanner worker for each, and the workers sweep
their bands into the database. Then a restart through the command queue, as the web page would ask for it."""
import os, sys, json, time, shutil, sqlite3, subprocess
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def _meta(db, k):
    r = db.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
    return json.loads(r[0]) if r else None


def _wait(cond, timeout):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if cond(): return True
        except sqlite3.OperationalError:
            pass
        time.sleep(0.5)
    return False


def test_supervisor_runs_every_receiver(tmp_path):
    from esp_emulator import make_board
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc: pytest.skip("no C compiler for the fake librtlsdr")
    lib = tmp_path / "libfakertlsdr.so"
    subprocess.run([cc, "-shared", "-fPIC", "-o", str(lib), os.path.join(HERE, "fake_librtlsdr.c"), "-lm"], check=True)
    c5 = make_board(str(tmp_path), "esp32c5", serial="EMUC5", devnum=5)
    e32 = make_board(str(tmp_path), "esp32", devnum=6)
    dbp = tmp_path / "airscan.db"
    env = dict(os.environ, AIRSCAN_DB=str(dbp), AIRSCAN_SYSFS=str(tmp_path / "sys"), AIRSCAN_DEVDIR=str(tmp_path / "dev"),
               AIRSCAN_ESP_PORTS=str(tmp_path / "dev" / "ttyUSB0"), AIRSCAN_DRIVERS="esp_sdr,rtlsdr", AIRSCAN_DISCOVER_S="1",
               AIRSCAN_LIBRTLSDR=str(lib), AIRSCAN_MIN_CYCLE_S="0.5", AIRSCAN_PLUGIN_DIR=str(tmp_path / "noplugins"),
               PYTHONPATH=os.path.join(HERE, "pty_shim"))
    log = open(tmp_path / "rxd.log", "w")
    p = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "rxd.py")], env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    try:
        assert _wait(lambda: dbp.exists() and len(_meta(sqlite3.connect(dbp), "rx_ids") or {}) == 3, 30), open(tmp_path / "rxd.log").read()
        db = sqlite3.connect(dbp)
        ids = _meta(db, "rx_ids")
        assert set(ids.values()) == {"sdr5", "sdr24", "rtl0"}, ids
        assert ids["esp_sdr:EMUC5"] == "sdr5" and ids["rtlsdr:sn00000001"] == "rtl0"
        # the RTL-SDR got the sub-GHz bands nobody else hears; the ESP boards kept their defaults
        a = _meta(db, "band_assign")
        assert a["wifi"] == "sdr24" and a["wifi5"] == "sdr5" and a["ism433"] == "rtl0" and a["adsb"] == "rtl0"
        ok = lambda: all((_meta(db, k) or {}).get("state") == "ok" for k in ("sdr", "sdr5", "rx:rtl0")) and \
            db.execute("SELECT count(*) FROM band_sweeps WHERE band = 'ism433'").fetchone()[0] >= 2 and \
            db.execute("SELECT count(*) FROM sweeps").fetchone()[0] >= 2 and \
            db.execute("SELECT count(*) FROM band_sweeps WHERE band = 'wifi5'").fetchone()[0] >= 2
        assert _wait(ok, 60), (open(tmp_path / "rxd.log").read()[-3000:], [_meta(db, k) for k in ("sdr", "sdr5", "rx:rtl0")])

        def peak(table_band, f_lo, step):
            if table_band == "wifi": r = db.execute("SELECT max FROM sweeps ORDER BY ts DESC LIMIT 1").fetchone()
            else: r = db.execute("SELECT max FROM band_sweeps WHERE band = ? ORDER BY ts DESC LIMIT 1", (table_band,)).fetchone()
            x = np.frombuffer(r[0], np.float16).astype(float)
            return f_lo + np.argmax(x) * step, x
        import bands as BD
        f, _ = peak("ism433", BD.BANDS["ism433"]["f_lo"], BD.BANDS["ism433"]["step"])
        assert abs(f - 433.92) < 0.02, f
        f, x = peak("wifi", 2398.0, 0.3125)
        hot = 2398.0 + np.where(x > np.percentile(x, 10) + 15)[0] * 0.3125
        assert 2426 <= hot.min() and hot.max() <= 2448, (hot.min(), hot.max())     # the emulated 20 MHz channel at 2437
        caps = _meta(db, "rx_caps")
        assert caps["rtl0"]["spectrum"] == "host" and caps["sdr5"]["spectrum"] == "onboard"
        inv = _meta(db, "rx_inventory")
        assert {d["id"] for d in inv["devices"]} == {"sdr5", "sdr24", "rtl0"} and all(d["running"] for d in inv["devices"])
        # restart one through the command queue, as the web page does
        pid = next(d["pid"] for d in inv["devices"] if d["id"] == "rtl0")
        db.execute("INSERT INTO rx_cmd (ts, target, action, args, state) VALUES (?, 'rtl0', 'restart', '{}', 'queued')", (time.time(),)); db.commit()
        assert _wait(lambda: db.execute("SELECT state FROM rx_cmd ORDER BY id DESC LIMIT 1").fetchone()[0] == "done", 15)
        assert _wait(lambda: next((d["pid"] for d in _meta(db, "rx_inventory")["devices"] if d["id"] == "rtl0" and d["running"]), pid) != pid, 15)
        # the emulated ESP32 was opened with its old settings path and never got a stray command
        assert not [c for c in e32.commands if c.split()[0] in ("SURVEY", "ZSURVEY", "CAPSNIFF")]
        assert any(c.startswith("SURVEY") for c in c5.commands)
    finally:
        p.terminate()
        try: p.wait(20)
        except subprocess.TimeoutExpired: p.kill()
        log.close()
