"""Weather-satellite passes: orbital elements (TLE) from Celestrak, positions from SGP4 (the `sgp4` package), and the
times each satellite rises above a minimum elevation at the station.

Meteor-M N2-3 and N2-4 send LRPT pictures on 137.9 MHz (72 kbit/s QPSK). An RTL records the raw I/Q of a pass; SatDump
(if installed) turns it into images. The station's latitude/longitude live only in this Pi's database (meta 'station').
"""
import json, math, time, urllib.request
import numpy as np

SATS = {
    57166: dict(name="Meteor-M N2-3", mhz=137.9, kind="meteor_lrpt"),
    59051: dict(name="Meteor-M N2-4", mhz=137.9, kind="meteor_lrpt"),
}
TLE_URL = "https://celestrak.org/NORAD/elements/gp.php?CATNR={}&FORMAT=tle"
WGS_A = 6378.137; WGS_F = 1 / 298.257223563


def fetch_tle(catnr, timeout=15):
    with urllib.request.urlopen(TLE_URL.format(int(catnr)), timeout=timeout) as r:
        lines = [l.strip() for l in r.read().decode("ascii", "replace").splitlines() if l.strip()]
    l1 = next(l for l in lines if l.startswith("1 ")); l2 = next(l for l in lines if l.startswith("2 "))
    name = lines[0] if not lines[0].startswith("1 ") else SATS.get(catnr, {}).get("name", str(catnr))
    return dict(catnr=int(catnr), name=name, l1=l1, l2=l2, fetched=time.time())


def refresh(meta_get, meta_set, now=None, max_age=6 * 3600, log=print):
    """Keep meta 'tles' fresh (re-fetch after max_age; keep the old elements if the network is down)."""
    now = now or time.time()
    tles = meta_get("tles") or {}
    for cat in SATS:
        t = tles.get(str(cat))
        if t and now - t.get("fetched", 0) < max_age: continue
        if t and now - t.get("tried", 0) < 900: continue
        try: tles[str(cat)] = fetch_tle(cat)
        except Exception as e:
            log(f"TLE fetch {cat}: {e}")
            if t: t["tried"] = now
    meta_set("tles", tles)
    return tles


def _gmst(jd_ut1):
    t = (jd_ut1 - 2451545.0) / 36525.0
    g = 67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t * t - 6.2e-6 * t ** 3
    return math.radians((g % 86400) / 240.0)


def _station_ecef(lat, lon, alt_km=0.0):
    la, lo = math.radians(lat), math.radians(lon)
    e2 = WGS_F * (2 - WGS_F); N = WGS_A / math.sqrt(1 - e2 * math.sin(la) ** 2)
    return np.array([(N + alt_km) * math.cos(la) * math.cos(lo), (N + alt_km) * math.cos(la) * math.sin(lo),
                     (N * (1 - e2) + alt_km) * math.sin(la)])


def look(tle, lat, lon, ts):
    """Elevation and azimuth (degrees) of the satellite from the station at unix times ts (array)."""
    from sgp4.api import Satrec, jday
    sat = Satrec.twoline2rv(tle["l1"], tle["l2"])
    ts = np.atleast_1d(np.asarray(ts, float))
    jd = 2440587.5 + ts / 86400.0
    jd_i = np.floor(jd); fr = jd - jd_i
    e, r, _v = sat.sgp4_array(jd_i, fr)
    r = np.asarray(r)
    st = _station_ecef(lat, lon)
    la, lo = math.radians(lat), math.radians(lon)
    el = np.full(len(ts), -90.0); az = np.zeros(len(ts))
    for i in range(len(ts)):
        if e[i]: continue
        g = _gmst(jd[i]); c, s = math.cos(g), math.sin(g)
        x, y, z = r[i]
        ecef = np.array([c * x + s * y, -s * x + c * y, z])          # TEME -> pseudo-Earth-fixed (polar motion ignored)
        d = ecef - st
        sx = math.sin(la) * math.cos(lo) * d[0] + math.sin(la) * math.sin(lo) * d[1] - math.cos(la) * d[2]
        sy = -math.sin(lo) * d[0] + math.cos(lo) * d[1]
        sz = math.cos(la) * math.cos(lo) * d[0] + math.cos(la) * math.sin(lo) * d[1] + math.sin(la) * d[2]
        rng = math.sqrt(sx * sx + sy * sy + sz * sz)
        el[i] = math.degrees(math.asin(sz / rng)); az[i] = (math.degrees(math.atan2(sy, -sx)) + 360) % 360
    return el, az


def passes(tle, lat, lon, start, hours=24, min_el=20.0, horizon=5.0, step=30.0):
    """Passes whose highest point is at least min_el. Each: aos/los (above `horizon`), tca, max_el, az at aos/los."""
    ts = np.arange(start, start + hours * 3600, step)
    el, az = look(tle, lat, lon, ts)
    up = el > horizon
    out = []; i = 0
    while i < len(ts):
        if not up[i]: i += 1; continue
        j = i
        while j < len(ts) and up[j]: j += 1
        seg = slice(i, j); k = i + int(np.argmax(el[seg]))
        # refine rise/set/peak to ~2 s
        def edge(t0, t1):
            fine = np.arange(t0, t1 + 2, 2.0); e, _ = look(tle, lat, lon, fine)
            m = np.where(e > horizon)[0]; return fine, e, m
        f0, e0, m0 = edge(ts[max(i - 1, 0)], ts[i]); aos = f0[m0[0]] if len(m0) else ts[i]
        f1, e1, m1 = edge(ts[j - 1], ts[min(j, len(ts) - 1)]); los = f1[m1[-1]] if len(m1) else ts[j - 1]
        fp, ep, _ = edge(ts[max(k - 1, 0)], ts[min(k + 1, len(ts) - 1)]); kk = int(np.argmax(ep))
        if ep[kk] >= min_el:
            a = look(tle, lat, lon, [aos, los])[1]
            out.append(dict(catnr=tle["catnr"], name=SATS.get(tle["catnr"], {}).get("name", tle.get("name")),
                            mhz=SATS.get(tle["catnr"], {}).get("mhz"), aos=float(aos), los=float(los), tca=float(fp[kk]),
                            max_el=round(float(ep[kk]), 1), az_aos=round(float(a[0])), az_los=round(float(a[1]))))
        i = j
    return out


def upcoming(tles, lat, lon, now=None, hours=24, min_el=20.0, sats=None):
    now = now or time.time(); out = []
    for cat, t in (tles or {}).items():
        if sats and int(cat) not in sats: continue
        try: out += passes(t, lat, lon, now - 900, hours, min_el)
        except Exception: continue
    return sorted([p for p in out if p["los"] > now], key=lambda p: p["aos"])
