#!/usr/bin/env python3
"""air-scanner receiver supervisor (systemd: airscan-rx). Plug and play for every receiver plugin.

Every few seconds it asks each driver (receivers/) what is plugged in, gives each working receiver an id, and keeps one
scanner worker (scanner.py) running per receiver: started when it appears, restarted if it exits, stopped for flashing.
It also runs the hardware jobs the web page and touchscreen ask for (identify, flash, reset, restart, USB power-cycle)
through the rx_cmd table, and publishes what it found in meta:

  rx_inventory   every device the drivers found, with state, settings form, actions and worker status
  rx_ids         {driver:hardware-key: receiver id}; the first ESP32 keeps "sdr24" and the first ESP32-C5 "sdr5"
  rx_caps        {receiver id: capabilities} for bands.load_receivers() (which receiver can hear which band)
  rx_job         progress of the current hardware job
  rxd            heartbeat

Host-level duties live here too: the Pi's own Wi-Fi link (it is a transmitter right next to the receivers), pruning
data older than AIRSCAN_KEEP_DAYS, and power-cycling USB for a receiver that dropped off (never while another receiver is
working: a Pi 3's USB sockets share one power switch).
"""
import os, sqlite3, sys, time, json, signal, logging, subprocess, threading
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")       # before numpy: four cores at once were no faster, used 2.5 times the CPU, and made a weak power supply dip

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)

import bands as BD
import receivers
from receivers.base import Job, COMMON_SETTINGS
from receivers import usbutil
from scanner import open_db, meta_get, meta_set

log = logging.getLogger("airscan.rxd")
PY = sys.executable
SCAN_S = float(os.environ.get("AIRSCAN_DISCOVER_S", "3"))
KEEP_DAYS = float(os.environ.get("AIRSCAN_KEEP_DAYS", "14"))
LINK_POLL_S = 10
AUTO_RECOVER_AFTER, AUTO_RECOVER_EVERY, AUTO_RECOVER_MAX = 60, 600, 3
AUTO_ASSIGN = os.environ.get("AIRSCAN_AUTO_ASSIGN", "1") != "0"     # give a new receiver the bands nobody sweeps


