"""Scheduled recordings: weather-fax broadcasts, SSTV, and weather-satellite passes. Run from the supervisor (rxd) tick.

A recording is a listening session the supervisor starts by itself: it writes meta 'audio' (the same request the Listen
button makes) with kind 'rec', and the receiver's worker runs it. It takes over the receiver from a browser listener;
a browser can't take over a running recording without stopping it first.

meta 'recordings'  [{id, label, mhz, mode, decoder, minutes, daily: "HH:MM" UTC | at: unix time, rx?, enabled}]
meta 'station'     {lat, lon, sats: bool, min_el}   - this Pi's location, used only for satellite passes
meta 'tles'        orbital elements (satpass.refresh)
meta 'passes'      upcoming passes (recomputed hourly or when the station changes)
meta 'rec_runs'    {occurrence key: started}, so each occurrence runs once
"""
import json, logging, os, secrets, threading, time

import bands as BD
import pictures
import satpass

log = logging.getLogger("airscan.rec")
METEOR_PIPELINE = os.environ.get("AIRSCAN_METEOR_PIPELINE", "meteor_m2-x_lrpt")
METEOR_RATE = int(os.environ.get("AIRSCAN_METEOR_RATE", "250000"))
LEAD_S = 30                                   # start a little before the scheduled time / the satellite rises


def new_id():
    """An id for a session or recording (at most 16 characters: scanner.py sends it with the sound). Two made in the same millisecond differ."""
    return f"{int(time.time() * 1000) % 10**10:x}{secrets.token_hex(2)}"


def occurrences(r, now):
    """(key, start, end) of the occurrence of recording r that's running now or next (None if none)."""
    mins = max(1.0, min(float(r.get("minutes") or 10), 240.0))
    if r.get("at"):
        s = float(r["at"]); return (f"{r['id']}@{int(s)}", s, s + mins * 60) if s + mins * 60 > now else None
    if r.get("daily"):
        hh, mm = (int(v) for v in str(r["daily"]).split(":")[:2])
        day = now - now % 86400
        for d in (day - 86400, day, day + 86400):
            s = d + hh * 3600 + mm * 60
            if s + mins * 60 > now: return (f"{r['id']}@{int(s)}", s, s + mins * 60)
    return None


def pick_rx(mhz, want=None, off=()):
    """A streaming receiver (RTL-SDR and the like) that tunes mhz and isn't in off; the one asked for if it can."""
    can = [d for d, R in BD.RECEIVERS.items() if d not in off and R.get("spectrum") == "host" and any(a <= mhz <= b for a, b in R.get("rx", []))]
    if want in can: return want
    return can[0] if can else None


