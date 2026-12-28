"""What the Pictures page says besides the pictures: which kinds can be received here, and how each try for one ended.

A try that finds nothing used to leave no trace, so nobody could tell a silent band from a broken decoder. note() keeps
the last tries with the reason in plain words; sources() says for each kind of picture whether a receiver here tunes it,
how well its antenna suits it, and what else it takes.
"""
import json, math, time


KEEP = 40
# Weather fax stations: where they are, one frequency to dial (upper sideband, 1.9 kHz below the published one) that is on the air day and night,
# and some daily times (UTC) at which charts start. From the stations' schedules as the NWS lists them (ocean.weather.gov, weather.gov/media/marine/rfax.pdf),
# read in December 2026. The list for Tokyo is old.
US_NOTE = "The US weather service asked in June 2026 whether to end these broadcasts, so an empty result may mean they have stopped."
FAX = [dict(name=n, lat=la, lon=lo, mhz=f, starts=s, minutes=20, note=note) for n, la, lo, f, s, note in (
    ("Boston", 42.4, -71.1, 6.3386, ("02:30", "07:45", "14:00", "17:20"), US_NOTE),
    ("Point Reyes", 38.1, -122.9, 8.6801, ("01:43", "06:57", "14:03", "18:22"), US_NOTE),
    ("Kodiak", 57.8, -152.5, 8.4571, ("03:43", "09:53", "15:43", "21:53"), US_NOTE),
    ("Honolulu", 21.4, -158.2, 11.0881, ("05:35", "09:17", "17:35", "21:17"), US_NOTE),
    ("Northwood", 51.6, -0.4, 4.6081, ("00:00", "06:00", "12:00", "18:00"), ""),
    ("Pinneberg", 53.7, 9.8, 7.8781, ("04:30", "10:50", "18:00", "22:00"), ""),
    ("Tokyo", 35.7, 139.8, 7.7931, ("02:40", "08:40"), ""),
    ("Charleville", -26.4, 146.3, 11.0281, ("02:45", "08:45"), ""))]


def distance(a, b):
    """Kilometres between two (lat, lon) along the ground."""
    la, lo, lb, ob = (math.radians(x) for x in (*a, *b))
    return 12742 * math.asin(math.sqrt(min(1.0, math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((ob - lo) / 2) ** 2)))


def fax_near(home):
    """The fax stations, nearest first; in the list's own order when the scanner's location isn't known."""
    return sorted(FAX, key=lambda s: distance(home, (s["lat"], s["lon"]))) if home else list(FAX)


SSTV = ((145.8, "nfm"), (14.23, "usb"), (7.171, "lsb"), (21.34, "usb"), (28.68, "usb"), (3.845, "lsb"))         # MHz and mode, best first


def note(c, **t):
    """Add a finished try to the list: kind, mhz, got (how many pictures), why (when none), seconds, label."""
    c.execute("BEGIN IMMEDIATE")                       # two processes write this list
    try:
        r = c.execute("SELECT value FROM meta WHERE key = 'pic_tries'").fetchone()
        cur = json.loads(r[0]) if r else []
        c.execute("INSERT OR REPLACE INTO meta VALUES ('pic_tries', ?)", (json.dumps(([dict(t, ts=t.get("ts") or time.time())] + cur)[:KEEP]),))
        c.commit()
    except BaseException:
        c.rollback(); raise


def tries(m):
    try: return json.loads(m.get("pic_tries") or "[]")
    except ValueError: return []


def why_none(decoder, mhz, seconds, tone=False, header=False, tonal=1.0):
    """Why a listening session made no picture. tone: a fax start tone was heard; header: an SSTV picture began."""
    t = f"{seconds / 60:.0f} minutes" if seconds >= 90 else f"{seconds:.0f} seconds"
    if tone: return f"a fax start tone was heard, but the chart broke off before 10 lines ({t} of listening)"
    if header: return f"an SSTV picture began but broke off ({t} of listening)"
    if decoder == "sstv": return "no SSTV picture was sent, or it was too weak: " + ("only noise or speech" if tonal < 0.9 else "tones, but no SSTV start signal or line timing") + f" in {t}"
    out = f"no fax tones in {t}"
    if decoder == "auto": out = f"no fax tones and no SSTV picture in {t}"
    return out + (". Stations only send at set times, and shortwave needs a long wire or a loop antenna" if mhz < 30 else "")


def next_start(now, starts):
    """The next of the daily UTC times (HH:MM), as unix time."""
    day = now - now % 86400
    return min(t for d in (day, day + 86400) for s in starts for t in [d + int(s[:2]) * 3600 + int(s[3:]) * 60] if t > now)


def sources(streams, gapfree, antenna, station, satdump, now=None, home=None):
    """The kinds of picture and what stands in the way of each here. streams / gapfree: {id: (name, [(lo, hi)])} of the switched-on
    receivers that can stream / record without gaps; antenna(id, lo, hi) -> antennas.fit(). home: the scanner's (lat, lon) or None. state: ready | weak | no."""
    now = now or time.time()
    def on(rx, lo, hi): return next((i for i, (_n, r) in rx.items() if any(a <= lo and hi <= b for a, b in r)), None)
    def row(kind, title, rx, lo, hi, what, missing, **kw):
        d = on(rx, lo, hi); f = antenna(d, lo, hi) if d else None
        s = dict(kind=kind, title=title, what=what, receiver=rx[d][0] if d else None, state="no" if not d else "weak" if f and f["fit"] == "poor" else "ready", need=[], **kw)
        if not d: s["need"].append(missing)
        elif s["state"] == "weak": s["need"].append(f"The antenna set for the {s['receiver']} isn't made for this, so only strong signals will come through")
        return s
    F = fax_near(home)[0] if home else None
    fax = row("wefax", "Weather fax", streams, 4.2, 12.8, "Weather charts sent by coast stations on shortwave, at set times.", "Needs a receiver that tunes shortwave (4 to 13 MHz)",
              next=F and dict(F, at=next_start(now, F["starts"])))
    if fax["state"] != "no" and not F: fax["need"].append("Enter the scanner's location below, and the nearest station is offered here. Any station can be added by hand")
    f, mode = next((x for x in SSTV if on(streams, x[0], x[0])), SSTV[0])             # the space station's, else a shortwave calling frequency
    sstv = row("sstv", "Slow-scan TV", streams, f - 0.005, f + 0.005, "Color pictures from the space station on 145.800 MHz, only on announced event days, and now and then from radio amateurs.",
               "Needs a receiver that tunes 145.8 MHz or shortwave", mhz=f, mode=mode)
    sat = row("satellite", "Weather satellites", streams, 137.05, 137.95, "Pictures of the clouds from the Meteor-M satellites as they pass over, at 137.9 MHz.", "Needs a receiver that tunes 137 MHz")
    if sat["state"] != "no":
        if not satdump: sat["need"].append("The program that turns a pass into a picture (SatDump) isn't installed")
        if not (station or {}).get("sats"): sat["need"].append("Recording of passes is off: turn it on below")
        if not satdump: sat["state"] = "no"
    vid = row("video", "Analog video", gapfree, 5725, 5875, "One black-and-white picture from an analog drone or wireless camera at 2.4 or 5.8 GHz. Digital cameras, Wi-Fi cameras and TV can't be shown.",
              "Needs an ESP32-C5 with the current firmware")
    return [vid, fax, sstv, sat]
