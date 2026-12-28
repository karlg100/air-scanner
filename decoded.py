"""Decoded data: what signals said, whatever decoder read them. One way in, one way out, for every kind.

A decoder calls store() (or returns the same dicts from a listener, see docs/plugins.md). The Decoded page, each band's
Decoded tab, /api/decoded and the MCP tool all read items(). Rows are kept in the `decodes` table with the sweeps.

An item is one thing (an aircraft, a station, a storm, a sensor), told apart by its kind and id. A decoder adds a row
when something about it changed; the newest value of each field is what is shown.
"""
import json, sqlite3, time

KINDS = {                         # what a kind is called on the page, in the order the page shows them
    "alert": dict(label="Weather alerts", one="alert", many="alerts"),
    "aircraft": dict(label="Aircraft", one="aircraft", many="aircraft"),
    "flight message": dict(label="Flight messages", one="aircraft", many="aircraft"),
    "flight weather": dict(label="Flight weather", one="report", many="reports"),
    "station": dict(label="Radio stations", one="station", many="stations"),
    "lightning": dict(label="Lightning", one="storm", many="storms"),
    "nearby": dict(label="Bluetooth and Zigbee", one="device", many="devices"),       # made by nearby.py, not from rows of `decodes`
    "car": dict(label="Cars", one="car", many="cars"),                                # made by cars.py, from what tire sensors said
    "sensor": dict(label="Sensors and meters", one="device", many="devices"),
    "lora": dict(label="LoRa and Meshtastic", one="radio", many="radios"),
    "ship": dict(label="Ships", one="ship", many="ships"),
    "balloon": dict(label="Weather balloons", one="balloon", many="balloons"),
    "ham": dict(label="Ham radio positions", one="station", many="stations"),
    "pager": dict(label="Pagers", one="transmitter", many="transmitters"),
    "other": dict(label="Other messages", one="sender", many="senders"),
}
# decoders that store rtl_433's way, by a model and its readings: which of those aren't sensors
MODELS = (("ACARS", "flight message"), ("APRS", "ham"), ("AIS", "ship"), ("Weather balloon", "balloon"), ("Weather alert", "alert"), ("Meshtastic", "lora"), ("LoRa", "lora"), ("private LoRa network", "lora"), ("POCSAG", "pager"), ("FLEX", "pager"))
# An aircraft that leaves something out no longer sends it: its height of minutes ago isn't its height now. Older rows fill in only these.
AIR_FRESH_S = 60
AIR_STAYS = {"title", "confidence", "lat", "lon", "Callsign", "Airline", "Registration", "Registered in", "Type", "Squawk", "Position", "Address", "Heard through", "Messages",
             "callsign", "category", "squawk", "via", "registration", "country", "airline", "messages"}
MERGE_ROWS = 12                   # newest rows of an item that are looked through for its fields
STATION_LOOKBACK_S = 6 * 3600     # a call sign doesn't change: name a station's signal by what was read hours ago

_READINGS = (("temperature_C", "Temperature", "{:.1f} °C"), ("temperature_F", "Temperature", "{:.1f} °F"), ("humidity", "Humidity", "{:.0f} %"),
             ("pressure_kPa", "Pressure", "{:.1f} kPa"), ("pressure_PSI", "Pressure", "{:.1f} psi"), ("wind_avg_km_h", "Wind", "wind {:.1f} km/h"),
             ("rain_mm", "Rain", "rain {:.1f} mm"), ("battery_ok", "Battery", None), ("state", "State", "{}"), ("button", "Button", "button {}"),
             ("cmd", "Command", "cmd {}"), ("code", "Code", "code {}"), ("consumption_data", "Consumption", "{} units"))


def kind_of(model):
    return model if model in KINDS else next((k for m, k in MODELS if (model or "").startswith(m)), "sensor")


def _where_kind(kind):
    """A kind as SQL on the model column."""
    own = [m + "%" for m, k in MODELS if kind in ("sensor", k)]
    if kind == "sensor": return f"model NOT IN ({','.join('?' * len(KINDS))})" + " AND model NOT LIKE ?" * len(own), list(KINDS) + own
    return "(model = ?" + " OR model LIKE ?" * len(own) + ")", [kind] + own


