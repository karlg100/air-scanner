#!/usr/bin/env python3
"""air-scanner capture worker: drives one receiver. The supervisor (rxd.py) starts one per receiver it finds:

    scanner.py --rx sdr5 --driver esp_sdr --key <hardware key>

Each cycle it sweeps the bands assigned to its receiver (meta["band_assign"], see bands.py), or only the focus range
when focus mode is on, and stores mean + peak-hold spectra and per-region metrics in SQLite. Between sweeps it runs the
receiver's own extras (the ESP32-C5's Wi-Fi and 802.15.4 surveys, for instance) and takes raw I/Q captures for the packet
decoders (rawjobs.py, analysed in a low-priority worker process), plus any "Capture I/Q" dwell requested from the web page.

It knows nothing about the hardware: the driver plugin (receivers/) opens the device and the Receiver interface does the
rest. Levels are relative dB at a fixed manual gain, so they are comparable over time; web.py converts bands with a
calibration source to approximate dBm. See docs/architecture.md and docs/plugins.md.

Without --driver (old systemd units), AIRSCAN_DEVICE=sdr24|sdr5 finds that ESP-SDR board on its own.
"""
import os, sys, time, json, queue, sqlite3, signal, logging, argparse, re, threading, shutil, subprocess
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")       # before numpy: four cores at once were no faster, used 2.5 times the CPU, and made a weak power supply dip
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)

import aircraft
import bands as BD
import cars
import datamodes
import pictures
import rawjobs
import receivers
import screenctl
import timeshare
import unknowns
from receivers import datarx, hostdsp, radio, rtl433
from receivers.base import DeviceGone, NotAnswering, COMMON_SETTINGS

DB_PATH = os.environ.get("AIRSCAN_DB", os.path.expanduser("~/air-scanner/data/airscan.db"))
EXTRA_DWELL_MS = int(os.environ.get("AIRSCAN_EXTRA_DWELL_MS", "300"))
RAW_GAIN_DROP = int(os.environ.get("AIRSCAN_RAW_GAIN_DROP", "18"))   # every other capture this much lower, so very strong packets decode too
PRIMARY = ("wifi", "wifi5")                                          # swept every cycle; others every extra_every cycles
FOCUS_CODE = 900
IQ_DIR = os.path.join(os.path.dirname(DB_PATH), "iqdwell")
IMG_DIR = os.path.join(os.path.dirname(DB_PATH), "images")         # decoded pictures (fax, SSTV, satellite)
CALL_DIR = os.path.join(os.path.dirname(DB_PATH), "calls")         # recorded walkie-talkie conversations
BB_DIR = os.path.join(os.path.dirname(DB_PATH), "baseband")        # raw I/Q recordings (satellite passes)
BB_KEEP = int(os.environ.get("AIRSCAN_BASEBAND_KEEP", "3"))        # recordings kept (they're ~450 MB per pass)
IQ_KEEP = 40                    # captures made on the web page
IQ_KEEP_PROGRAM = 20            # those made by a program (MCP, API, tests), so that they never push out the ones above
MIN_CYCLE_S = float(os.environ.get("AIRSCAN_MIN_CYCLE_S", "2"))   # fast receivers: don't sweep (and write) more often than this
MAX_FAILS = 6                                                        # present but not answering this often: exit, get restarted
SENSOR_LIVE_S = 5.0                                                  # while someone listens to a sensor band live, it is decoded this often
AIR_LIVE_S = 5.0                                                     # while someone watches, aircraft are stored this often
SCREEN_NOISE_MHZ = 450.0                                             # below this, the touchscreen's redraws are heard while listening
QUIET_AFTER_S, QUIET_EVERY_S = 1200, 900                             # listened to for so long without a decode: a turn only this often
HUSH_LEAD_S = 0.7                                                    # the touchscreen looks for a hold every 0.5 s; a redraw takes 0.1
GENERIC = ("dwell_ms", "extra_every", "raw_every")

log = logging.getLogger("airscan")


# ---- database ----
def open_db(**kw):
    """Open (and create) the database. Waits out a busy database rather than failing."""
    for attempt in range(10):
        try: return _open_db(**kw)
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or attempt == 9: raise
            log.warning("database busy; retrying"); time.sleep(3)


def _open_db(**kw):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30, **kw)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, text TEXT, created REAL, source TEXT);
    CREATE TABLE IF NOT EXISTS sweeps (ts REAL PRIMARY KEY, mean BLOB, max BLOB, ffts INTEGER);
    CREATE TABLE IF NOT EXISTS metrics (ts REAL, ch INTEGER, floor REAL, level REAL, peak REAL, PRIMARY KEY (ts, ch));
    CREATE INDEX IF NOT EXISTS metrics_ch_ts ON metrics(ch, ts);
    CREATE TABLE IF NOT EXISTS band_sweeps (band TEXT, ts REAL, mean BLOB, max BLOB, PRIMARY KEY (band, ts));
    CREATE TABLE IF NOT EXISTS rawcap (ts REAL PRIMARY KEY, kind TEXT, target INTEGER, freq REAL, result TEXT);
    CREATE TABLE IF NOT EXISTS modem_survey (ts REAL, channel INTEGER, dwell_ms INTEGER, result TEXT, device TEXT, PRIMARY KEY (ts, channel));
    CREATE INDEX IF NOT EXISTS modem_survey_ts ON modem_survey(ts);
    CREATE TABLE IF NOT EXISTS modem_label (ts REAL PRIMARY KEY, channel INTEGER, result TEXT, device TEXT);
    CREATE TABLE IF NOT EXISTS modem_zsurvey (ts REAL, channel INTEGER, result TEXT, device TEXT, PRIMARY KEY (ts, channel));
    CREATE INDEX IF NOT EXISTS modem_zsurvey_ts ON modem_zsurvey(ts);
    CREATE TABLE IF NOT EXISTS pi_link (ts REAL PRIMARY KEY, state TEXT, freq REAL, channel INTEGER, bssid TEXT, ap TEXT, signal REAL);
    CREATE TABLE IF NOT EXISTS decodes (ts REAL, device TEXT, band TEXT, source TEXT, freq REAL, model TEXT, dev_id TEXT,
                                        rssi REAL, snr REAL, data TEXT);
    CREATE INDEX IF NOT EXISTS decodes_band_ts ON decodes(band, ts);
    """)
    W = BD.BANDS["wifi"]
    for k, v in dict(bands=json.dumps(BD.bands_meta()), f_lo=W["f_lo"], step=W["step"], n=len(W["freq"]),
                     units="dB (relative, fixed gain)").items():
        db.execute("INSERT OR IGNORE INTO meta VALUES (?,?)", (k, str(v)))
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", ("bands", json.dumps(BD.bands_meta())))
    unknowns.ensure(db)
    db.commit()
    return db


def meta_get(db, key, default=None):
    r = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not r: return default
    try: return json.loads(r[0])
    except Exception: return default


def home_of(db):
    """Where the scanner is, if it was told: (lat, lon) or None."""
    return aircraft.home(dict(db.execute("SELECT key, value FROM meta WHERE key IN ('station', 'chan_loc')")))


def meta_set(db, key, value, commit=True):
    db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value if isinstance(value, str) else json.dumps(value)))
    if commit: db.commit()


# ---- metrics ----
def region_metrics(freq, regions, mean_db, max_db):
    rows = []
    for code, (_, a, z) in regions.items():
        m = (freq >= a) & (freq <= z)
        if not m.any(): continue
        rows.append((code, float(np.percentile(mean_db[m], 10)),
                     float(10 * np.log10((10 ** (mean_db[m] / 10)).mean())), float(max_db[m].max())))
    return rows


def channel_metrics(freq, mean_db, max_db):
    """2.4 GHz channels 1-13: the central 16 MHz of each 20 MHz channel."""
    rows = []
    for ch in range(1, 14):
        c = 2407 + 5 * ch; m = (freq >= c - 8) & (freq <= c + 8)
        lin = 10 ** (mean_db[m] / 10)
        rows.append((ch, float(np.percentile(mean_db[m], 10)), float(10 * np.log10(lin.mean())), float(max_db[m].max())))
    return rows


def store_band(db, band, ts, m, x, nffts=0):
    B = BD.BANDS[band]
    if band == "wifi":
        db.execute("INSERT OR REPLACE INTO sweeps VALUES (?,?,?,?)",
                   (ts, m.astype(np.float16).tobytes(), x.astype(np.float16).tobytes(), nffts))
        db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)", [(ts, *r) for r in channel_metrics(B["freq"], m, x)])
    else:
        db.execute("INSERT OR REPLACE INTO band_sweeps VALUES (?,?,?,?)",
                   (band, ts, m.astype(np.float16).tobytes(), x.astype(np.float16).tobytes()))
        db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)",
                       [(ts, *r) for r in region_metrics(B["freq"], B["regions"], m, x)])
    db.commit()


# ---- decoder process ----
_POOL = {"ex": None, "pending": []}
ORPHAN_S = 300                                         # time to finish the capture in hand after the scanner has gone


def _worker_init():
    """Decoder worker start-up: low priority, and let go of the receiver's device files inherited through fork(). Otherwise
    the device is never fully closed when the scanner reconnects (the 22 Nov ESP32 outage)."""
    os.nice(10)
    for fd in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{fd}").startswith(("/dev/tty", "/dev/bus/usb")): os.close(int(fd))
        except OSError:
            pass
    scanner = os.getppid()
    def leave():                                       # a scanner that was killed can't tell this process to end, and it would wait for work for good
        while os.getppid() == scanner: time.sleep(1)
        time.sleep(ORPHAN_S); os._exit(0)
    threading.Thread(target=leave, daemon=True).start()


def pool():
    if _POOL["ex"] is not None and getattr(_POOL["ex"], "_broken", False):
        log.warning("the decoder process died; starting another"); _POOL.update(ex=None, pending=[])
    if _POOL["ex"] is None:
        import concurrent.futures, multiprocessing
        _POOL["ex"] = concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("fork"),
                                                             initializer=_worker_init)
    _POOL["pending"] = [f for f in _POOL["pending"] if not f.done()]
    return _POOL["ex"]



def submit_iq(q, fn, *args):
    """Have the decoder process analyse a capture. If that process dies on it, the request ends as failed instead of waiting for good."""
    def ended(f):
        why = "stopped" if f.cancelled() else f.exception()
        if not why: return
        log.warning("I/Q analysis of %s: %s", q["id"], why)
        try:
            c = sqlite3.connect(DB_PATH, timeout=30)
            try:
                c.execute("BEGIN IMMEDIATE"); r = c.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone(); cur = json.loads(r[0]) if r else {}
                if cur.get("id") == q["id"]: c.execute("INSERT OR REPLACE INTO meta VALUES ('iq_req', ?)", (json.dumps(dict(cur, state="failed", error="the analysis stopped before it was done; try again", done_ts=time.time())),))
                c.commit()
                if q.get("case"): unknowns.missed(c, q["case"])
            finally: c.close()
        except Exception: log.exception("I/Q analysis of %s", q["id"])
    pool(); f = _POOL["ex"].submit(fn, *args); _POOL["pending"].append(f); f.add_done_callback(ended)


def prune_baseband(keep=None):
    """Keep the newest few raw recordings (each pass is hundreds of MB); their JSON notes stay."""
    keep = BB_KEEP if keep is None else keep
    try: files = sorted((f for f in os.listdir(BB_DIR) if f.endswith(".cu8")), reverse=True)
    except OSError: return
    for f in files[keep:]:
        try: os.remove(os.path.join(BB_DIR, f))
        except OSError: pass
    for f in os.listdir(BB_DIR):                      # SatDump's working folder, left by a run that was cut off (one lasts 3 hours at most)
        p = os.path.join(BB_DIR, f)
        if f.endswith("-satdump") and time.time() - os.path.getmtime(p) > 4 * 3600: shutil.rmtree(p, ignore_errors=True)


def satdump_bin():
    return os.environ.get("AIRSCAN_SATDUMP") or shutil.which("satdump")


def satdump_decode(path, meta, put):
    """Run SatDump's pipeline on a recording; copy the pictures it makes into the gallery."""
    exe = satdump_bin()
    if not exe:
        put(state="recorded", note="SatDump isn't installed; the recording is kept for download (see docs/user-guide.md)"); return
    out = path[:-4] + "-satdump"
    cmd = ["nice", "-n", "15", exe, meta["pipeline"], "baseband", path, out, "--samplerate", str(int(meta["fs"])),
           "--baseband_format", "cu8", "--dc_block"]
    put(state="decoding")
    log.info("satdump: %s", " ".join(cmd))
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=3 * 3600)
        tail = r.stdout.decode("utf-8", "replace")[-1500:]
    except Exception as e:
        shutil.rmtree(out, ignore_errors=True); put(state="failed", error=str(e)[:300]); return
    pics = []
    for root, _d, files in os.walk(out):
        for f in files:
            if f.lower().endswith(".png"): pics.append(os.path.join(root, f))
    def rank(p):
        n = os.path.basename(p).lower()
        return (0 if "corrected" in n else 1, 0 if ("rgb" in n or "221" in n or "msu_mr_rgb" in n) else 1, -os.path.getsize(p))
    pics.sort(key=rank)
    os.makedirs(IMG_DIR, exist_ok=True)
    got = []
    for k, p in enumerate(pics[:int(os.environ.get("AIRSCAN_SATDUMP_MAX", "8"))]):
        iid = f"{meta['id']}-sat{k + 1}"
        shutil.copyfile(p, os.path.join(IMG_DIR, iid + ".png"))
        m = dict(id=iid, session=meta["id"], kind="satellite", label=meta.get("label") or "Satellite", mhz=meta["mhz"],
                 mode=os.path.splitext(os.path.basename(p))[0], file=iid + ".png", state="done", started=meta["started"],
                 ended=time.time(), sat=meta.get("sat"), baseband=meta["file"])
        with open(os.path.join(IMG_DIR, iid + ".json"), "w") as f: json.dump(m, f)
        got.append(iid)
    shutil.rmtree(out, ignore_errors=True)            # the pictures are in the gallery; the rest is hundreds of MB
    put(state="decoded" if got else "no pictures", pictures=got, log_tail=None if got else tail, rc=r.returncode)
    log.info("satdump: %d pictures from %s (rc %s)", len(got), os.path.basename(path), r.returncode)