class Recorder:
    def __init__(self, db, meta_get, meta_set):
        self.db, self.get, self.set = db, meta_get, meta_set
        self.t_tle = 0.0; self.t_pass = 0.0; self.station_key = None; self.fetching = False

    def _g(self, k, d=None): return self.get(self.db, k, d)
    def _s(self, k, v): self.set(self.db, k, v)

    def tick(self, now=None):
        now = now or time.time()
        st = self._g("station", {}) or {}
        if st.get("sats") and st.get("lat") is not None: self.satellites(st, now)
        due = self.due(now, st)
        if due: self.start(due, now)

    # --- satellites ---
    def satellites(self, st, now):
        if time.monotonic() - self.t_tle > 1800 and not self.fetching:
            self.t_tle = time.monotonic(); self.fetching = True
            def fetch():
                try:
                    from scanner import open_db, meta_get, meta_set
                    c = open_db()
                    try: satpass.refresh(lambda k: meta_get(c, k, {}), lambda k, v: meta_set(c, k, v), log=log.warning)
                    finally: c.close()
                    self.t_pass = 0.0                 # recompute passes with the new elements
                except Exception as e: log.warning("TLE refresh: %s", e)
                finally: self.fetching = False
            threading.Thread(target=fetch, daemon=True).start()
        key = (st.get("lat"), st.get("lon"), st.get("min_el"), tuple(st.get("sat_ids") or ()))
        if time.monotonic() - self.t_pass > 3600 or key != self.station_key or self._g("passes") is None:   # saving the location clears them
            tles = self._g("tles", {}) or {}
            if not tles: return
            self.t_pass = time.monotonic(); self.station_key = key
            ps = satpass.upcoming(tles, float(st["lat"]), float(st["lon"]), now, 36, float(st.get("min_el") or 25),
                                  set(int(x) for x in st.get("sat_ids") or []) or None)
            self._s("passes", dict(ts=now, passes=ps))

    def sat_jobs(self, st, now):
        if not (st.get("sats") and st.get("lat") is not None): return []
        out = []
        for p in (self._g("passes", {}) or {}).get("passes", []):
            s, e = p["aos"] - LEAD_S, p["los"] + 10
            out.append(dict(key=f"sat-{p['catnr']}-{int(p['aos'])}", start=s, end=e, mhz=p["mhz"] or 137.9, mode="iq",
                            rate=METEOR_RATE, pipeline=METEOR_PIPELINE, sat=p["catnr"], label=f"{p['name']} pass, {p['max_el']:g}°",
                            rec="sat", rx=None))
        return out

    # --- what's due ---
    def due(self, now, st):
        runs = self._g("rec_runs", {}) or {}
        cands = []
        for r in self._g("recordings", []) or []:
            if r.get("enabled") is False: continue
            o = occurrences(r, now)
            if not o: continue
            k, s, e = o
            cands.append(dict(key=k, start=s - LEAD_S * (r.get("mode") == "iq"), end=e, mhz=float(r["mhz"]), mode=r.get("mode") or "auto",
                              decoder=r.get("decoder") or None, label=r.get("label"), rec=r["id"], rx=r.get("rx"),
                              rate=r.get("rate"), pipeline=r.get("pipeline")))
        cands += self.sat_jobs(st, now)
        for c in sorted(cands, key=lambda c: c["start"]):
            if c["start"] <= now < c["end"] and c["key"] not in runs: return c
        return None

    def unusable(self):
        """Receivers switched off on the page, or unplugged (they stay in the band table)."""
        en = self._g("rx_enabled", {}) or {}
        gone = (self._g("rx_inventory", {}) or {}).get("absent") or []
        return {d for d, on in en.items() if on is False} | {g["id"] for g in gone if not g.get("running")}

    def start(self, c, now):
        cur = None
        try: cur = json.loads(self._g_raw("audio") or "null")
        except ValueError: pass
        if cur and cur.get("kind") == "rec" and float(cur.get("until") or 0) > now:
            return                                            # another recording has the receiver; this one waits its turn
        rx = pick_rx(c["mhz"], c.get("rx"), self.unusable())
        runs = self._g("rec_runs", {}) or {}
        runs = {k: v for k, v in runs.items() if v > now - 3 * 86400}
        runs[c["key"]] = now; self._s("rec_runs", runs)
        if not rx:
            log.warning("recording %s: no streaming receiver that is on and plugged in tunes %.4f MHz", c.get("label") or c["key"], c["mhz"])
            if c.get("decoder") or c["mode"] == "iq":
                self._s("pic_tries", ([dict(kind=c.get("decoder") or "satellite", mhz=c["mhz"], label=c.get("label"), ts=now, got=0, seconds=0,
                                           why=f"no receiver that is switched on and plugged in tunes {c['mhz']:g} MHz")] + (self._g("pic_tries", []) or []))[:pictures.KEEP])
            return
        req = dict(id=new_id(), rx=rx, mhz=round(c["mhz"], 6), mode=c["mode"], pi=False, squelch=None, until=c["end"],
                   started=now, kind="rec", rec=c.get("rec"), label=c.get("label"), decoder=c.get("decoder"),
                   rate=c.get("rate"), pipeline=c.get("pipeline"), sat=c.get("sat"))
        if req["mode"] == "auto":
            import audio; req["mode"] = audio.auto_mode(req["mhz"])
        self._s("audio", req)
        log.info("recording: %s at %.4f MHz on %s until %s", c.get("label") or c["key"], c["mhz"], rx, time.strftime("%H:%M:%S", time.gmtime(c["end"])))

    def _g_raw(self, k):
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
        return row[0] if row else None


# Presets the page offers (dial frequencies: fax is USB with the dial 1.9 kHz below the published frequency)
MORE = {"Boston": ("US east", "NMF Boston", "NOAA charts from the US Coast Guard. Also 4235 kHz (better at night), 9110 and 12750 kHz."),
        "Point Reyes": ("US west", "NMC Point Reyes", "NOAA charts from the US Coast Guard. Also 4346, 12786, 17151.2 and 22527 kHz."),
        "Kodiak": ("Alaska", "NOJ Kodiak", "NOAA charts from the US Coast Guard. Also 2054, 4298 and 12412.5 kHz."),
        "Honolulu": ("Hawaii", "KVM70 Honolulu", "NOAA charts. Also 9982.5 and 16135 kHz."),
        "Northwood": ("UK", "GYA Northwood", "Met Office charts. Also 2618.5, 8040 and 11086.5 kHz."),
        "Pinneberg": ("Germany", "DDK Pinneberg", "Deutscher Wetterdienst. Also 3855 and 13882.5 kHz."),
        "Tokyo": ("Japan", "JMH Tokyo", "Japan Meteorological Agency. Also 3622.5 and 13988.5 kHz."),
        "Charleville": ("Australia", "VMC Charleville", "Bureau of Meteorology. Also 5100, 13920 and 20469 kHz.")}
ISS = dict(label="ISS SSTV 145.800 MHz", mhz=145.8, mode="nfm", decoder="sstv", minutes=12,
           note="Only during ARISS SSTV events (announced at ariss.org); the ISS is overhead for ~10 minutes at a time.")


def presets(home=None):
    """The fax stations, nearest to the scanner's location first when that is known, and the space station."""
    out = []
    for s in pictures.fax_near(home):
        where, who, note = MORE[s["name"]]
        out.append(dict(label=f"{where}: {who} {s['mhz'] * 1000 + 1.9:g} kHz", mhz=s["mhz"], mode="usb", decoder="wefax", minutes=s["minutes"], note=note))
    return out + [ISS]