def table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS decodes (ts REAL, device TEXT, band TEXT, source TEXT, freq REAL, model TEXT,
                  dev_id TEXT, rssi REAL, snr REAL, data TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS decodes_band_ts ON decodes(band, ts)")


def row(device, band, kind, d, source=None):
    """One item as a row of `decodes`. The kind goes in the model column, so items group on indexed columns alone."""
    if kind not in KINDS or kind in ("sensor", "nearby", "car"): raise ValueError("kind: " + ", ".join(k for k in KINDS if k not in ("sensor", "nearby", "car")))
    if d.get("id") in (None, "") or d.get("freq_mhz") is None: raise ValueError("an item needs id and freq_mhz")
    data = {k: d[k] for k in ("title", "line", "confidence", "lat", "lon") if d.get(k) not in (None, "")}
    data["fields"] = {str(k): v for k, v in (d.get("fields") or {}).items() if v not in (None, "")}
    if d.get("data"): data["data"] = {str(k): v for k, v in d["data"].items() if v is not None}
    return (d.get("ts") or time.time(), device, band, source or d.get("source") or kind, float(d["freq_mhz"]), kind, str(d["id"]),
            d.get("rssi"), d.get("snr"), json.dumps(data))


def store(db, device, band, kind, items, source=None):
    """Add decoded items. Each is a dict: id and freq_mhz, and as known ts, title, line (one short summary), fields
    (label -> value, in the order to show them), data (raw numbers for maps and tools), confidence ("likely" or "possible" for what
    is recognised rather than decoded and checked), lat, lon, rssi, snr."""
    rows = [row(device, band, kind, d, source) for d in items]
    if not rows: return 0
    table(db); db.executemany("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", rows); db.commit()
    return len(rows)


def readings(data):
    """rtl_433's keys -> ({label: value}, one short line)."""
    out, line = {}, []
    for k, label, f in _READINGS:
        if k not in data: continue
        v = data[k]
        if k == "battery_ok": s = "battery " + ("ok" if v else "LOW")
        else:
            try: s = f.format(v)
            except (ValueError, TypeError): s = f"{k} {v}"
        line.append(s); out[label] = s.split(" ", 1)[1] if s.split(" ", 1)[0] in ("battery", "wind", "rain", "button", "cmd", "code") else s
    if data.get("type") == "TPMS":                           # a tire: its pressure first, both ways
        kpa = data.get("pressure_kPa") or (data.get("pressure_PSI") or 0) * 6.894757
        if kpa: line = [f"tire {kpa / 6.894757:.0f} psi ({kpa:.0f} kPa)"] + [s for s in line if "kPa" not in s and "psi" not in s]
    if data.get("summary"): line = [str(data["summary"])]    # the scanner's own decoders (datamodes/) write the line themselves
    known = {k for k, _, _ in _READINGS} | {"summary", "lat", "lon", "model", "id", "text"} | {"mic", "protocol", "subtype", "sequence_num"}
    for k, v in data.items():
        if k not in known and isinstance(v, (str, int, float)) and v != "": out[k.replace("_", " ").capitalize()] = v
    return out, ", ".join(line[:4])


def _parse(model, text):
    try: d = json.loads(text or "{}")
    except ValueError: d = {}
    if not isinstance(d, dict): d = {}
    if model not in KINDS:
        f, line = readings(d)
        d = dict(fields=f, line=line, lat=d.get("lat"), lon=d.get("lon"), title=d.get("name") if isinstance(d.get("name"), str) else None)
    return d


def bands_in(db):
    """Bands with decodes, by hopping along the (band, ts) index: every query names its bands so it can use that index."""
    out, b = [], ""
    while True:
        r = db.execute("SELECT band FROM decodes WHERE band > ? ORDER BY band LIMIT 1", (b,)).fetchone()
        if not r: return out
        b = r[0]; out.append(b)


def items(db, t0, t1, bands=None, kind=None, limit=400):
    """Everything decoded in a window, one entry per item, most recent first."""
    try: bands = bands_in(db) if bands is None else list(bands)
    except sqlite3.OperationalError as e:
        if "no such table" in str(e): return []
        raise
    if not bands: return []
    where, args = f"band IN ({','.join('?' * len(bands))}) AND ts BETWEEN ? AND ?", bands + [t0, t1]
    if kind: q, more = _where_kind(kind); where += " AND " + q; args += more
    rows = db.execute(f"""SELECT * FROM (SELECT band, model, dev_id, ts, source, freq, rssi, snr, data, device,
                 ROW_NUMBER() OVER w AS k, COUNT(*) OVER g AS n, MIN(ts) OVER g AS first, MAX(rssi) OVER g AS best
                 FROM decodes WHERE {where} WINDOW g AS (PARTITION BY model, dev_id), w AS (PARTITION BY model, dev_id ORDER BY ts DESC))
                 WHERE k <= ? ORDER BY ts DESC""", args + [MERGE_ROWS]).fetchall()
    out = {}
    for band, model, did, ts, src, f, rssi, snr, data, dev, k, n, first, best in rows:
        key = (model, did or ""); e = out.get(key)
        if e is None:
            if len(out) >= limit: continue
            kd = kind_of(model)
            e = out[key] = dict(kind=kd, id=did or "", model=None if model in KINDS else model, title=None, line=None, confidence=None, fields={}, data={}, band=band, freq=round(f, 4) if f else f,
                                source=src, device=dev, n=n, first=first, last=ts, line_ts=None, at={}, rssi=best, snr=snr, lat=None, lon=None, pos_ts=None)
            if kd == "sensor": e["title"] = (model or "?") + (f" #{did}" if did else "")
        d = _parse(model, data); gone = e["kind"] == "aircraft" and e["last"] - ts > AIR_FRESH_S
        for a in ("title", "line", "confidence", "lat", "lon"):
            if e[a] in (None, "") and d.get(a) not in (None, "") and not (gone and a not in AIR_STAYS):
                e[a] = d[a]
                if a == "line": e["line_ts"] = ts
                if a == "lat": e["pos_ts"] = ts
        for a, v in (d.get("fields") or {}).items():
            if a not in e["fields"] and not (gone and a not in AIR_STAYS): e["fields"][a] = v; e["at"][a] = ts
        for a, v in (d.get("data") or {}).items() if model in KINDS else ():
            if not (gone and a not in AIR_STAYS): e["data"].setdefault(a, v)
    for e in out.values(): e.update(title=e["title"] or e["id"] or e["model"], confidence=e["confidence"] or "decoded")
    return sorted(out.values(), key=lambda e: -e["last"])


def history(db, kind, ident, t0, t1, model=None, limit=60):
    """How one item's summary changed, newest first: the songs a station played, an aircraft's climb."""
    want = model or kind
    try:
        bs = bands_in(db)
        rows = db.execute(f"SELECT ts, data, freq, rssi FROM decodes WHERE band IN ({','.join('?' * len(bs))}) AND ts BETWEEN ? AND ? AND model = ? AND dev_id = ? "
                          "ORDER BY ts DESC LIMIT 2000", bs + [t0, t1, want, ident]).fetchall()
    except sqlite3.OperationalError: return []
    out = []
    for ts, data, f, rssi in rows:
        line = _parse(want, data).get("line")
        if not line: continue
        if out and out[-1]["line"] == line: out[-1]["ts"] = ts; continue         # the same thing said again: when it began
        if len(out) >= limit: break
        out.append(dict(ts=ts, line=line, freq=f, rssi=rssi))
    return out


def trails(db, kind, t0, t1):
    """id -> [[ts, lat, lon], ...], oldest first: where things that report a position have been."""
    try:
        bs = bands_in(db)
        q, more = _where_kind(kind)
        rows = db.execute(f"SELECT dev_id, ts, model, data FROM decodes WHERE band IN ({','.join('?' * len(bs))}) AND ts BETWEEN ? AND ? AND {q} "
                          "ORDER BY ts DESC LIMIT 20000", bs + [t0, t1] + more).fetchall()
    except sqlite3.OperationalError: return {}
    out = {}
    for did, ts, model, data in reversed(rows):
        d = _parse(model, data)
        if d.get("lat") is not None and d.get("lon") is not None: out.setdefault(did, []).append([round(ts, 1), d["lat"], d["lon"]])
    return out


def times(db, kind, t0, t1, limit=2000):
    """When each row of a kind happened, for marks on the waterfall (a lightning strike is a row)."""
    try:
        bs = bands_in(db)
        return [r[0] for r in db.execute(f"SELECT ts FROM decodes WHERE band IN ({','.join('?' * len(bs))}) AND ts BETWEEN ? AND ? AND model = ? "
                                         "ORDER BY ts DESC LIMIT ?", bs + [t0, t1, kind, limit])]
    except sqlite3.OperationalError: return []