class Supervisor:
    def __init__(self, worker_cmd=None):
        self.db = open_db()
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS rx_cmd (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, target TEXT, action TEXT, args TEXT,
                                           state TEXT DEFAULT 'queued', result TEXT, done_ts REAL);
        """)
        receivers.load()
        self.drivers = receivers.DRIVERS
        self.workers = {}          # receiver id -> dict(proc, uid, started, restarts, backoff_until, last_exit)
        self.cands = {}            # uid -> Candidate (last discovery)
        self.missing = {}          # receiver id -> time it went missing
        self.recover = {}          # receiver id -> dict(tries, ts)
        self.locked = set()        # uids with a hardware job running: no worker for them meanwhile
        self.job = None
        self.stop = False
        self.worker_cmd = worker_cmd or [PY, "-u", os.path.join(HERE, "scanner.py")]
        self._link = {"t": 0, "key": None}
        self._prune = time.monotonic() - 3600 + 300          # first pass 5 min after start, then hourly
        self._migrate(); self._interrupted()
        import recorder
        self.rec = recorder.Recorder(self.db, meta_get, meta_set)

    def _migrate(self):
        ig = meta_get(self.db, "esp_ignored")
        if ig and not meta_get(self.db, "rx_ignored"):
            meta_set(self.db, "rx_ignored", [f"esp_sdr:{k}" for k in ig])

    def _interrupted(self):
        """A hardware job that was running when the supervisor last stopped didn't finish: say so, or the page shows it as running for good."""
        j = meta_get(self.db, "rx_job"); why = "interrupted: the scanner restarted meanwhile"
        if j and j.get("state") == "running": meta_set(self.db, "rx_job", dict(j, state="error", msg=why, finished=time.time()))
        self.db.execute("UPDATE rx_cmd SET state = 'error', result = ?, done_ts = ? WHERE state = 'running'", (json.dumps(why), time.time())); self.db.commit()

    # ---- ids ----
    def assign_ids(self, cands):
        ids = meta_get(self.db, "rx_ids", {}) or {}
        present = {c.uid for c in cands}
        changed = False
        for c in cands:
            if c.state != "ready" or c.uid in ids: continue
            drv = self.drivers[c.driver]; want = drv.legacy_id(c)
            holder = next((u for u, i in ids.items() if i == want), None) if want else None
            if want and (holder is None or holder not in present):
                if holder: ids.pop(holder)                    # the old board isn't here: the new one takes over its id
                ids[c.uid] = want
            else:
                n = 0
                while f"{drv.id_prefix}{n}" in ids.values() or f"{drv.id_prefix}{n}" in BD.BUILTIN_RX: n += 1
                ids[c.uid] = f"{drv.id_prefix}{n}"
            log.info("new receiver %s: %s (%s)", ids[c.uid], c.label, c.uid); changed = True
            self.event(f"New receiver: {c.label} ({ids[c.uid]})")
        if changed: meta_set(self.db, "rx_ids", ids)
        esp = self.drivers.get("esp_sdr")
        if esp: esp.known = {u.split(":", 1)[1] for u in ids if u.startswith("esp_sdr:")}
        return ids

    def caps_for(self, rid, c):
        """Capabilities for the band table: the running worker's (exact), else the driver's guess before it opens."""
        st = meta_get(self.db, BD.meta_keys(rid)[0], {}) or {}
        if st.get("caps"): return st["caps"]
        hint = getattr(self.drivers[c.driver], "caps_hint", None)
        cp = hint(c) if hint else None
        return cp.to_json() if cp else None

    def publish_caps(self, ids):
        caps = meta_get(self.db, "rx_caps", {}) or {}
        for uid, rid in ids.items():
            c = self.cands.get(uid)
            if not c: continue
            cj = self.caps_for(rid, c)
            if cj: caps[rid] = BD.receiver_entry(rid, cj, c.label + (" SDR" if c.driver == "esp_sdr" else ""), c.driver, c.profile)
        meta_set(self.db, "rx_caps", caps, commit=False)
        BD.load_receivers({"rx_caps": json.dumps(caps)})
        if AUTO_ASSIGN: self.auto_assign(ids)

    def auto_assign(self, ids):
        """A receiver seen for the first time gets the bands it hears completely that no receiver sweeps yet."""
        seen = set(meta_get(self.db, "rx_seen", []) or [])
        new = [rid for rid in ids.values() if rid not in seen and rid in BD.RECEIVERS]
        if not new: return
        m = dict(self.db.execute("SELECT key, value FROM meta"))
        BD.load_receivers(m)                                  # custom ranges too: read_assign leaves out bands it doesn't know,
        a = BD.read_assign(m)                                 # and writing that back would stop their sweeps
        for rid in new:
            got = [b for b in BD.BAND_ORDER if a.get(b) is None and BD.support(rid, b) == "yes" and BD.BANDS[b].get("auto", True)]
            for b in got: a[b] = rid
            if got:
                log.info("%s: sweeping %s (nobody else was)", rid, ", ".join(got))
                self.event(f"{', '.join(BD.BANDS[b]['short'] for b in got)} now swept by {BD.RECEIVERS[rid]['name']} (new receiver)")
            seen.add(rid)
        meta_set(self.db, "band_assign", a, commit=False); meta_set(self.db, "rx_seen", sorted(seen))

    # ---- workers ----
    def running(self, rid):
        w = self.workers.get(rid)
        return bool(w and w["proc"] and w["proc"].poll() is None)

    def start_worker(self, rid, c):
        w = self.workers.setdefault(rid, dict(proc=None, restarts=0, backoff=2, backoff_until=0, last_exit=None))
        if time.monotonic() < w["backoff_until"]: return
        cmd = self.worker_cmd + ["--rx", rid, "--driver", c.driver, "--key", c.key, "--address", c.address, "--profile", c.profile or ""]
        w.update(proc=subprocess.Popen(cmd), uid=c.uid, started=time.monotonic(), address=c.address)
        log.info("started worker for %s (%s on %s), pid %d", rid, c.label, c.address, w["proc"].pid)

    def stop_worker(self, rid, timeout=10):
        w = self.workers.get(rid)
        if not w or not w["proc"] or w["proc"].poll() is not None: return
        w["proc"].terminate()
        try: w["proc"].wait(timeout)
        except subprocess.TimeoutExpired: w["proc"].kill(); w["proc"].wait(5)
        w.update(proc=None, backoff_until=0, last_exit=dict(rc="stopped", ts=time.time()))   # on purpose: not a crash
        log.info("stopped worker for %s", rid)

    def reap(self):
        for rid, w in self.workers.items():
            p = w["proc"]
            if p is None or p.poll() is None: continue
            rc = p.returncode; up = time.monotonic() - w["started"]
            w.update(proc=None, last_exit=dict(rc=rc, ts=time.time(), uptime=round(up)))
            w["restarts"] += 1
            w["backoff"] = 2 if up > 600 else min(w["backoff"] * 2, 60)
            w["backoff_until"] = time.monotonic() + (0 if rc == 3 else w["backoff"])     # 3 = "restart me fresh"
            log.warning("worker for %s exited (rc %s after %ds); restarting%s", rid, rc, up, "" if rc == 3 else f" in {w['backoff']}s")

    def owned(self):
        out = set()
        for rid, w in self.workers.items():
            if w["proc"] and w["proc"].poll() is None:
                out.add(w.get("address")); out.add(w["uid"].split(":", 1)[1])
        return out

    # ---- discovery ----
    def discover(self):
        own = self.owned(); cands = []
        for name, drv in self.drivers.items():
            try: cands += drv.discover(owned=own)
            except Exception as e: log.warning("%s discovery failed: %s", name, e)
        self.cands = {c.uid: c for c in cands}
        return cands

    def tick(self):
        self.reap()
        cands = self.discover()
        ids = self.assign_ids(cands)
        self.publish_caps(ids)
        present_ids = set()
        for c in cands:
            rid = ids.get(c.uid)
            if not rid: continue
            present_ids.add(rid); self.missing.pop(rid, None)
            if c.state == "ready" and c.uid not in self.locked and not self.running(rid):
                self.start_worker(rid, c)
        for uid, rid in ids.items():                     # known receivers that aren't here
            if rid not in present_ids and not self.running(rid):
                self.missing.setdefault(rid, time.time())
        self.maybe_recover(ids)
        self.publish_inventory(cands, ids)
        meta_set(self.db, "rxd", dict(pid=os.getpid(), ts=time.time(), drivers=sorted(self.drivers),
                                      plugins=[dict(source=s, name=n, error=e) for s, n, e in receivers.LOADED]))
        self.poll_link()
        try: self.rec.tick()
        except Exception as e: log.warning("recordings: %s", e)
        if time.monotonic() - self._prune > 3600: self.prune(); self._prune = time.monotonic()

    def publish_inventory(self, cands, ids):
        ignored = set(meta_get(self.db, "rx_ignored", []) or [])
        devs = []
        for c in cands:
            drv = self.drivers[c.driver]; rid = ids.get(c.uid); w = self.workers.get(rid) if rid else None
            run = bool(rid and self.running(rid))
            try: fw = drv.firmware(c)
            except Exception as e: fw = dict(managed=False, error=str(e))
            try: acts = drv.actions(c, run)
            except Exception: acts = []
            devs.append(dict(uid=c.uid, id=rid, driver=c.driver, title=drv.title, cand=c.to_json(), running=run,
                             pid=w["proc"].pid if run else None, restarts=(w or {}).get("restarts", 0),
                             last_exit=(w or {}).get("last_exit"), settings=drv.settings(c) + COMMON_SETTINGS if rid else [],
                             actions=acts, firmware=fw, ignored=c.uid in ignored, locked=c.uid in self.locked))
        gone = [dict(id=rid, uid=uid, missing_since=self.missing.get(rid), running=self.running(rid))
                for uid, rid in ids.items() if uid not in self.cands]
        meta_set(self.db, "rx_inventory", dict(ts=time.time(), devices=devs, absent=gone))

    # ---- recovery: a receiver that dropped off USB ----
    def maybe_recover(self, ids):
        en = meta_get(self.db, "rx_enabled", {}) or {}
        m = dict(self.db.execute("SELECT key, value FROM meta")); a = BD.read_assign(m)
        for rid, since in list(self.missing.items()):
            if en.get(rid, True) is False or rid not in a.values(): continue
            uid = next((u for u, i in ids.items() if i == rid), "")
            drv = self.drivers.get(uid.split(":")[0])
            if not drv or not getattr(drv, "usb_power_cycle", True): continue
            R = self.recover.setdefault(rid, dict(tries=0, ts=0, held=False))
            now = time.time()
            if R["tries"] >= AUTO_RECOVER_MAX or now - since < AUTO_RECOVER_AFTER or now - R["ts"] < AUTO_RECOVER_EVERY: continue
            if self.busy(): continue                          # flashing: cutting the power now could ruin the board
            if self.other_working(rid):
                if not R["held"]:
                    log.warning("%s missing, but not power-cycling USB: another receiver is working on the same (ganged) USB power", rid)
                    R["held"] = True
                continue
            ok, msg = usbutil.hub_power_cycle()
            R.update(tries=R["tries"] + 1, ts=now)
            log.warning("%s missing for %ds: power-cycled USB (%s)", rid, now - since, "ok" if ok else msg)
            st = meta_get(self.db, BD.meta_keys(rid)[0], {}) or {}
            st["recover"] = dict(ts=now, ok=ok, auto=True, msg=msg); meta_set(self.db, BD.meta_keys(rid)[0], st)
        for rid in [r for r in self.recover if r not in self.missing]: self.recover.pop(rid)

    def other_working(self, rid):
        for other in BD.RECEIVERS:
            if other == rid: continue
            st = meta_get(self.db, BD.meta_keys(other)[0], {}) or {}
            if st.get("state") == "ok" and time.time() - (st.get("last_ok") or 0) < 120: return True
            if st.get("state") == "listening" and self.running(other): return True         # for hours, maybe, without a sweep
        return False

    # ---- hardware jobs from the web page / touchscreen ----
    def commands(self):
        for cid, target, action, args in self.db.execute("SELECT id, target, action, args FROM rx_cmd WHERE state = 'queued' ORDER BY id").fetchall():
            try: args = json.loads(args or "{}")
            except Exception: args = {}
            try:
                res = self.command(target, action, args, cid)
                state = "running" if res == "started" else "done"
            except Exception as e:
                res, state = str(e), "error"
            # a short job may have finished and written its own result by now: leave that
            self.db.execute("UPDATE rx_cmd SET state = ?, result = ?, done_ts = ? WHERE id = ? AND state = 'queued'",
                            (state, json.dumps(res), None if state == "running" else time.time(), cid))
            self.db.commit()

    def _resolve(self, target):
        """'sdr5' (a receiver id) or 'esp_sdr:<key>' (a device) -> (rid, uid, Candidate or None)."""
        ids = meta_get(self.db, "rx_ids", {}) or {}
        if target in self.cands: return ids.get(target), target, self.cands[target]
        uid = next((u for u, i in ids.items() if i == target), None)
        return target, uid, self.cands.get(uid) if uid else None

    def busy(self):
        return bool(self.job and self.job.state == "running")

    def command(self, target, action, args, cid=None):
        rid, uid, c = self._resolve(target)
        if action == "power_cycle":
            if self.busy(): raise ValueError("busy with another hardware job; try again in a moment")
            ok, msg = usbutil.hub_power_cycle(); return dict(ok=ok, msg=msg)
        if action == "restart":
            if not rid: raise ValueError("not a receiver")
            self.stop_worker(rid); w = self.workers.get(rid)
            if w: w["backoff_until"] = 0
            return dict(ok=True)
        if action in ("ignore", "unignore"):
            ig = set(meta_get(self.db, "rx_ignored", []) or [])
            (ig.add if action == "ignore" else ig.discard)(uid or target)
            meta_set(self.db, "rx_ignored", sorted(ig)); return dict(ok=True)
        if c is None: raise ValueError("device not found (unplugged?)")
        if self.busy() or c.uid in self.locked: raise ValueError("busy with another hardware job; try again in a moment")
        drv = self.drivers[c.driver]; db = open_db(check_same_thread=False)       # the job thread's own connection
        job = Job(lambda j: meta_set(db, "rx_job", dict(j.to_json(), uid=c.uid, id=rid, action=action, started=j.started, finished=j.finished)))
        job.started, job.finished = time.time(), None
        self.job = job; self.locked.add(c.uid)           # before the thread starts: no second job, and no new worker for it, from here on
        threading.Thread(target=self._job, args=(drv, rid, c, action, args, job, db, cid), daemon=True).start()
        return "started"

    def _job(self, drv, rid, c, action, args, job, db, cid):
        state = "done"                                   # job.state stays "running" until everything here is finished
        try:
            if rid and self.running(rid):                 # the job needs the device to itself
                job.update(msg="Stopping the scanner for this receiver…"); self.stop_worker(rid)
            if action == "identify": drv.identify(c, job)
            elif action == "flash": drv.flash(c, job)
            elif action == "reset": job.update(msg=drv.reset(c, job, hard=False))
            elif action == "hard_reset": job.update(msg=drv.reset(c, job, hard=True))
            else: drv.action(c, action, job, args)
            self.event(f"{c.label}: {action} done" + (f" · {job.msg}" if job.msg else ""), db)
        except Exception as e:
            state = "error"; job.msg = str(e)
            log.warning("%s %s failed: %s", c.uid, action, e)
        finally:
            if rid in self.workers: self.workers[rid]["backoff_until"] = 0
            job.finished = time.time(); job.state = state
            self.locked.discard(c.uid)
            try:
                job._sink(job)
                if cid is not None: db.execute("UPDATE rx_cmd SET state = ?, result = ?, done_ts = ? WHERE id = ?", (state, json.dumps(job.msg), time.time(), cid)); db.commit()
            except Exception: log.exception("the result of %s %s", c.uid, action)
            finally: db.close()

    # ---- host duties ----
    def event(self, text, db=None):
        """db: the connection of the thread that calls this, when it isn't the main one."""
        db = db or self.db
        try: db.execute("INSERT INTO events (ts, text, created, source) VALUES (?,?,?,?)", (time.time(), text, time.time(), "system")); db.commit()
        except Exception:
            pass

    def poll_link(self):
        now = time.time()
        if now - self._link["t"] < LINK_POLL_S: return
        self._link["t"] = now
        L = read_link(); L["ts"] = now
        meta_set(self.db, "pi_link_now", L, commit=False)
        key = (L["state"], L["bssid"], L["freq"])
        if key != self._link["key"]:
            prev = self.db.execute("SELECT state, bssid, freq FROM pi_link ORDER BY ts DESC LIMIT 1").fetchone()
            if prev is None or tuple(prev) != key:
                self.db.execute("INSERT OR REPLACE INTO pi_link VALUES (?,?,?,?,?,?,?)", (now, L["state"], L["freq"], L["channel"], L["bssid"], L["ap"], L["signal"]))
                log.info("pi link: %s ch %s %s %s dBm", L["state"], L["channel"], L["ap"] or L["bssid"], L["signal"])
            self._link["key"] = key
        self.db.commit()

    def _bands_in(self, table):
        """The distinct bands in a (band, ts)-keyed table, one index seek each (a skip scan)."""
        q = f"""WITH RECURSIVE b(x) AS (SELECT min(band) FROM {table}
                UNION ALL SELECT (SELECT min(band) FROM {table} WHERE band > x) FROM b WHERE x IS NOT NULL)
                SELECT x FROM b WHERE x IS NOT NULL"""
        return [r[0] for r in self.db.execute(q)]

    def prune(self, batch=2000, budget_s=5):
        """Delete data older than KEEP_DAYS in small batches, so the scanners never wait long for the database. Whatever
        doesn't fit in this pass's time budget goes next hour."""
        cut = time.time() - KEEP_DAYS * 86400; t_end = time.monotonic() + budget_s
        # band_sweeps and decodes are keyed (band, ts): "WHERE ts < ?" alone can't use that index and would read the whole
        # multi-GB table every hour once nothing is left to delete, so those go band by band (each an index range).
        jobs = [(t, "") for t in ("sweeps", "metrics", "rawcap", "modem_survey", "modem_label", "modem_zsurvey")]
        for t in ("band_sweeps", "decodes"):
            try: jobs += [(t, b) for b in self._bands_in(t)]
            except sqlite3.OperationalError: pass
        for t, band in jobs:
            where, args = ("band = ? AND ts < ?", (band, cut)) if band else ("ts < ?", (cut,))
            while time.monotonic() < t_end:
                try: n = self.db.execute(f"DELETE FROM {t} WHERE rowid IN (SELECT rowid FROM {t} WHERE {where} LIMIT ?)", (*args, batch)).rowcount
                except sqlite3.OperationalError: break                    # table not made yet
                self.db.commit()
                if n < batch: break
                time.sleep(0.05)
        self.db.execute("DELETE FROM rx_cmd WHERE ts < ?", (time.time() - 86400,))
        self.db.commit()
        import unknowns
        from scanner import IMG_DIR, IQ_DIR
        unknowns.prune(self.db, IQ_DIR, cut)
        # pictures: kept longer than the scan data
        cut_img = time.time() - float(os.environ.get("AIRSCAN_IMAGES_KEEP_DAYS", "90")) * 86400
        try:
            for f in os.listdir(IMG_DIR):
                p = os.path.join(IMG_DIR, f)
                if os.path.getmtime(p) < cut_img: os.remove(p)
        except OSError: pass

    def run(self):
        log.info("supervisor up: drivers %s", ", ".join(self.drivers) or "none")
        last = float("-inf")
        while not self.stop:
            try:
                self.commands()
                if time.monotonic() - last >= SCAN_S:
                    last = time.monotonic(); self.tick()
            except Exception as e:
                log.exception("supervisor tick failed: %s", e)
            time.sleep(0.5)
        for rid in list(self.workers): self.stop_worker(rid)


