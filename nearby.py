"""Bluetooth and Zigbee devices nearby: one list out of everything that hears them.

  the Pi's Bluetooth chip   ble_scan.py -> ble_dev      names, makers, level in dBm, all the time
  the raw signal            air24.py -> air_dev         connections, classic Bluetooth, who asks whom, timing, 802.15.4 frames
  an ESP32-C5's own radio   modem.zsurvey -> air_dev    802.15.4 frames with their level in dBm

They are matched by address: a Bluetooth LE address is the same in both; the lower half of a classic address is the end of the
public address many devices also advertise with. items() gives them the way decoded.py gives every other kind, as kind "nearby".
Addresses that change (phones, trackers) are never matched to the one before: that they can't be followed is what changing is for.
"""
import json, sqlite3

KIND, BAND = "nearby", "wifi"
KEEP_S = 7 * 86400                       # as long as ble_scan.py keeps its list
SUM = ("packets", "bytes", "sent")       # added up from one recording to the next; the rest is the newest value
UNION = ("chans", "asks", "asked_by", "to", "polls", "pdus")
HEARD = {"chip": "Bluetooth chip", "raw": "raw signal", "radio": "802.15.4 radio"}


def table(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS air_dev (proto TEXT, id TEXT, first REAL, last REAL, n INTEGER, data TEXT, PRIMARY KEY (proto, id));
                        CREATE INDEX IF NOT EXISTS air_dev_last ON air_dev(last);
                        CREATE TABLE IF NOT EXISTS air_rec (ts REAL PRIMARY KEY, device TEXT, mhz REAL, seconds REAL, lost REAL, n TEXT, took REAL);""")


def _merge(old, new):
    out = dict(old)
    for k, v in new.items():
        if v is None or v == []: continue
        if k in SUM: out[k] = (old.get(k) or 0) + v
        elif k in UNION: out[k] = (v + [x for x in old.get(k) or [] if x not in v])[:16]
        elif k == "types": out[k] = {a: (old.get(k) or {}).get(a, 0) + v.get(a, 0) for a in {*v, *(old.get(k) or {})}}
        elif k.startswith("heard_"): out[k] = max(v, old.get(k) or 0)
        elif k == "data" and len(old.get(k) or "") > len(v): continue
        else: out[k] = v
    return out


def store(db, entries, ts, heard):
    """Add what one listen found: {(proto, id): entry} from air24.summarise(). heard: "raw" or "radio"."""
    table(db)
    for (proto, i), e in entries.items():
        e = {k: v for k, v in e.items() if k != "n"} | {"heard_" + heard: ts}; n = entries[proto, i]["n"]
        r = db.execute("SELECT first, last, n, data FROM air_dev WHERE proto = ? AND id = ?", (proto, i)).fetchone(); first = last = ts; e = _merge({}, e)
        if r:                                                  # a recording takes a while to read, so newer news can be in already
            old = json.loads(r[3]); e = _merge(old, e) if ts >= r[1] else _merge(e, old); first, last, n = min(r[0], ts), max(r[1], ts), n + r[2]
        db.execute("INSERT OR REPLACE INTO air_dev VALUES (?,?,?,?,?,?)", (proto, i, first, last, n, json.dumps(e)))
    db.commit()


def store_recording(db, entries, ts, device, mhz, seconds, lost, took):
    store(db, entries, ts, "raw"); n = {}
    for p, _ in entries: n[p] = n.get(p, 0) + 1
    db.execute("INSERT OR REPLACE INTO air_rec VALUES (?,?,?,?,?,?,?)", (ts, device, mhz, seconds, lost, json.dumps(n), took))
    db.execute("DELETE FROM air_dev WHERE last < ?", (ts - KEEP_S,)); db.execute("DELETE FROM air_rec WHERE ts < ?", (ts - KEEP_S,)); db.commit()


def gap(db, wanted):
    """Seconds between recordings: longer than asked for where the reading would take over a seventh of the time."""
    L = last_recordings(db, 3); return max(wanted, 7 * max((r["took"] or 0 for r in L), default=0))


def known_links(db, now, age=1800):
    """Connections heard lately, so that single packets of theirs count: {access address: CRCInit}."""
    try: return {int(i, 16): json.loads(d)["crc_init"] for i, d in db.execute("SELECT id, data FROM air_dev WHERE proto = 'link' AND last > ?", (now - age,))}
    except sqlite3.OperationalError: return {}


def from_zsurvey(res):
    """What modem.zsurvey() heard, as air24.summarise() has it."""
    import air24, phy154
    F = []
    for c in res:
        for f in c.get("frames") or []:
            try: b = bytes.fromhex(f["psdu"])
            except ValueError: continue
            if len(b) >= 3 and b[0] & 7 != 2: F.append(dict(phy154.parse_mac(b + b"\0\0"), channel=c["channel"], rssi=f["rssi"], t_us=f["t"]))
    return {("z154", k): e for k, e in air24.z_devices(F).items()}


# ---------------- the list ----------------
def _maker(v): return f"maker {v}" if v and v.startswith("0x") else v
def _what(d):
    v, k = d.get("vendor"), d.get("kind")
    if k and v and v != "—": return k if k.lower().startswith(v.lower()) or v == "Apple" else f"{v} {k}"
    return k or (f"{v} device" if v and not v.startswith("0x") else "Bluetooth device")


def _chip(db, t0, t1):
    try: rows = db.execute("SELECT addr, addr_type, first_seen, last_seen, name, vendor, kind, adv_type, rssi_last, rssi_max, count FROM ble_dev WHERE last_seen >= ? AND first_seen <= ?", (t0, t1)).fetchall()
    except sqlite3.OperationalError: return {}
    return {r[0]: dict(zip(("addr", "addr_type", "first", "last", "name", "vendor", "kind", "adv_type", "rssi", "rssi_max", "count"), r)) for r in rows}


def _air(db, t0, t1):
    out = {"ble": {}, "link": {}, "classic": {}, "z154": {}}
    try: rows = db.execute("SELECT proto, id, first, last, n, data FROM air_dev WHERE last >= ? AND first <= ?", (t0, t1)).fetchall()
    except sqlite3.OperationalError: return out
    for p, i, a, b, n, d in rows: out[p][i] = dict(json.loads(d), first=a, last=b, n=n)
    return out


def _item(i, title, line, group, heard, e, fields, **kw):
    F = {k: v for k, v in fields.items() if v not in (None, "", [])}
    F["Heard by"] = " and ".join(HEARD[h] for h in heard)
    r = dict(kind=KIND, id=i, model=None, title=title, line=line, confidence="decoded", fields=F, data=dict(group=group, heard=heard), band=BAND, freq=e.get("mhz") or 2440, source=F["Heard by"],
             device=None, n=e["n"], first=e["first"], last=e["last"], line_ts=e["last"], at={k: e["last"] for k in F}, rssi=None, snr=e.get("snr"), lat=None, lon=None)
    r.update(kw); return r


def _names(ids, name, most=4):
    L = [name(i) for i in ids]; return ", ".join(L[:most]) + (f" and {len(L) - most} more" if len(L) > most else "")


def items(db, t0, t1):
    """Every device, connection and network member heard in a window, most recent first, with what each source knows of it."""
    import ble_scan
    C, A = _chip(db, t0, t1), _air(db, t0, t1); out = []
    P = {}                                                     # address -> what it is, for naming the other end of things
    for a in {*C, *A["ble"]}:
        c, r = C.get(a, {}), A["ble"].get(a, {}); ad = {}
        if r.get("data"): ad = ble_scan.parse_ad(bytes.fromhex(r["data"]))
        P[a] = dict(name=(c.get("name") or ad.get("name") or "").strip() or None, vendor=c.get("vendor") or ad.get("vendor"), kind=c.get("kind") or ad.get("kind"), fixed=c.get("addr_type") == 0 or r.get("random") is False)
    who = lambda a: (P.get(a) or {}).get("name") or (_what(P[a]) if a in P and (P[a]["kind"] or P[a]["vendor"]) else a)
    L = {}                                                     # address -> connections it's an end of
    for i, e in A["link"].items():
        for a in (e.get("a"), e.get("b")):
            if a: L.setdefault(a, []).append((i, e))
    tail = {a.replace(":", "")[6:]: a for a in P if P[a]["fixed"]}
    classic = {}
    for lap, e in A["classic"].items():
        if lap in tail: classic[tail[lap]] = e
        else: out.append(_classic(lap, e))
    for a in P:
        c, r, p, k = C.get(a), A["ble"].get(a), P[a], classic.get(a); ends = [(e["b"] if e["a"] == a else e["a"]) for _, e in L.get(a, [])]
        heard = (["chip"] if c else []) + (["raw"] if r or k else []); T = [x for x in (c, r, k) if x]
        F = {"What": _what(p) if p["kind"] or p["vendor"] else None, "Maker": _maker(p["vendor"]) if p["vendor"] != "—" else None, "Address": a + (" (fixed)" if p["fixed"] else " (changes every few minutes)" if a[0] in "01234567" else " (random)")}
        if r:
            F.update({"Adverts every": f"{r['every_ms']:.0f} ms" if r.get("every_ms") else None, "Advert type": ", ".join(r.get("pdus") or []), "Extended adverts": r.get("extended"),
                      "Asked for more by": _names(r.get("asked_by") or [], who), "Asks for more from": _names(r.get("asks") or [], who),
                      "Frequency offset": f"{r['off_khz']:+.0f} kHz" if r.get("off_khz") is not None else None, "Raw signal": f"{r['snr']:.0f} dB over noise" if r.get("snr") is not None else None})
        if ends: F["Connected with"] = _names(ends, who)
        if k: F["Classic Bluetooth"] = f"active, {k['n']} packets heard"
        if c: F.update({"Level": f"{c['rssi']} dBm now, {min(c['rssi_max'], 0)} dBm at best" if c["rssi_max"] <= 0 else f"{c['rssi']} dBm", "Adverts counted by the chip": f"{c['count']:,}"})
        s = ([_what(p)] if p["name"] and (p["kind"] or p["vendor"]) else []) + ([f"{c['rssi']} dBm"] if c else []) + ([f"advert every {r['every_ms']:.0f} ms"] if r and r.get("every_ms") else []) + \
            ([f"connected with {who(ends[0])}"] if ends else []) + (["asks others for details"] if r and r.get("asks") and not r.get("pdus") else []) + (["classic Bluetooth too"] if k else [])
        named = p["name"] or p["fixed"] or k
        out.append(_item(a, p["name"] or (_what(p) if p["kind"] or p["vendor"] else a), ", ".join(s), "device" if named else "passing", heard,
                         dict(n=(c or {}).get("count", 0) + (r or {}).get("n", 0) + (k or {}).get("n", 0), first=min(x["first"] for x in T), last=max(x["last"] for x in T), mhz=(r or k or {}).get("mhz") or 2426, snr=(r or k or {}).get("snr")),
                         F, rssi=c["rssi"] if c else None))
    for i, e in A["link"].items(): out.append(_link(i, e, who))
    polled = {f"{e['pan']}/{t}" for e in A["z154"].values() for t in e.get("polls") or []}
    for i, e in A["z154"].items(): out.append(_zigbee(i, e, i in polled))
    return sorted(out, key=lambda e: -e["last"])


def _classic(lap, e):
    ask = {"9E8B33": "general", "9E8B00": "limited"}.get(lap); addr = ":".join((lap[:2], lap[2:4], lap[4:]))
    F = {"Address ends in": None if ask else addr, "Busiest": f"{e['per_s']:g} packets a second in the 8 MHz watched" if e.get("per_s") else None, "Longest packet": f"{e['longest_us']} µs" if e.get("longest_us") else None,
         "Channels": f"{len(e.get('chans') or [])} of 79 heard", "Raw signal": f"{e['snr']:.0f} dB over noise"}
    return _item("classic " + lap, "Classic Bluetooth search" if ask else f"Classic Bluetooth …{addr}", "something is looking for devices to pair with" if ask else f"a headset, speaker, car or computer in use, {e['snr']:.0f} dB over noise", "link", ["raw"], e, F)


def _link(i, e, who):
    ends = [who(a) for a in (e.get("a"), e.get("b")) if a]; n, b = e.get("packets") or 0, e.get("bytes") or 0
    F = {"Between": " and ".join(ends) or "not known: it began before we listened", "Meets every": f"{e['interval_ms']:g} ms" if e.get("interval_ms") else None, "Packets heard": n, "Data in them": f"{b:,} bytes, not read" if b else "none, only keeping the connection",
         "Seen beginning": "yes" if e.get("begun") else None, "Access address": i, "Channels": ", ".join(f"{f} MHz" for f in sorted(e.get("chans") or [])[:6]), "Raw signal": f"{e['snr']:.0f} dB over noise"}
    return _item("link " + i, " ↔ ".join(ends) if len(ends) == 2 else "Bluetooth connection", (f"{n} packets, " + (f"{b:,} bytes of data" if b else "idle")) if n else "a connection was made", "link", ["raw"], e, F)


def _zigbee(i, e, parent):
    st = e.get("stack") or ""; st = "Thread" if st.startswith("Thread") else st or "802.15.4"; hub = e["addr"] == "0x0000" and st == "Zigbee" or e.get("coordinator")
    role = "coordinator" if hub else "router" if parent else "battery device" if e.get("polls") else "device"
    heard = [h for h in ("raw", "radio") if e.get("heard_" + h)]; lv = f"{e['rssi']} dBm" if e.get("rssi") is not None else f"{e['snr']:.0f} dB over noise" if e.get("snr") is not None else None
    F = {"Network": f"{e['pan']} on channel {e['ch']} ({e['mhz']} MHz)", "Address": e["addr"], "Full address": e.get("ieee"), "Role": {"router": "passes messages on for others", "battery device": "sleeps, and asks its router for messages"}.get(role, role),
         "Talks to": _names(e.get("to") or [], str), "Asks every": f"{e['poll_ms'] / 1000:.1f} s" if e.get("poll_ms") else None, "Heard through": e.get("via"), "Messages": ", ".join(f"{v} {k}" for k, v in sorted((e.get("types") or {}).items(), key=lambda kv: -kv[1])),
         "Open to new devices": {True: "yes", False: "no"}.get(e.get("permit_join")), "Network's full name": e.get("ext_pan"), "Frequency offset": f"{e['off_khz']:+.0f} kHz" if e.get("off_khz") is not None else None, "Level": lv}
    how = lv if e.get("sent") else f"heard through {e['via']}" if e.get("via") else "only spoken to so far"
    return _item("z154 " + i, f"{st} {role} {e['addr']}", ", ".join(x for x in (f"network {e['pan']}, channel {e['ch']}", how) if x), "zigbee", heard, e, F, rssi=e.get("rssi"))


def last_recordings(db, n=12):
    try: return [dict(zip(("ts", "device", "mhz", "seconds", "lost", "n", "took"), r[:5] + (json.loads(r[5]), r[6]))) for r in db.execute("SELECT * FROM air_rec ORDER BY ts DESC LIMIT ?", (n,))]
    except sqlite3.OperationalError: return []