# A session's end time moves (a browser's keep-alive pushes it on every 10 s), so the stream isn't given one: it runs
# until SessionWatch sees the session end. Streaming only to the first end time cut the audio every 45 s and restarted
# any picture decode with it.
SESSION_MAX_S = 24 * 3600


def pi_speaker():
    """aplay on the Pi's own sound output, waiting for samples on stdin; None when there is no aplay."""
    import audio, shutil, subprocess
    if not shutil.which("aplay"): return None
    dev = os.environ.get("AIRSCAN_AUDIO_DEVICE") or ("plughw:CARD=Headphones,DEV=0" if os.path.exists("/proc/asound/Headphones") else "default")
    return subprocess.Popen(["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(int(audio.FS_AUDIO)), "-c", "1", "-D", dev],
                            stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)


def listen_store(db, dev, band, name, decs, secs):
    """Keep what a listener decoded, and per band how long it has been listened to and what came of it (the hardware card shows this)."""
    fn = dict(receivers.LISTENERS.get(band, [])).get(name)
    if name == "rtl_433":
        try: cars.heard(db, band, decs, secs)                      # first: the messages below would count twice when its log begins
        except Exception: db.rollback(); log.exception("the log of cars")
    getattr(fn, "store", rtl433.store)(db, dev, band, decs, source=name)
    st = meta_get(db, "listen_stats", {}) or {}
    k = f"{dev}:{band}"; e = st.get(k) or dict(secs=0.0, turns=0, decodes=0, since=time.time())
    e.update(secs=round(e["secs"] + secs, 1), turns=e["turns"] + 1, decodes=e["decodes"] + len(decs), last=time.time())
    if decs: e["last_decode"] = time.time(); e["last_model"] = str(decs[-1].get("model"))
    st[k] = e; meta_set(db, "listen_stats", st)
    if decs:
        log.info("%s on %s: %d decode(s): %s", name, band, len(decs), ", ".join(sorted({str(d.get("model")) for d in decs}))[:200])


def listen_decode(dev, band, name, recording, secs, db_path):
    """Runs in the decoder process: the second half of a listener that records first (fn.decode)."""
    fn = dict(receivers.LISTENERS.get(band, []))[name]; c = sqlite3.connect(db_path, timeout=30)
    try:
        key = f"listen:{dev}:{band}:{name}:decoded"; state = meta_get(c, key, {}) or {}
        radio.place(home_of(c))
        try: decs = fn.decode(recording, state)
        except Exception: log.exception("%s on %s: decoding failed", name, band); return
        meta_set(c, key, state); listen_store(c, dev, band, name, decs, secs)
    finally: c.close()


class SessionWatch:
    """While a listening session or recording streams, report its state and notice when it's stopped or changed, on
    its own thread and database connection: a database write that waits on another process must never hold up the
    reads from the dongle (its USB buffer overflows and the audio falls behind)."""
    KEYS = ("id", "mhz", "mode", "pi", "squelch", "decoder")

    def __init__(self, worker, a, st, every=1.0, tick=None):
        self.w, self.a, self.st, self.every, self.tick, self.now = worker, a, st, every, tick, a
        self.ended = False; self._quit = threading.Event()
        self.t = threading.Thread(target=self.run, daemon=True); self.t.start()

    def run(self):
        c = open_db()
        try:
            while not self._quit.wait(self.every):
                try:
                    meta_set(c, "audio_state", dict(self.st))
                    now = meta_get(c, "audio")
                    if not (now and now.get("rx") == self.w.dev and float(now.get("until") or 0) > time.time()
                            and all(now.get(k) == self.a.get(k) for k in self.KEYS)):
                        self.ended = True; return
                    self.now = now
                    if self.tick: self.tick(c)
                except Exception as e:
                    log.debug("session watch: %s", e)
        finally:
            if self.tick:
                try: self.tick(c)
                except Exception as e: log.debug("session watch: %s", e)
            c.close()

    def close(self):
        self._quit.set(); self.t.join(timeout=5)

class Ctx:
    """What a receiver's extras (Receiver.jobs()) get to work with."""
    def __init__(self, w):
        self.w = w; self.db = w.db; self.device = w.dev; self.db_path = DB_PATH; self.log = log; self.bands = []
        self.scheduled = False                               # True: the receiver's tasks run by their time shares, not by their own clocks

    @property
    def settings(self): return self.w.settings

    def wanted(self):
        """Is someone waiting for this receiver?"""
        return self.w.wanted()

    def pending(self):
        pool(); return len(_POOL["pending"])

    def submit(self, fn, *args, max_pending=3):
        ex = pool()
        if len(_POOL["pending"]) >= max_pending: return False
        _POOL["pending"].append(ex.submit(fn, *args)); return True


# ---- the worker ----
class Interrupted(Exception):
    """An automatic capture gave way to someone who wants the receiver."""


class Worker:
    def __init__(self, dev, driver, key, address=None, profile=""):
        self.dev, self.drv, self.key, self.address, self.profile = dev, driver, key, address, profile
        self.db = open_db()
        self.status_key, self.cfg_key = BD.meta_keys(dev)
        self.rx = None; self.cand = None
        self.S = {"state": "starting", "since": time.time()}
        self.settings = {}
        self.sched = rawjobs.Scheduler()
        self.focus = {}
        self.n = 0
        self.listen_state = dict(last=float("-inf"))   # monotonic clock
        self.band_last = {}                                   # band -> monotonic time of its last sweep
        self.times, self.cyc = {}, None                       # smoothed seconds per band sweep / per cycle
        self.unknown_at = float("-inf")                       # monotonic time of the last automatic capture
        self.unknown_s = 0.0                                  # how long it took: not part of the sweeps' share
        self.stop = False
        self.ctx = Ctx(self)
        self.clock, self.ledger = timeshare.Clock(), timeshare.Ledger(dev)
        self.round, self.round_at, self.jobs_said, self.t_state = [], float("-inf"), None, 0.0

    # -- status (meta[status_key]) for the web page and touchscreen --
    def state(self, state, err=None, info=None):
        now = time.time(); S = self.S
        if S.get("state") != state:
            S.update(state=state, since=now)
            if state == "ok": S.pop("err", None)
        if err is not None: S["err"] = str(err)[:300]
        if info is not None: S["info"] = info
        S["doing"] = info if state == "listening" else None
        if state == "ok": S["last_ok"] = now; S.pop("fails", None)
        S.update(updated=now, device=self.dev, driver=self.drv.name, key=self.key,
                 port=self.cand.address if self.cand else self.address, port_present=self._present(),
                 bands=[b for b, d in BD.read_assign(self._meta()).items() if d == self.dev])
        if self.rx is not None:
            S.update(caps=self.rx.caps.to_json(), details=self.rx.status(), gain=getattr(self.rx, "gain", None),
                     gain_max=self.rx.caps.gain[1], info=self.rx.info)
        try: meta_set(self.db, self.status_key, S)
        except Exception as e: log.warning("could not record status: %s", e)

    def _meta(self):
        m = dict(self.db.execute("SELECT key, value FROM meta"))
        BD.load_receivers(m)
        return m

    def _present(self):
        if self.cand is None: return False
        a = self.cand.address
        return os.path.exists(a) if a.startswith("/dev/") else True

    # -- connecting --
    def find(self):
        """The device by its hardware key; it can come back on another address after a reset or replug."""
        return self.drv.find(self.key)

    def connect(self):
        self.cand = self.find()
        if self.cand is None: raise DeviceGone(f"{self.drv.title} {self.key} is not on USB")
        if not self.cand.profile and self.profile: self.cand.profile = self.profile
        self.rx = self.drv.open(self.cand, self.read_settings())
        self.settings = self.read_settings()          # the driver may only know the exact model once it's open
        self.rx.configure(self.settings)
        self.write_legacy()
        log.info("connected: %s on %s", self.rx.info, self.cand.address)

    def close(self):
        if self.rx is not None:
            try: self.rx.close()
            except Exception: pass
        self.rx = None

    # -- settings from the hardware panel (meta[cfg_key]) --
    def read_settings(self):
        schema = {s["key"]: s for s in self.drv.settings(self.cand) + COMMON_SETTINGS} if self.cand else {}
        out = {k: s.get("default") for k, s in schema.items()}
        cfg = meta_get(self.db, self.cfg_key, {}) or {}
        for k, v in cfg.items():
            s = schema.get(k)
            if s and s.get("type") == "number":
                try:
                    v = float(v); v = min(max(v, s.get("min", v)), s.get("max", v)); v = int(v) if float(v).is_integer() and s.get("step") is None else v
                except (TypeError, ValueError): continue
            out[k] = v
        out.setdefault("dwell_ms", 250); out.setdefault("extra_every", 5); out.setdefault("raw_every", 3)
        return out

    def apply_settings(self):
        new = self.read_settings()
        changed = {k: v for k, v in new.items() if self.settings.get(k) != v}
        if not changed: return
        self.settings = new
        for note in self.rx.configure({k: v for k, v in changed.items() if k not in GENERIC}):
            self.db.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)", (time.time(), note, time.time(), "system"))
        self.write_legacy()
        log.info("settings now: %s", ", ".join(f"{k} {v}" for k, v in sorted(self.settings.items())))

    def write_legacy(self):
        """The keys web.py and the touchscreen read for the two original receivers."""
        if self.dev not in ("sdr24", "sdr5"): return
        mk = (lambda k: k) if self.dev == "sdr24" else (lambda k: f"sdr5_{k}")
        for k in ("gain", "dwell_ms"):
            v = getattr(self.rx, "gain", None) if k == "gain" else self.settings.get(k)
            if v is not None: meta_set(self.db, mk(k), str(v), commit=False)
        self.db.commit()

    # -- sweeping --
    def sweep_band(self, band, primary):
        B = BD.BANDS[band]; P = self.rx.plan(band, B); freq = B["freq"]; caps = self.rx.caps
        dwell = self.settings["dwell_ms"] if (primary or caps.spectrum == "host") else EXTRA_DWELL_MS
        if B.get("dwell_ms"): dwell = B["dwell_ms"]                   # e.g. the whole-range survey: short dwell, many tunings
        per_m, per_x, nff = {}, {}, 0
        for lo in P["los"]:
            ax, m, x, n = self.rx.spectrum(lo, dwell, bw=P["bw"], res=B["step"]) if caps.spectrum == "host" else \
                self.rx.spectrum(lo, dwell, bw=P["bw"])
            nff += n
            if P.get("spurs"):
                m = hostdsp.patch_spurs(m, ax, lo, caps.xtal, caps.spur_width); x = hostdsp.patch_spurs(x, ax, lo, caps.xtal, caps.spur_width)
            per_m[lo], per_x[lo] = (ax, m), (ax, x)
        m, x = hostdsp.stitch(freq, P, per_m), hostdsp.stitch(freq, P, per_x)
        cov = P.get("cover")
        if cov:                                   # parts of the band this receiver can't hear: flat at its floor
            out = (freq < cov[0]) | (freq > cov[1])
            if out.any() and (~out).any():
                fl = float(np.percentile(m[~out], 5)); m[out] = fl; x[out] = fl
        return m, x, nff

    def sweep_focus(self, cfg):
        key = (cfg["lo"], cfg["hi"])
        if self.focus.get("key") != key:
            plan = self.rx.focus_plan(*key)
            self.focus.update(key=key, plan=plan)
            self.db.execute("DELETE FROM band_sweeps WHERE band = 'focus'")
            self.db.execute("DELETE FROM metrics WHERE ch = ?", (FOCUS_CODE,))
            meta_set(self.db, "focus_grid", dict(f_lo=float(plan["freq"][0]), step=plan["step"], n=len(plan["freq"]), lo=plan["lo"], hi=plan["hi"],
                                                 rate_msps=self.rx.caps.rates[plan["rate"]] / 1e6, bins=plan["bins"], los=plan["los"],
                                                 bw=plan["bw"], device=self.dev))
            log.info("focus mode: %.3f-%.3f MHz, %d LO(s), %.1f kHz bins", plan["lo"], plan["hi"], len(plan["los"]), plan["step"] * 1000)
        plan = self.focus["plan"]; caps = self.rx.caps
        per_m, per_x = {}, {}
        for lo in plan["los"]:
            ax, m, x, _ = self.rx.spectrum(lo, self.settings["dwell_ms"], bw=plan["bw"], rate=plan["rate"], bins=plan["bins"], dc_khz=20)
            w = 0.3 if caps.spectrum == "onboard" else caps.spur_width          # ESP32 spurs are ~0.5 MHz wide at any resolution
            lo_r = float(ax[len(ax) // 2]) if len(ax) else lo
            per_m[lo] = (ax, hostdsp.patch_spurs(m, ax, lo_r, caps.xtal, w)); per_x[lo] = (ax, hostdsp.patch_spurs(x, ax, lo_r, caps.xtal, w))
        P = dict(los=plan["los"], join="nearest")
        m2, x2 = hostdsp.stitch(plan["freq"], P, per_m), hostdsp.stitch(plan["freq"], P, per_x)
        ts = time.time()
        self.db.execute("INSERT OR REPLACE INTO band_sweeps VALUES (?,?,?,?)", ("focus", ts, m2.astype(np.float16).tobytes(), x2.astype(np.float16).tobytes()))
        self.db.executemany("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)",
                            [(ts, *r) for r in region_metrics(plan["freq"], {FOCUS_CODE: ("Focus", plan["lo"], plan["hi"])}, m2, x2)])
        self.db.commit()

    def read_focus(self, meta):
        try: cfg = json.loads(meta.get("scan_cfg") or '{"mode": "full"}')
        except Exception: cfg = {"mode": "full"}
        if cfg.get("mode") != "focus": return None
        lo, hi = float(cfg.get("lo", 0)), float(cfg.get("hi", 0))
        if not (lo < hi and 0.01 <= hi - lo <= 300): return None
        owner = cfg.get("device") or BD.focus_owner(lo, hi, meta)
        if owner != self.dev: return None
        return dict(cfg, lo=lo, hi=hi)

    # -- raw captures --
    def raw_jobs(self, mine):
        every = int(self.settings.get("raw_every") or 0)
        if not every or not mine: return
        slow = self.rx.caps.iq_seconds >= 0.5         # slow link (the CH340 ESP32: ~1.5 s): one capture every N cycles
        count = (1 if self.n % every == 1 or every == 1 else 0) if slow else every
        if not count: return
        plans = {b: self.rx.plan(b, BD.BANDS[b]) for b in mine}
        for j in self.sched.next_jobs(self.rx, mine, plans, count):
            if not j.get("sync") and self.ctx.pending() >= (3 if slow else 2): break   # the decoder is the bottleneck, not the capture
            self.raw_job(j)

    def raw_job(self, j):
        base = self.rx.gain if hasattr(self.rx, "gain") else None
        gain = base; ts = time.time()
        try:
            if j.get("gain_drop") and RAW_GAIN_DROP and base is not None:
                self.sched.s["g"] += 1
                if self.sched.s["g"] % 2 == 0:
                    gain = max(self.rx.caps.gain[0], base - RAW_GAIN_DROP); self.rx.set_gain(gain)
            self.rx.set_bandwidth(j["bw"])
            x, fs, raw = self.rx.capture_iq(j["fc"], j["rate"], min(16380, self.rx.caps.max_iq))
        finally:
            if gain != base: self.rx.set_gain(base)
            self.rx.set_bandwidth(self.rx.caps.bw_max)
        fc = j["fc"] if j["kind"] != "ble" else j["fc"] - 3
        if x is None:
            res = {"error": "capture failed"}
        elif j.get("sync"):
            import rawiq
            res = rawiq.ble_decode(x, fs, -3e6, j["target"])
        else:
            self.ctx.submit(rawjobs.worker_store, j["kind"], j["target"], fc, ts, x, raw, fs, gain, self.dev, DB_PATH)
            return
        res.update(gain=gain, fs=fs, device=self.dev)
        self.db.execute("INSERT OR REPLACE INTO rawcap VALUES (?,?,?,?,?)", (ts, j["kind"], j["target"], fc, json.dumps(res, default=rawjobs._jsonable)))
        self.db.commit()

    # -- listeners: continuous decoding for a few seconds (rtl_433 on the ISM bands, radio stations) --
    def listen(self, mine):
        """Run what's due. Listeners share listen_s every listen_every_s, one turn each; one with a schedule of its own
        (fn.schedule: the names of its two settings) runs by its own clock instead."""
        now = meta_get(self.db, "listen_now")
        if now and now.get("band") in mine: return Worker._listen_now(self, now["band"], int(now.get("turns") or 1))
        Worker.listen_own(self, mine); L = self.listen_state
        shared = [(b, name, fn) for b in mine for name, fn in receivers.LISTENERS.get(b, [])
                  if not getattr(fn, "schedule", None) and getattr(fn, "available", lambda: True)()]
        secs = float(self.settings.get("listen_s") or 0); every = float(self.settings.get("listen_every_s") or 60)
        if not secs or time.monotonic() - L["last"] < every: return
        # a band where hours of listening brought nothing waits longer, which leaves more turns for those that do
        st = meta_get(self.db, "listen_stats", {}) or {}
        quiet = {b for b in mine for e in [st.get(f"{self.dev}:{b}")] if e and e["secs"] >= QUIET_AFTER_S and time.time() - e.get("last_decode", 0) > 2 * 86400}
        waited = lambda j: time.monotonic() - L.get(j[:2], float("-inf"))
        shared = [j for j in shared if waited(j) >= max(getattr(j[2], "every_s", 0), QUIET_EVERY_S if j[0] in quiet else 0)]
        if not shared: return
        b, name, fn = max(shared, key=waited); L["last"] = L[(b, name)] = time.monotonic()
        Worker._listen_to(self, b, name, fn, secs)

    def listen_own(self, mine):
        """Listeners with a schedule of their own that are due. Also called between the bands of a cycle: a cycle can take longer
        than their interval. They give way to anyone who wants the receiver; a setting that is 0 or missing turns one off."""
        T = self.listen_state.setdefault("own", {})
        for b in mine:
            for name, fn in receivers.LISTENERS.get(b, []):
                if not getattr(fn, "schedule", None) or not getattr(fn, "available", lambda: True)(): continue
                secs, every = (float(self.settings.get(k) or 0) for k in fn.schedule)
                if every and hasattr(fn, "every"): every = fn.every(self.db, every)
                if not secs or not every or time.monotonic() - T.get((b, name), float("-inf")) < every: continue
                if self.wanted(): return
                T[(b, name)] = time.monotonic()
                try: Worker._listen_to(self, b, name, fn, secs)
                except (DeviceGone, NotAnswering): raise
                except Exception: log.exception("%s on %s", name, b)        # one listener's fault doesn't stop the sweeps

    def _listen_now(self, band, turns):
        """Someone asked for a band's own-schedule listeners at once (a pass over every radio station): turn after turn, until done or
        until someone wants the receiver for something else."""
        self.db.execute("DELETE FROM meta WHERE key = 'listen_now'"); self.db.commit()
        fns = [(n, f) for n, f in receivers.LISTENERS.get(band, []) if getattr(f, "schedule", None) and getattr(f, "available", lambda: True)()]
        for _ in range(min(turns, 20)):
            for name, fn in fns:
                while self.ctx.pending() >= 2 and not self.wanted(): time.sleep(0.2)          # each recording waits in memory
                if self.wanted(): return
                Worker._listen_to(self, band, name, fn, float(self.settings.get(fn.schedule[0]) or 10))
                self.listen_state.setdefault("own", {})[(band, name)] = time.monotonic()

    def _listen_to(self, b, name, fn, secs):
        """One turn of one listener: fn(rx, band, seconds) -> decodes. With fn.decode it only records, and fn.decode(recording, state)
        makes the decodes in the decoder process, so the receiver is free meanwhile. Each half keeps a `state` (JSON) of its own between turns; fn finds decode's in state["decoded"]."""
        own_gain = getattr(fn, "gain", None) == "own"; later = getattr(fn, "decode", None)
        if later and self.ctx.pending() >= 3: return                # the decoder is behind: a recording would be thrown away
        g0 = getattr(self.rx, "gain", None); lg = self.settings.get("listen_gain", 49.6); self.rx.home = home_of(self.db); radio.place(self.rx.home)
        rtl433.learn(unknowns.rules(self.db)); self.rx.wanted = getattr(self, "wanted", None)       # a long recording stops when someone wants the receiver
        hush = BD.BANDS[b]["f_lo"] < SCREEN_NOISE_MHZ
        self.rx.hush = (lambda s: screenctl.hold(os.path.dirname(DB_PATH), self.dev, s)) if hush else None     # for a listener that takes longer than `secs`
        skey = f"listen:{self.dev}:{b}:{name}"; state = None; t0 = time.monotonic()
        if later: state = dict(meta_get(self.db, skey, {}) or {}, decoded=meta_get(self.db, skey + ":decoded", {}) or {})
        try:
            if hush: self.rx.hush(secs + 5); time.sleep(HUSH_LEAD_S)     # let a redraw finish
            if g0 is not None and lg not in (None, "") and not own_gain: self.rx.set_gain(float(lg))
            decs = fn(self.rx, b, secs, state) if later else fn(self.rx, b, secs)
        finally:
            if hush: screenctl.release(os.path.dirname(DB_PATH), self.dev)
            if g0 is not None: self.rx.set_gain(g0)
            self.rx.set_bandwidth(self.rx.caps.bw_max)
            if getattr(self, "ledger", None): self.ledger.add(f"listen:{b}:{name}", time.monotonic() - t0)
        if later:
            state.pop("decoded", None); meta_set(self.db, skey, state)         # the decoder process writes its own part, maybe right now
            if decs is not None: self.ctx.submit(listen_decode, self.dev, b, name, decs, secs, DB_PATH)
        else: listen_store(self.db, self.dev, b, name, decs, secs)

    # -- "Capture I/Q" from the page --
    # ---- audio: demodulate one station and send it to the web page (UDP to the web server) and/or the Pi's speaker ----
    def audio_request(self, meta):
        try: a = json.loads(meta.get("audio") or "null")
        except ValueError: a = None
        return a if a and a.get("rx") == self.dev and float(a.get("until") or 0) > time.time() else None

    def run_audio(self, a):
        """A listening session (audio to the browser / Pi speaker), a picture decode on that audio (a['decoder']:
        wefax, sstv or auto) or a raw recording (mode 'iq': the I/Q itself, for satellite pictures)."""
        import audio, socket
        from receivers.base import Receiver
        if a.get("mode") == "soundlink": return self.run_soundlink(a)
        if type(self.rx).stream is Receiver.stream: raise RuntimeError("this receiver can't stream continuously (needed for audio)")
        rate = int(a.get("rate") or audio.RATE_CODE)
        if rate not in self.rx.caps.rates: raise RuntimeError(f"this receiver has no {rate / 1e3:g} kS/s rate")
        if a.get("mode") == "iq": return self.run_record_iq(a, rate)
        if a.get("mode") == "follow": return self.run_follow(a)
        if a.get("mode") == "aircraft": return self.run_aircraft(a)
        if a.get("mode") == "sensors": return self.run_sensors(a)
        mode = a.get("mode") or audio.auto_mode(a["mhz"])
        radio.place(home_of(self.db)); dem = audio.Demodulator(mode, squelch=a.get("squelch"), deemph=None if radio.US or mode != "wfm" else 50e-6)      # the treble boost to undo
        fc = float(a["mhz"]) - dem.offset / 1e6
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        dst = ("127.0.0.1", int(os.environ.get("AIRSCAN_AUDIO_PORT", "8091")))
        head = b"ASA1" + str(a["id"]).encode()[:16].ljust(16)
        play = pi_speaker() if a.get("pi") else None
        dec = None; dig = None; made = []; failed = None
        if mode == "nfm" and not a.get("decoder"): import digital; dig = digital.Listener()      # P25 speech instead of its buzz
        if a.get("decoder"):
            import imaging
            def on_done(m): made.append(m["id"]); log.info("picture %s: %s, %d lines", m["id"], m.get("mode"), m["lines"])
            dec = imaging.Decoder(a["decoder"], IMG_DIR, str(a["id"]), a["mhz"], on_done=on_done)
        live = None; todo = []
        if mode == "wfm" and rate == audio.RATE_CODE and radio.listen.available():      # who's on, from the same I/Q (a Pi 3 has no time for it)
            live = radio.Live(a["mhz"], self.rx.caps.rates[rate])
        def tick(c):
            while todo: rtl433.store(c, self.dev, "fm", [todo.pop(0)], source="radio")
        log.info("audio: %.4f MHz %s on %s%s%s", a["mhz"], mode, self.dev, " (Pi speaker)" if play else "",
                 f" decoding {a['decoder']}" if dec else "")
        self.state("listening", info=f"{a['mhz']:g} MHz {mode}" + (f" ({a.get('label') or a['decoder']})" if dec else ""))
        st = dict(id=a["id"], rx=self.dev, mhz=a["mhz"], mode=mode, state="playing", pi=bool(play), started=time.time(),
                  decoder=a.get("decoder"), label=a.get("label"), rec=a.get("rec"))
        same = datamodes.same
        alerts = same.Watch(audio.FS_AUDIO) if mode == "nfm" and any(abs(f - a["mhz"]) < 0.005 for f in same.CHANNELS) else None
        t_check = 0.0; n_out = 0; watch = SessionWatch(self, a, st, tick=tick if live else None)
        try:
            t_run = time.monotonic(); busy = 0.0; n_in = 0
            for x, _raw in self.rx.stream(fc, rate, SESSION_MAX_S, chunk=32768):
                t_p = time.monotonic(); n_in += len(x)
                pcm16 = dem.process(x)
                if dig: pcm16 = dig.feed(dem.disc, pcm16, dem.open)
                pcm = pcm16.tobytes(); n_out += len(pcm) // 2
                if dec: dec.feed(pcm16)
                if live: live.feed(x)
                for al in alerts.feed(dem.disc) if alerts and dem.disc is not None else ():
                    log.info("weather alert on %.3f MHz: %s", a["mhz"], al["summary"])
                    al.pop("t"); rtl433.store(self.db, self.dev, "noaawx", [dict(al, ts=time.time(), freq_mhz=float(a["mhz"]))], source="SAME")
                for i in range(0, len(pcm), 8192): sock.sendto(head + pcm[i:i + 8192], dst)
                if play:
                    try: play.stdin.write(pcm)
                    except (BrokenPipeError, OSError): play = None
                busy += time.monotonic() - t_p
                if time.monotonic() - t_check >= 1.0 or self.stop:
                    t_check = time.monotonic(); el = t_check - t_run
                    st.update(load=round(busy / el, 2) if el else None, realtime=round(n_in / self.rx.caps.rates[rate] / el, 2) if el else None)
                    st.update(level_db=dem.level_db, squelch_open=dem.open if dem.squelch else None, seconds=round(n_out / audio.FS_AUDIO, 1), ts=time.time())
                    if dec: st["pictures"] = dec.status()
                    if dig: st["digital"] = dig.text
                    if live and live.item:
                        st["station"] = {k: live.item[k] for k in ("title", "line", "fields")}; d = live.due()
                        if d: todo.append(d)
                    if self.stop or watch.ended: break
        except Exception as e: failed = e; raise
        finally:
            watch.close()
            sock.close()
            if dec:
                dec.close(); s = n_out / audio.FS_AUDIO
                picture_try(DB_PATH, kind=a["decoder"], mhz=a["mhz"], label=a.get("label"), seconds=round(s), got=len(made), ts=st["started"],
                            why=None if made else f"the receiver stopped: {failed}" if failed else pictures.why_none(a["decoder"], a["mhz"], s, dec.toned, dec.began, dec.tonal))
            if play:
                try: play.stdin.close(); play.wait(timeout=3)
                except Exception: play.kill()
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("audio: stopped after %.0f s", n_out / audio.FS_AUDIO)

    def run_follow(self, a):
        """Follow the picked police/fire/EMS channels or the walkie-talkie channels (follow.py): sound to the browser and/or the
        speaker, calls to that source's log and, for walkie-talkies, to WAV files."""
        import channels, digital, follow, socket, walkies
        src = walkies.Source(CALL_DIR, a.get("record", True), a.get("only")) if a.get("what") == "walkies" else channels.Source()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dst = ("127.0.0.1", int(os.environ.get("AIRSCAN_AUDIO_PORT", "8091")))
        head = b"ASA1" + str(a["id"]).encode()[:16].ljust(16); play = pi_speaker() if a.get("pi") else None
        can = lambda f: any(lo <= f <= hi for lo, hi in self.rx.caps.ranges)
        src.load(self.db); self.db.commit(); box = dict(n=0); done = []
        st = dict(id=a["id"], rx=self.dev, mode="follow", what=a.get("what"), state="scanning", pi=bool(play), started=time.time(), calls=0)
        def tick(c):                                       # on the watch's thread and connection: store calls, pick up changed channels
            while done: src.add(c, done[0]); c.commit(); done.pop(0)
            box["n"] += 1
            if box["n"] % 3 == 0: src.load(c); c.commit()
        def on_audio(pcm):
            nonlocal play
            src.audio(pcm); b = pcm.tobytes()
            for i in range(0, len(b), 8192): sock.sendto(head + b[i:i + 8192], dst)
            if play:
                try: play.stdin.write(b); play.stdin.flush()
                except (BrokenPipeError, OSError): play = None
        def on_call(k):
            src.ended(k)
            if k.get("error"): log.warning("follow: %s", k["error"])
            done.append(k); st["calls"] += 1; st["last_call"] = dict(k, text=digital.describe(k["kind"], k["info"]) if k.get("info") else None)
        def on_state(**k):
            if k.get("mhz") and (k.get("tone") or k.get("info")): k["name"] = src.name(k["mhz"], k["tone"], k.get("info"))
            st.update(k, ts=time.time())
        watch = SessionWatch(self, a, st, tick=tick)
        self.state("listening", info=f"following {src.what}"); log.info("follow: %s, started on %s", src.what, self.dev)
        try:
            follow.Follower(self.rx, lambda: src.chans(can), on_audio, on_call, on_state,
                            stop=lambda: self.stop or watch.ended, skip=lambda: watch.now.get("skip"), on_drop=src.drop, **src.options).run()
        finally:
            watch.close(); sock.close()
            for k in done: src.add(self.db, k)    # a call cut short by Stop ends after the watch has
            self.db.commit()
            if play:
                try: play.stdin.close(); play.wait(timeout=3)
                except Exception: play.kill()
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("follow: stopped, %d calls", st["calls"])

    def run_aircraft(self, a):
        """Stay on 1090 MHz while someone watches the aircraft: what's heard is stored every few seconds, with no gaps."""
        from receivers import adsb
        code = adsb.rate(self.rx)
        if code is None: raise RuntimeError("this receiver has no 2.4 MS/s rate (needed for aircraft)")
        fs = self.rx.caps.rates[code]; g0 = getattr(self.rx, "gain", None); lg = self.settings.get("listen_gain", 49.6)
        st = dict(id=a["id"], rx=self.dev, mode="aircraft", mhz=a.get("mhz"), state="playing", started=time.time(), aircraft=0, messages=0)
        box = dict(due=None)                                 # stored on the watch's thread: a busy database must not hold up the radio
        def tick(c):
            items, box["due"] = box["due"], None
            if items: rtl433.store(c, self.dev, "adsb", items, source="ADS-B")
        self.state("listening", info="watching aircraft"); log.info("aircraft: started on %s", self.dev)
        watch = SessionWatch(self, a, st, tick=tick); mark = dict(m=time.monotonic(), t=time.time())
        class Over(Exception): pass
        def on_block():
            if self.stop or watch.ended: raise Over
            if time.monotonic() - mark["m"] < AIR_LIVE_S: return
            items = adsb.TRACK.report(mark["t"]); mark.update(m=time.monotonic(), t=time.time()); adsb.TRACK.forget(mark["t"])
            box["due"] = (box["due"] or []) + items; st.update(aircraft=len(items), ts=time.time())
        try:
            if g0 is not None and lg not in (None, ""): self.rx.set_gain(float(lg))
            self.rx.tune(float(a["mhz"])); adsb.TRACK.home = home_of(self.db)
            adsb.receive(self.rx.stream(None, code, SESSION_MAX_S), fs, adsb.TRACK, on_block=on_block)
        except Over: pass
        finally:
            watch.close()
            if g0 is not None: self.rx.set_gain(g0)
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("aircraft: stopped")

    def run_sensors(self, a):
        """Stay on one sensor band while someone waits for a remote, doorbell or sensor. The I/Q comes without gaps and is decoded
        a few seconds at a time on another thread, so the receiver never waits for rtl_433. The stream is cut where nothing is being
        sent, so no message is split, unless it never goes quiet."""
        band = a["band"]; fc, code, fs = rtl433.live_window(self.rx, band); folder = os.path.dirname(DB_PATH)
        g0 = getattr(self.rx, "gain", None); lg = self.settings.get("listen_gain", 49.6); hush = BD.BANDS[band]["f_lo"] < SCREEN_NOISE_MHZ
        st = dict(id=a["id"], rx=self.dev, mode="sensors", mhz=a.get("mhz"), band=band, state="playing", started=time.time(), messages=0)
        rtl433.learn(unknowns.rules(self.db)); q = queue.Queue(maxsize=4)
        def decode():
            c = open_db()
            try:
                while (blocks := q.get()) is not None:
                    secs = sum(len(x) for x, _ in blocks) / fs
                    try:
                        decs = rtl433.decode_stream(blocks, fs, fc, flex=rtl433.flex_for(band)); listen_store(c, self.dev, band, "rtl_433", decs, secs)
                        st["messages"] += len(decs)
                    except Exception: log.exception("listening live on %s", band)
            finally: c.close()
        self.state("listening", info=f"listening live on {fc:g} MHz"); log.info("sensors: live on %s, %s", band, self.dev)
        t = threading.Thread(target=decode, daemon=True); t.start(); watch = SessionWatch(self, a, st); blocks, n, pw = [], 0, []
        chunk = max(1, int(fs / 4) // 16384) * 16384          # the dongle reads in steps of 256 samples; any other size loses the rest
        try:
            if hush: screenctl.hold(folder, self.dev, SENSOR_LIVE_S + 10); time.sleep(HUSH_LEAD_S)
            if g0 is not None and lg not in (None, ""): self.rx.set_gain(float(lg))
            self.rx.tune(fc)
            for b in self.rx.stream(None, code, SESSION_MAX_S, chunk=chunk):
                blocks.append(b); n += len(b[0]); pw.append(rtl433.powers(b[0], fs)); over = self.stop or watch.ended
                if not over and (n < SENSOR_LIVE_S * fs or n < 2 * SENSOR_LIVE_S * fs and not rtl433.quiet_end(np.concatenate(pw))): continue
                if hush and not over: screenctl.hold(folder, self.dev, SENSOR_LIVE_S + 10)
                try: q.put_nowait(blocks)
                except queue.Full: log.warning("listening live on %s: rtl_433 can't keep up, %.0f s left out", band, n / fs)
                blocks, n, pw = [], 0, []; st["ts"] = time.time()
                if over: break
        finally:
            while t.is_alive():                                # wait for room in the queue, unless the thread that empties it has died
                try: q.put(None, timeout=1); break
                except queue.Full: pass
            t.join(timeout=30); watch.close()
            if hush: screenctl.release(folder, self.dev)
            if g0 is not None: self.rx.set_gain(g0)
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("sensors: stopped, %d message(s)", st["messages"])

    def run_soundlink(self, a):
        """Play a soundbar's wireless speaker link (soundlink.py): the board records without gaps and sends only the start of each
        burst (2.6 ms over SPI, because a packet can come right behind another sender's); another process (soundlink.Remote) turns them into sound, so that the board is always read in time."""
        import audio, soundlink, socket
        if "gapfree4" not in self.rx.caps.features: raise RuntimeError("this receiver can't record without gaps (needed for this link)")
        code = next((k for k, v in self.rx.caps.rates.items() if v == 4e6), None)
        if code is None: raise RuntimeError("this receiver has no 4 MS/s rate (needed for this link)")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dst = ("127.0.0.1", int(os.environ.get("AIRSCAN_AUDIO_PORT", "8091")))
        head = b"ASA1" + str(a["id"]).encode()[:16].ljust(16); play = pi_speaker() if a.get("pi") else None
        st = dict(id=a["id"], rx=self.dev, mode="soundlink", mhz=a["mhz"], state="playing", pi=bool(play), started=time.time(), label=a.get("label"), talking=False)
        g0 = getattr(self.rx, "gain", None); heard = 0.0
        def sound(b):
            nonlocal play, heard
            heard = time.monotonic()
            for i in range(0, len(b), 8192): sock.sendto(head + b[i:i + 8192], dst)               # a long gap bridged is more than one packet holds
            if play:
                try: play.stdin.write(b); play.stdin.flush()
                except (BrokenPipeError, OSError): play = None
        live = soundlink.Remote(4e6, a["mhz"], audio.FS_AUDIO, sound)
        def report(): st.update(live.state(), talking=time.monotonic() - heard < 1, ts=time.time())
        self.state("listening", info="soundbar link"); log.info("soundbar link: started on %s", self.dev)
        def pick(_db): live.channel = int(watch.now.get("channel") or 0); report()              # can change while it plays
        live.channel = int(a.get("channel") or 0); watch = SessionWatch(self, a, st, every=0.5, tick=pick)
        try:
            self.rx.set_gain(min(65, self.rx.caps.gain[1])); self.rx.set_bandwidth(11); self.rx.tune(a["mhz"])
            going = lambda: not (self.stop or watch.ended); burst = 2600; usb = not getattr(getattr(self.rx, "d", None), "spi", None)       # USB is too slow for whole packets all the time, but only those show that half of them are missing
            can = "gapfree_hop" in self.rx.caps.features; wide = next((k for k, v in self.rx.caps.rates.items() if v == 8e6), code)
            other = None; seek = time.monotonic(); wait = 5; quit_at = seek + SESSION_MAX_S; gone = []
            while going() and time.monotonic() < quit_at:
                def on():
                    if can and live.state()["half"] and time.monotonic() > seek + wait: gone.append(1)               # half of the packets are missing
                    if not live.alive(): raise RuntimeError("the soundbar decoder stopped")
                    return going() and not gone and not (usb and burst > 620 and live.now["packets"] >= 300)
                more = dict(hop=(other, 1e6 * live.cycle, 300, 1500, 200)) if other else {}
                self.rx.record(code, quit_at - time.monotonic(), 6, on, bits=4, burst_us=burst, on_frame=live.feed, **more)
                if not going(): break
                if not gone:
                    if burst == 620 or not usb or live.now["packets"] < 300: break
                    burst = 620; live.hop(other); continue
                gone.clear()
                got = soundlink.find_other(self.rx, wide, a["mhz"], np.array(live.start, np.uint8), going, other or self.__dict__.get("link_other"))
                log.info("soundbar link: the other channel is %s", f"at {got[1]:g} MHz" if got else "not found")
                other = got[0] if got else None; self.link_other = other or self.__dict__.get("link_other"); seek = time.monotonic(); wait = 10 if got else min(300, 4 * wait)
                st["other"] = got[1] if got else None; live.hop(other); self.rx.tune(a["mhz"])
        finally:
            live.close(); watch.close(); report(); sock.close(); self.rx.set_bandwidth(self.rx.caps.bw_max)
            if g0 is not None: self.rx.set_gain(g0)
            if play:
                try: play.stdin.close(); play.wait(timeout=3)
                except Exception: play.kill()
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("soundbar link: stopped, %s", live.now)

    def _same_session(self, a):
        """Still the session we started? The browser's keep-alive moves 'until'; a new station or mode restarts."""
        now_a = self.audio_request(self._meta())
        return not self.stop and now_a and all(now_a.get(k) == a.get(k) for k in ("id", "mhz", "mode", "pi", "squelch", "decoder"))

    def run_record_iq(self, a, rate):
        """Record raw I/Q (8-bit unsigned interleaved, 'cu8') centred on a['mhz'] to data/baseband, then hand it to
        SatDump if it's installed (in the background, so the receiver goes back to work)."""
        os.makedirs(BB_DIR, exist_ok=True)
        fs = self.rx.caps.rates[rate]
        name = f"{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{a['mhz']:g}MHz-{int(fs)}sps-{a['id']}"
        path = os.path.join(BB_DIR, name + ".cu8")
        meta = dict(id=a["id"], file=name + ".cu8", mhz=a["mhz"], fs=fs, format="cu8", label=a.get("label"), sat=a.get("sat"),
                    pipeline=a.get("pipeline"), started=time.time(), state="recording", rx=self.dev, rec=a.get("rec"))
        jpath = os.path.join(BB_DIR, name + ".json")
        def put(**kw):
            meta.update(kw); tmp = jpath + ".tmp"
            with open(tmp, "w") as f: json.dump(meta, f)
            os.replace(tmp, jpath)
        put()
        self.state("listening", info=f"recording {a['mhz']:g} MHz" + (f" ({a['label']})" if a.get("label") else ""))
        st = dict(id=a["id"], rx=self.dev, mhz=a["mhz"], mode="iq", state="recording", started=time.time(), label=a.get("label"), rec=a.get("rec"))
        log.info("recording I/Q: %.4f MHz at %g kS/s on %s -> %s", a["mhz"], fs / 1e3, self.dev, name)
        n = 0; t_check = 0.0; peak = 0.0; watch = SessionWatch(self, a, st)
        try:
            with open(path, "wb") as f:
                for x, raw in self.rx.stream(float(a["mhz"]), rate, SESSION_MAX_S, chunk=65536):
                    if raw is not None and raw.dtype == np.uint8: b = raw              # cu8 straight from the dongle
                    elif raw is not None: b = (np.asarray(raw, np.int16) + 128).clip(0, 255).astype(np.uint8)
                    else: b = (np.stack([x.real, x.imag], 1) * 127.5 + 127.5).clip(0, 255).astype(np.uint8)
                    f.write(b.tobytes()); n += len(b)
                    if time.monotonic() - t_check >= 1.0 or self.stop:
                        t_check = time.monotonic()
                        lvl = float(np.mean(np.abs(x) ** 2)) if len(x) else 0.0; peak = max(peak, lvl)
                        st.update(seconds=round(n / fs, 1), mb=round(2 * n / 1e6, 1), ts=time.time())
                        if self.stop or watch.ended: break
        finally:
            watch.close()
            put(state="recorded", seconds=round(n / fs, 1), bytes=2 * n, ended=time.time())
            st.update(state="stopped", ts=time.time()); meta_set(self.db, "audio_state", st)
            log.info("recording I/Q: %.0f s, %.0f MB", n / fs, 2 * n / 1e6)
        if a.get("pipeline"): threading.Thread(target=satdump_decode, args=(path, meta, put), daemon=True).start()
        prune_baseband()

    def iq_request(self, meta):
        try: q = json.loads(meta.get("iq_req") or "null")
        except Exception: q = None
        return q if q and q.get("device") == self.dev and q.get("state") == "queued" else None

    def _iq_set(self, q, **kw):
        q.update(kw)
        if not q.get("auto"): meta_set(self.db, "iq_req", q)          # that slot is the page's

    def wanted(self):
        """Does someone want this receiver now: to listen, follow, record, or capture I/Q themselves?"""
        meta = self._meta()
        return bool(self.stop or self.audio_request(meta) or self.iq_request(meta))

    def capture_unknown(self, band, x):
        """If the sweep just made shows a signal nothing could name, record it while it's there (unknowns.py)."""
        if not self.settings.get("unknown_iq", True) or time.monotonic() - self.unknown_at < unknowns.EVERY_S or self.ctx.pending() >= 3: return
        k = unknowns.due(self.db, band, BD.BANDS[band]["freq"], x)
        if not k or self.wanted(): return
        self.unknown_at = time.monotonic()
        q = unknowns.request(self.db, k, self.rx.caps.bw_max, IQ_DIR, self.dev)
        log.info("unknown signal %d at %.3f MHz on %s: capturing it", k["id"], k["center"], band); t0 = time.monotonic()
        try:
            if not self.run_iq(q):
                unknowns.release(self.db, q); unknowns.missed(self.db, k["id"])
                log.info("unknown signal %d: nothing there now; will try again later", k["id"])
        except Interrupted:
            unknowns.release(self.db, q, retry=True); self.unknown_at = float("-inf")
            log.info("unknown signal %d: gave way; will try again", k["id"])
        except (DeviceGone, NotAnswering): unknowns.release(self.db, q); raise
        except Exception as e:
            log.warning("unknown signal %d: %s", k["id"], e); unknowns.release(self.db, q); unknowns.missed(self.db, k["id"])
        finally: self.unknown_s = time.monotonic() - t0; self.ledger.add("unknown", self.unknown_s)

    def run_iq(self, q):
        """Capture and hand over to the decoder process. False if an automatic capture caught nothing."""
        import iqanalyse
        if q.get("gapfree"): return self.run_rec(q)
        os.makedirs(IQ_DIR, exist_ok=True)
        lo, hi = float(q["lo"]), float(q["hi"])
        fc, code, fs, bw = self.rx.slow_plan(lo, hi, float(q["msps"])) if q.get("msps") else self.rx.iq_plan(lo, hi)
        want, max_s = int(q.get("n", 24)), float(q.get("seconds", 20))
        caps = self.rx.caps; n = min(caps.max_iq, 65536 if caps.spectrum == "host" else 16380)
        try:
            self.rx.set_bandwidth(bw); fc = self.rx.tune(fc)
            self._iq_set(q, state="capturing", fc=fc, fs=fs, bw=bw, got=0, tried=0, started=time.time())
            log.info("I/Q dwell %.3f-%.3f MHz: LO %.3f MHz, %.3g MS/s, filter %.3g MHz, up to %d active captures in %.0f s", lo, hi, fc, fs / 1e6, bw, want, max_s)
            caps_, idle, looks, tried = [], [], [], 0; floor = np.inf
            off = ((lo + hi) / 2 - fc) * 1e6; span = max((hi - lo) * 1e6, 50e3)
            if q.get("case"): screenctl.irregular(max_s + 1)
            t_look = time.monotonic()
            t_end = time.monotonic() + max_s          # monotonic: the Pi's clock jumps when NTP syncs after boot
            drawn = lambda: screenctl.redraws(looks[0][0] - 1, time.time())
            # a case gets its whole time, so signals that come every second or two are caught; the page's captures end sooner
            while time.monotonic() < t_end and (q.get("case") or tried < want * 8) and \
                    (len(caps_) < want or (q.get("case") and unknowns.screen_undecided(looks, drawn()))):
                if q.get("auto") and time.monotonic() - t_look >= 0.5:
                    t_look = time.monotonic()
                    if self.wanted(): raise Interrupted
                x, fs, _ = self.rx.capture_iq(None, code, n); tried += 1
                if x is None: continue
                x = x.astype(np.complex64); ts = time.time()
                y = x * np.exp(-2j * np.pi * off * np.arange(len(x)) / fs).astype(np.complex64)
                if span < fs * 0.9: y = iqanalyse._lowpass(y, fs, span)
                # filtered to a narrow span, neighbouring samples are alike: average over several independent ones, or noise peaks pass for bursts
                ps = iqanalyse._movavg(np.abs(y) ** 2, max(4, int(fs * 2e-6), int(8 * fs / span)))
                med = float(np.median(ps))
                if q.get("case") and med > 0: floor = min(floor, med); med = floor      # the quietest look so far: a burst can fill a whole look
                on = np.flatnonzero(ps > 6 * med); burst = len(on) > 0; t0 = ts - len(x) / fs
                looks.append(unknowns.levels(y, fs, t0))
                if len(caps_) >= want: continue                              # only still comparing it with the screen
                if q.get("steady") or burst: caps_.append(dict(x=x, ts=ts))
                elif len(idle) < 2: idle.append(dict(x=x, ts=ts))      # a couple of quiet ones as a noise reference
                if tried % 5 == 0: self._iq_set(q, got=len(caps_), tried=tried)
            data = []
            if q.get("case") and caps_ and datamodes.covers((lo + hi) / 2) and fs <= 1.1e6 and not (q.get("auto") and self.wanted()):
                data = datarx.identify(self.rx, fc, code)            # packets longer than one look
        finally:
            self.rx.set_bandwidth(caps.bw_max)
        if q.get("auto") and not caps_:                             # nothing that stands out, unless it's the screen: that can be too weak to
            m = unknowns.screen_match(looks, drawn()) if looks else None
            if not (m and m["ok"]): return False
        allc = caps_ + idle
        meta = dict(hw=f"{caps.chip} ({self.drv.title})", lo=lo, hi=hi, gain=getattr(self.rx, "gain", None), bw=bw, tried=tried,
                    active=len(caps_), device=self.dev)
        iqanalyse.write_sigmf(os.path.join(IQ_DIR, q["id"]), allc, fs, fc, meta)
        self._iq_set(q, state="analysing", got=len(caps_), tried=tried)
        log.info("I/Q dwell: %d of %d captures had activity; analysing", len(caps_), tried)
        job = dict(q)
        if q.get("case") and looks:
            job.update(looks=looks, redraws=drawn(), data=[d for d in data if lo - 0.01 <= d["freq"] <= hi + 0.01])
        submit_iq(job, iq_store, job, allc, fs, fc, meta, self.dev, DB_PATH)
        return True

    def run_rec(self, q):
        """A recording without gaps (iqrec.py), handed over the same way."""
        import iqrec
        os.makedirs(IQ_DIR, exist_ok=True)
        if "gapfree" not in self.rx.caps.features: raise RuntimeError("this receiver can't record without gaps (its firmware is older, or it's another kind)")
        lo, hi, secs, caps = float(q["lo"]), float(q["hi"]), float(q["seconds"]), self.rx.caps
        fc, code, fs, bw = self.rx.slow_plan(lo, hi, float(q.get("msps") or 8), **(dict(slower=slow) if (slow := getattr(caps, "rec_rates", None)) else {}))
        try:
            self.rx.set_bandwidth(bw); fc = self.rx.tune(fc)
            self._iq_set(q, state="capturing", fc=fc, fs=fs, bw=bw, got=0, tried=0, started=time.time())
            log.info("I/Q recording %.3f-%.3f MHz: LO %.3f MHz, %.3g MS/s, filter %.3g MHz, %.3g s", lo, hi, fc, fs / 1e6, bw, secs)
            four = dict(bits=4) if q.get("bits") == 4 else {}
            ref, _ = self.rx.record(code, iqrec.REF_MS / 1000, 0, **four)
            if not ref: raise RuntimeError("the receiver sent no samples")
            frames, info = self.rx.record(code, secs, float(q.get("squelch_db", 6)), lambda: not self.stop, **four)
        finally:
            self.rx.set_bandwidth(caps.bw_max)
        S = iqrec.merge(frames); ref = np.concatenate([x for _, x in ref])
        meta = dict(hw=f"{caps.chip} ({self.drv.title})", lo=lo, hi=hi, gain=getattr(self.rx, "gain", None), bw=bw, tried=len(S), device=self.dev, ts=info["ts"])
        iqrec.write_sigmf(os.path.join(IQ_DIR, q["id"]), S, fs, fc, meta, info)
        self._iq_set(q, state="analysing", got=len(S), tried=len(S))
        log.info("I/Q recording: %d stretches of signal in %.3g s, %d samples lost; analysing", len(S), info["samples"] / fs, info["lost"])
        submit_iq(q, rec_store, dict(q), ref, fs, fc, meta, info, self.dev, DB_PATH)
        return True

    # -- the loop --
    def wait(self, s=5):
        for _ in range(int(s)):
            if self.stop: break
            time.sleep(1)

    def wait_s(self, s):
        end = time.monotonic() + s
        while not self.stop and time.monotonic() < end: time.sleep(max(0.0, min(0.5, end - time.monotonic())))

    def cycle(self):
        meta = self._meta()
        en = meta_get(self.db, "rx_enabled", {}) or {}
        if en.get(self.dev, True) is False:
            if self.rx: self.close()
            if self.S.get("state") != "disabled": log.info("%s disabled from the hardware panel", self.dev)
            self.state("disabled"); self.wait(); return
        aq = self.audio_request(meta)
        if aq:
            if self.rx is None: self.connect(); self.state("ok", info=self.rx.info)
            self.apply_settings(); t_y = time.monotonic()
            try: self.run_audio(aq)
            except (DeviceGone, NotAnswering): raise
            except Exception as e:
                log.warning("audio: %s", e)
                meta_set(self.db, "audio_state", dict(id=aq.get("id"), rx=self.dev, state="error", error=str(e)[:200], ts=time.time()))
                self.wait(2)
            finally: self.ledger.add("you", time.monotonic() - t_y); self.ledger.flush(self.db, True)
            return
        mine = [b for b in BD.BAND_ORDER if BD.read_assign(meta).get(b) == self.dev]
        focus = self.read_focus(meta)
        q = self.iq_request(meta)
        if not mine and not focus and not q:
            # nothing to do: let go of the receiver (so it can be flashed or used elsewhere) and wait
            if self.rx: self.close()
            if self.S.get("state") != "idle": log.info("no bands assigned to %s; idle", self.dev)
            self.state("idle"); self.wait(); return
        if self.rx is None:
            self.connect(); self.state("ok", info=self.rx.info)
        self.apply_settings()
        if q:
            t_y = time.monotonic()
            try: self.run_iq(q)
            except Exception as e:
                log.warning("I/Q dwell failed: %s", e); self._iq_set(q, state="failed", error=str(e)[:200]); raise
            finally: self.ledger.add("you", time.monotonic() - t_y)
        if focus:
            t_y = time.monotonic(); self.sweep_focus(focus); self.state("ok"); self.ledger.add("you", time.monotonic() - t_y); self.ledger.flush(self.db); return
        if self.focus.get("key") is not None:
            self.focus.clear(); self.rx.set_bandwidth(self.rx.caps.bw_max); log.info("back to full scan")
        jobs = self.time_jobs(mine); shares = timeshare.config(meta, self.dev); self.ctx.bands = mine; self.ctx.scheduled = bool(shares)
        if shares: return self.share_step(mine, jobs, shares, meta)
        self.round = []
        self.n += 1; t0 = time.monotonic(); nff = 0      # durations on the monotonic clock (NTP steps the wall clock after boot)
        times = {}; self.ledger.add("round", 0)
        for band in self.due_bands(mine):
            if times and self.audio_request(self._meta()): break       # someone pressed Play: don't make them wait a cycle
            times[band], nf = self.sweep_one(band, mine); nff += nf; self.listen_own(mine)
        self.between_sweeps(mine)
        if not self.audio_request(self._meta()): self.listen(mine)
        self.state("ok")
        self.record_times(times, time.monotonic() - t0); self.ledger.flush(self.db)
        rest = MIN_CYCLE_S - (time.monotonic() - t0)
        if rest > 0: self.wait_s(rest)
        if self.n % 300 == 1:
            log.info("cycle %d ok (%s, %.1fs, %d FFTs)", self.n, "+".join(mine), time.monotonic() - t0, nff)

    def due_bands(self, mine, every=None):
        """The bands of this round (self.n) of sweeps. every: {band: sweep it every so many rounds}, where someone chose that."""
        usual = self.sweep_every(mine); every = dict(usual, **{b: n for b, n in (every or {}).items() if b in usual}); now_m = time.monotonic()
        out = [b for b in mine if every[b] and self.n % every[b] == 0]
        return [b for b in out if not BD.BANDS[b].get("every_s") or now_m - self.band_last.get(b, float("-inf")) >= BD.BANDS[b]["every_s"]]      # (the survey) only when they're due

    def sweep_every(self, mine):
        """{band: every how many rounds it is swept}, 0 for never; the main bands first."""
        primary = [b for b in mine if b in PRIMARY]; every = int(self.settings.get("extra_every") or 0) if primary else 1
        return {b: 1 if b in primary else every for b in primary + [b for b in mine if b not in PRIMARY]}

    def sweep_one(self, band, mine):
        """Sweep a band, store it, and look into an unknown signal in it. -> (seconds the sweep took, FFTs)"""
        self.band_last[band] = time.monotonic(); ts = time.time(); t_b = time.monotonic()
        m, x, nf = self.sweep_band(band, band in PRIMARY)
        store_band(self.db, band, ts, m, x, nf if band == "wifi" else 0)
        took = time.monotonic() - t_b; self.ledger.add("sweep", took)
        if band == "wifi5": self.sched.update_busy5(x)
        self.capture_unknown(band, x)
        return round(took, 2), nf

    def between_sweeps(self, mine):
        """After a round of sweeps: the receiver's own extras, and raw captures for the decoders."""
        replaced = False
        for job in self.rx.jobs():
            t0 = time.monotonic(); r = job(self.ctx)
            if r: self.ledger.add(f"task:{r[0]}" if r[0] in {t["id"] for t in self.rx.tasks(mine)} else "sweep", time.monotonic() - t0)
            if r and r[1]: replaced = True
        if not replaced: t0 = time.monotonic(); self.raw_jobs(mine); self.ledger.add("sweep", time.monotonic() - t0)

    # -- time shares (timeshare.py): how the receiver's time is divided when someone set that --
    def time_jobs(self, mine):
        """What this receiver divides its time over. The page reads the list from meta time_jobs:<receiver>."""
        n = lambda k: float(self.settings.get(k) or 0)
        jobs = [dict(id="sweep", kind="sweep", ready=True, title="Sweeps", about="The charts, the list of signals and short captures for the decoders")]; shared = []
        for b in mine:
            for name, fn in receivers.LISTENERS.get(b, []):
                s = getattr(fn, "schedule", None); t = getattr(fn, "titles", {}).get(b) or (getattr(fn, "title", None), getattr(fn, "about", "")); secs = n(s[0]) if s else n("listen_s"); every = n(s[1]) if s else 0
                j = dict(id=f"listen:{b}:{name}", kind="listen", band=b, title=t[0] or f"{BD.BANDS[b]['label']} · {name}", about=t[1],
                         turn_s=min(max(secs or 10, timeshare.TURN[0]), timeshare.TURN[1]), adjustable=True, ready=bool(getattr(fn, "available", lambda: True)()),
                         usual=round(100 * secs / every, 1) if secs and every else 0.0)
                if s and hasattr(fn, "every") and every: now = fn.every(self.db, every); j.update(boost=round(every / now, 2) if now else 1, boosts=True)
                if not s: shared.append(j)
                jobs.append(j)
        for j in shared: j["usual"] = round(100 * n("listen_s") / max(n("listen_every_s"), 10) / len(shared), 1)
        for t in self.rx.tasks(mine):
            jobs.append(dict(id=f"task:{t['id']}", kind="task", title=t["title"], about=t.get("about", ""), turn_s=round(t["turn_s"], 1), ready=True,
                             usual=round(100 * t["turn_s"] / t["every_s"], 1) if t.get("every_s") else 0.0))
        said = json.dumps(dict(jobs=jobs, bands=[dict(id=b, title=BD.BANDS[b]["label"], every=e) for b, e in self.sweep_every(mine).items()]))
        if said != self.jobs_said: meta_set(self.db, timeshare.jobs_key(self.dev), said); self.jobs_said = said
        return jobs

    def share_step(self, mine, jobs, cfg, meta):
        """One turn of the job that is furthest behind its share."""
        now = meta_get(self.db, "listen_now")
        if now and now.get("band") in mine: return self._listen_now(now["band"], int(now.get("turns") or 1))
        self.clock.configure(cfg.get("ts")); w = timeshare.weights(cfg, jobs); t0 = time.monotonic(); k = self.clock.pick(w, t0, {j["id"]: (cfg.get("turns") or {}).get(j["id"]) or j.get("turn_s") for j in jobs})
        if k is None: self.wait_s(0.3); return
        self.unknown_s = 0.0
        try:
            if k == "sweep": self.share_sweep(mine, cfg)
            elif k.startswith("task:"):
                t = next(t for t in self.rx.tasks(mine) if t["id"] == k[5:])
                if t.get("ready") and not t["ready"](self.ctx): self.clock.rest(k, t0 + 2); return
                try: t["run"](self.ctx)
                finally: self.ledger.add(k, time.monotonic() - t0)
            else:
                _l, b, name = k.split(":", 2); fn = dict(receivers.LISTENERS[b])[name]; secs = (cfg.get("turns") or {}).get(k) or next(j["turn_s"] for j in jobs if j["id"] == k)
                self._listen_to(b, name, fn, float(secs))
                if time.monotonic() - t0 < 0.5: self.clock.rest(k, t0 + 5)       # it had to wait (the decoder is behind): its turn is kept
        except (DeviceGone, NotAnswering): raise
        except Exception:
            if k == "sweep": raise
            log.exception("%s", k); self.clock.rest(k, t0 + 60)                  # one job's fault doesn't stop the others
        self.clock.used(k, time.monotonic() - t0 - self.unknown_s, w[k])
        if time.monotonic() - self.t_state >= 2: self.t_state = time.monotonic(); self.state("ok")
        self.ledger.flush(self.db)

    def share_sweep(self, mine, cfg):
        """The next band of the round; after the last one, what comes between rounds."""
        if not self.round:
            self.n += 1; self.ledger.add("round", 0); self.round_at = time.monotonic(); self.round = self.due_bands(mine, cfg.get("every")); self.round_times = {}
        if self.round:
            b = self.round.pop(0)
            if b in mine: self.round_times[b], _nf = self.sweep_one(b, mine)
        if self.round: return
        if not self.wanted(): self.between_sweeps(mine)
        self.record_times(self.round_times, time.monotonic() - self.round_at)
        self.clock.rest("sweep", self.round_at + MIN_CYCLE_S)

    def record_times(self, times, cycle_s):
        """meta band_times: {band: {s: seconds per sweep (smoothed), rx, ts}} plus this receiver's cycle time, for the
        page's band dialog. Written every 5th cycle to spare the database."""
        T = self.times
        for b, s_ in times.items():
            T[b] = round(0.7 * T[b] + 0.3 * s_, 2) if b in T else s_
        self.cyc = round(0.7 * (self.cyc if self.cyc is not None else cycle_s) + 0.3 * cycle_s, 2)
        if self.n % 5 != 1: return
        try:
            cur = meta_get(self.db, "band_times", {}) or {}
            now = time.time()
            for b, s_ in T.items(): cur[b] = dict(s=s_, rx=self.dev, ts=now)
            cyc = cur.get("_cycle", {}); cyc[self.dev] = dict(s=self.cyc, ts=now); cur["_cycle"] = cyc
            meta_set(self.db, "band_times", cur)
        except Exception as e:
            log.debug("band_times: %s", e)

    def run(self):
        backoff = 2
        while not self.stop:
            try:
                self.cycle(); backoff = 2
            except Exception as e:
                gone = isinstance(e, DeviceGone) or not self._present()
                if not gone or self.S.get("state") != "disconnected":
                    log.warning("%s: %s; %s", "receiver gone" if gone else "sweep failed", e, "waiting for it" if gone else f"reconnecting in {backoff}s")
                self.close()
                self.state("disconnected" if gone else "error", err=e)
                if gone:
                    self.cand = None
                    for _ in range(5):
                        if self.stop: break
                        time.sleep(1)
                        c = self.find()
                        if c and c.state == "ready": log.info("%s is back (%s)", self.dev, c.address); time.sleep(2); break
                    continue
                # Present but not answering. On 22 Nov the ESP32 stayed silent through ~1,600 in-process reconnects, and a
                # fresh process connected at once: so after a few failures, exit and let the supervisor start a new one.
                self.S["fails"] = self.S.get("fails", 0) + 1
                if self.S["fails"] >= MAX_FAILS:
                    log.error("%s present but not answering after %d reconnects; exiting for a restart", self.dev, self.S["fails"])
                    if _POOL["ex"] is not None: _POOL["ex"].shutdown(wait=False, cancel_futures=True)
                    sys.exit(3)
                time.sleep(backoff); backoff = min(backoff * 2, 60)
        self.close()


def iq_store(q, caps, fs, fc, meta, device, db_path):
    """Decoder process: analyse, write the result next to the SigMF files, mark the request done."""
    import iqanalyse
    iq_finish(q, lambda: iqanalyse.analyse(caps, fs, fc, q["lo"], q["hi"], meta), len(caps), fs, fc, device, db_path)


def rec_store(q, ref, fs, fc, meta, info, device, db_path):
    """The same for a recording without gaps. Its stretches are read back from the SigMF file: too much to pass between processes."""
    import iqrec
    base = os.path.join(IQ_DIR, q["id"])
    def go():
        segs = json.load(open(base + ".sigmf-meta"))["captures"]
        data = np.fromfile(base + ".sigmf-data", np.int8).reshape(-1, 2); ends = [c["core:sample_start"] for c in segs[1:]] + [len(data)]
        S = [(c["core:global_index"], data[c["core:sample_start"]:e]) for c, e in zip(segs, ends)]
        res = iqrec.analyse(S, ref, fs, fc, q["lo"], q["hi"], meta, info)
        if q.get("still"):
            video_still(q, S, fs, fc, device, res); r = res["still"]
            picture_try(db_path, kind="video", mhz=q.get("mhz") or fc, seconds=q.get("seconds"), got=int(bool(r.get("file"))), why=None if r.get("file") else r.get("why"), ts=q["ts"], iq=q["id"])
        return res
    iq_finish(q, go, meta["tried"], fs, fc, device, db_path)


def picture_try(db_path, **t):
    """Put a finished try for a picture on the Pictures page's list (pictures.py). Never stops what it reports on."""
    try:
        c = sqlite3.connect(db_path, timeout=30)
        try: pictures.note(c, **t)
        finally: c.close()
    except Exception: log.exception("picture list")


def video_still(q, S, fs, fc, device, res):
    """Try for a picture in the recording (videostill.py). It goes to the gallery, and what was found into res["still"]; the rest of
    res then says what the signal is if it isn't video."""
    import imaging, videostill
    try: r = videostill.decode(S, fs)
    except Exception as e: log.exception("video still"); r = dict(found=False, why=f"the decoder failed: {e}")
    pic = r.pop("picture", None); res["still"] = r
    if pic is None: return
    os.makedirs(IMG_DIR, exist_ok=True); name = f"video-{q['id']}"; r["file"] = name + ".png"
    imaging.write_png(os.path.join(IMG_DIR, name + ".png"), pic)
    mode = r["standard"] + (" (inverted)" if r["inverted"] else "")
    with open(os.path.join(IMG_DIR, name + ".json"), "w") as f:
        json.dump(dict(id=name, kind="video", label="Analog video", mode=mode, mhz=q.get("mhz") or fc, width=pic.shape[1], lines=pic.shape[0], started=q["ts"], ended=time.time(),
                       state="done", file=name + ".png", rx=device), f)
    res["verdict"] = dict(label=f"Analog video, {r['standard']}", conf="decoded", why=f"line and field sync found, and a picture made from {r['fields']} fields")


def iq_finish(q, analyse, captures, fs, fc, device, db_path):
    base = os.path.join(IQ_DIR, q["id"])
    try: res = analyse()
    except Exception as e:
        log.exception("I/Q analysis"); res = {"error": f"analysis failed: {e}", "lo": q["lo"], "hi": q["hi"], "fc": fc, "fs": fs, "captures": captures}
    if q.get("case"): res["case"] = q["case"]
    if q.get("program"): res["program"] = True
    res.update(id=q["id"], ts=q["ts"], device=device, files=[q["id"] + ".sigmf-meta", q["id"] + ".sigmf-data"])
    with open(base + ".json", "w") as f: json.dump(res, f, default=rawjobs._jsonable)
    try:                                       # SigMF annotations for the bursts the analysis found
        m = json.load(open(base + ".sigmf-meta")); starts = [c["core:sample_start"] for c in m["captures"]]
        ann = []
        for g in res.get("groups", []):
            for ex in g.get("examples", []):
                ann.append({"core:sample_start": starts[ex["cap"]] + ex["start"], "core:sample_count": ex["n"], "core:label": g["label"],
                            "core:freq_lower_edge": (g["center_mhz"] - g["bw_khz"] / 2e3) * 1e6, "core:freq_upper_edge": (g["center_mhz"] + g["bw_khz"] / 2e3) * 1e6})
        m["annotations"] = sorted(ann, key=lambda a: a["core:sample_start"])
        json.dump(m, open(base + ".sigmf-meta", "w"), indent=1)
    except Exception:
        pass
    c = sqlite3.connect(db_path, timeout=30)
    try:
        r = c.execute("SELECT value FROM meta WHERE key = 'iq_req'").fetchone(); cur = json.loads(r[0]) if r else {}
        if q.get("case"):                       # a capture of an unknown signal: work it out before saying it's done
            try: unknowns.finish(c, q, res, IQ_DIR)
            except Exception as e: c.rollback(); log.exception("unknown signal %s: %s", q["case"], e); unknowns.missed(c, q["case"])
        if cur.get("id") == q["id"]:
            cur.update(state="done", done_ts=time.time()); c.execute("INSERT OR REPLACE INTO meta VALUES ('iq_req', ?)", (json.dumps(cur),)); c.commit()
        auto = {r[0] for r in c.execute("SELECT sid FROM unknown_caps")}      # those have a limit of their own (unknowns.evict)
    finally:
        c.close()
    iq_evict(auto)


def iq_evict(auto):
    """Keep the newest captures: IQ_KEEP from the page and, apart from them, IQ_KEEP_PROGRAM from programs. One that doesn't say counts as the page's."""
    page, program, unread = [], [], []
    for sid in sorted({f.split(".")[0] for f in os.listdir(IQ_DIR) if re.match(r"^\d{8}-\d{6}\.", f)} - auto):
        try:
            with open(os.path.join(IQ_DIR, sid + ".json")) as f: (program if json.load(f).get("program") else page).append(sid)
        except (OSError, ValueError): unread.append(sid)      # still being analysed, or left over from a crash
    old = page[:-IQ_KEEP] + program[:-IQ_KEEP_PROGRAM]
    if len(page) >= IQ_KEEP: old += [sid for sid in unread if sid < page[-IQ_KEEP]]
    for sid in old:
        for ext in (".json", ".sigmf-meta", ".sigmf-data"):
            try: os.remove(os.path.join(IQ_DIR, sid + ext))
            except OSError: pass


def legacy_target(dev):
    """AIRSCAN_DEVICE=sdr24|sdr5 without a supervisor: find that ESP-SDR board."""
    drv = receivers.driver("esp_sdr")
    for _ in range(3):
        for c in drv.discover():
            if drv.legacy_id(c) == dev: return drv, c.key, c.address
        time.sleep(2)
    return drv, None, None


def main():
    ap = argparse.ArgumentParser(description="air-scanner capture worker (normally started by rxd.py)")
    ap.add_argument("--rx", default=os.environ.get("AIRSCAN_DEVICE", "sdr24"), help="receiver id, e.g. sdr5, rtl0")
    ap.add_argument("--driver"); ap.add_argument("--key"); ap.add_argument("--address"); ap.add_argument("--profile", default="")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s %(levelname)s [{a.rx}] %(message)s")
    receivers.load()
    if a.driver:
        drv = receivers.driver(a.driver)
        if not drv: log.error("no driver %s (loaded: %s)", a.driver, ", ".join(receivers.DRIVERS)); sys.exit(2)
        key = a.key
    else:
        drv, key, a.address = legacy_target(a.rx)
        if not key: log.error("no %s found", a.rx); time.sleep(10); sys.exit(1)
    w = Worker(a.rx, drv, key, a.address, a.profile)
    signal.signal(signal.SIGTERM, lambda *_: setattr(w, "stop", True))
    w.run()


if __name__ == "__main__":
    main()