# ---- the Pi's own Wi-Fi link (its BSSID is how netlabels.py knows which network is yours) ----
def read_link(iface="wlan0"):
    """dict(state='connected'|'disconnected'|'off'|'unknown', freq, channel, bssid, ap, signal)."""
    empty = dict(freq=None, channel=None, bssid=None, ap=None, signal=None)
    try:
        rf = subprocess.run(["/usr/sbin/rfkill", "list", "wifi"], capture_output=True, text=True, timeout=5).stdout
        if "Soft blocked: yes" in rf or "Hard blocked: yes" in rf: return dict(empty, state="off")
        out = subprocess.run(["/usr/sbin/iw", "dev", iface, "link"], capture_output=True, text=True, timeout=5).stdout
    except Exception as e:
        return dict(empty, state="unknown", error=str(e))
    if not out.startswith("Connected to"): return dict(empty, state="disconnected")
    bssid = out.split()[2]; freq = sig = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("freq:"): freq = float(line.split()[1])
        elif line.startswith("signal:"): sig = float(line.split()[1])
    ch = None
    if freq: ch = 14 if abs(freq - 2484) < 1 else int(round((freq - 2407) / 5)) if freq < 3000 else int(round((freq - 5000) / 5))
    return dict(state="connected", freq=freq, channel=ch, bssid=bssid, ap=None, signal=sig)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [rxd] %(message)s")
    s = Supervisor()
    signal.signal(signal.SIGTERM, lambda *_: setattr(s, "stop", True))
    signal.signal(signal.SIGINT, lambda *_: setattr(s, "stop", True))
    s.run()


if __name__ == "__main__":
    main()
