"""Which Wi-Fi networks and access points are yours, and what they're called. Vendor-neutral, discovered automatically,
overridable from the web page.

Grouping BSSIDs into access points
    An access point broadcasts each SSID on each radio under its own BSSID, all derived from one base MAC address.
    Vendors derive them differently (setting the locally-administered bit, changing a few bits in the first, fourth or
    last byte), but the results stay close: same bytes 2-3, and bytes 4-6 differ in only a few bits. BSSIDs that close
    together are grouped as one AP (same_ap()). The user can split a wrong group by labelling a BSSID on its own.

Who owns what (resolve()), most specific first:
    1. the user's label on that BSSID (a whole AP's BSSIDs get the label when the user labels the AP)
    2. the user's label on the SSID
    3. automatic: the Pi's own Wi-Fi link. The SSID it's connected to is yours, every AP carrying that SSID is yours, and
       so is everything else those APs broadcast (an IoT or hidden SSID on your own AP). SSIDs only spread ownership
       from the Pi's network or a user label, never from an AP's other SSIDs, so a common name like "xfinitywifi" on
       your router doesn't make every neighbour's "xfinitywifi" yours.
    4. an AP named in ap_names.json (imported once; see seed_from_legacy) counts as yours if nothing above decides.
    5. otherwise: a neighbour.
    ap_names.json (BSSID bytes 2-5 -> name), if present, is imported once as names for your APs.

Labels live in the net_labels table: (kind 'bssid' | 'ssid', key, owner 'mine' | 'neighbour' | NULL, name).
"""
import os, json, time, sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BITS = 6          # bytes 4-6 of two BSSIDs of one AP differ in at most this many bits


def _octets(b):
    try:
        o = [int(x, 16) for x in b.lower().split(":")]
        return o if len(o) == 6 else None
    except (ValueError, AttributeError):
        return None


def same_ap(a, b):
    A, B = _octets(a), _octets(b)
    if not A or not B or A[1:3] != B[1:3]: return False
    if A[0] != B[0] and not ((A[0] | B[0]) & 0x02): return False      # two different global OUIs
    return sum(bin(x ^ y).count("1") for x, y in zip(A[3:], B[3:])) <= MAX_BITS


def group_bssids(bssids, split=()):
    """{bssid: ap_id}. ap_id is the group's lowest BSSID. BSSIDs in `split` stay on their own."""
    bs = sorted(set(b.lower() for b in bssids if _octets(b)))
    parent = {b: b for b in bs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for i, a in enumerate(bs):
        if a in split: continue
        for b in bs[i + 1:]:
            if b not in split and same_ap(a, b):
                ra, rb = find(a), find(b)
                if ra != rb: parent[max(ra, rb)] = min(ra, rb)
    return {b: find(b) for b in bs}


def ensure_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS net_labels (kind TEXT, key TEXT, owner TEXT, name TEXT, updated REAL,
                  PRIMARY KEY (kind, key))""")


def load_labels(db):
    try:
        rows = db.execute("SELECT kind, key, owner, name FROM net_labels").fetchall()
    except sqlite3.OperationalError:
        rows = []
    L = {"bssid": {}, "ssid": {}}
    for kind, key, owner, name in rows:
        if kind in L: L[kind][key if kind == "ssid" else key.lower()] = dict(owner=owner or None, name=name or None)
    return L


def legacy_names():
    """ap_names.json: {"bytes2-5": name}. Only used to seed labels once."""
    try:
        with open(os.path.join(HERE, "ap_names.json")) as f:
            return {k.lower(): v for k, v in json.load(f).items() if not k.startswith("_") and len(k.split(":")) == 4}
    except Exception:
        return {}


def set_label(db, kind, key, owner=None, name=None, keep=("owner", "name")):
    """Set (or with owner='auto' / name='', clear) one label. `keep` lists the fields to leave alone when None."""
    ensure_table(db)
    key = key if kind == "ssid" else key.lower()
    cur = db.execute("SELECT owner, name FROM net_labels WHERE kind = ? AND key = ?", (kind, key)).fetchone() or (None, None)
    o = cur[0] if owner is None and "owner" in keep else (None if owner in ("auto", "", None) else owner)
    n = cur[1] if name is None and "name" in keep else (name.strip()[:60] if name else None)
    if o is None and n is None:
        db.execute("DELETE FROM net_labels WHERE kind = ? AND key = ?", (kind, key))
    else:
        db.execute("INSERT OR REPLACE INTO net_labels VALUES (?,?,?,?,?)", (kind, key, o, n, time.time()))


def resolve(nets, labels, pi_bssid=None, legacy=None):
    """Annotate survey networks in place and summarise them.

    nets: [dict(bssid, ssid, ...)] (one per BSSID). Adds to each: ap_id, ap_name (the AP's name, yours or a neighbour's
    label), owner ('mine' | 'neighbour'), owner_why, ssid_name (the user's label for the SSID), ap (= ap_name for your
    APs only, None otherwise: what the classifier matches against).
    Returns dict(aps=[...], ssids=[...], pi=dict(bssid, ssid, ap_id) or None).
    """
    LB, LS = labels.get("bssid", {}), labels.get("ssid", {})
    legacy = legacy or {}
    split = {b for b, v in LB.items() if v.get("split")}
    by_b = {n["bssid"].lower(): n for n in nets if _octets(n.get("bssid"))}
    if pi_bssid and pi_bssid.lower() not in by_b:
        by_b[pi_bssid.lower()] = dict(bssid=pi_bssid.lower(), ssid=None, phantom=True)
    gid = group_bssids(by_b, split)
    groups = {}
    for b, g in gid.items(): groups.setdefault(g, []).append(b)

    pi = None
    mine_ssids = {s for s, v in LS.items() if v.get("owner") == "mine"}
    neigh_ssids = {s for s, v in LS.items() if v.get("owner") == "neighbour"}
    auto_ssid = None
    if pi_bssid and pi_bssid.lower() in by_b:
        pb = pi_bssid.lower(); auto_ssid = by_b[pb].get("ssid")
        pi = dict(bssid=pb, ssid=auto_ssid, ap_id=gid[pb])
        if auto_ssid and auto_ssid not in neigh_ssids: mine_ssids.add(auto_ssid)

    aps = {}
    for g, members in groups.items():
        ex = [LB[b]["owner"] for b in members if b in LB and LB[b].get("owner")]
        names = [LB[b]["name"] for b in members if b in LB and LB[b].get("name")]
        leg = [legacy[":".join(b.split(":")[1:5])] for b in members if ":".join(b.split(":")[1:5]) in legacy]
        ssids = sorted({by_b[b].get("ssid") for b in members if by_b[b].get("ssid")})
        if ex:
            owner = max(set(ex), key=ex.count); why = "you said so"
        elif pi and pi["ap_id"] == g:
            owner, why = "mine", "the Pi is connected to it"
        elif set(ssids) & mine_ssids:
            s = sorted(set(ssids) & mine_ssids)[0]
            owner, why = "mine", (f"it carries {s}, the Pi's network" if s == auto_ssid else f"it carries {s}, which you marked as yours")
        elif leg:
            owner, why = "mine", "listed in ap_names.json"
        else:
            owner, why = "neighbour", "not one of yours"
        name = max(set(names), key=names.count) if names else (leg[0] if leg else None)
        aps[g] = dict(ap_id=g, owner=owner, why=why, name=name, members=sorted(members), ssids=ssids)
    # number your unnamed APs so they can be told apart
    k = 0
    for g in sorted(aps):
        A = aps[g]
        if A["owner"] == "mine" and not A["name"]:
            k += 1; A["auto_name"] = f"Your AP {k} (…{g[-5:]})"

    for b, n in by_b.items():
        if n.get("phantom"): continue
        A = aps[gid[b]]
        own, why = A["owner"], A["why"]
        lb = LB.get(b) or {}
        if lb.get("owner") and lb["owner"] != own: own, why = lb["owner"], "you said so (this BSSID)"
        s = n.get("ssid")
        if s and s in LS and LS[s].get("owner") and not lb.get("owner") and not any(LB.get(m, {}).get("owner") for m in A["members"]):
            own, why = LS[s]["owner"], f"you marked {s} as {'yours' if LS[s]['owner'] == 'mine' else 'a neighbour'}"
        nm = lb.get("name") or A["name"] or A.get("auto_name")
        n.update(ap_id=gid[b], ap_name=nm, owner=own, owner_why=why, ssid_name=(LS.get(s) or {}).get("name") if s else None,
                 ap=nm if own == "mine" else None)

    ss = {}
    for n in by_b.values():
        if n.get("phantom") or not n.get("ssid"): continue
        e = ss.setdefault(n["ssid"], dict(ssid=n["ssid"], aps=set(), bssids=0, mine_aps=0, rssi=None, label=(LS.get(n["ssid"]) or {}))); e["bssids"] += 1
        e["aps"].add(n["ap_id"])
        if n.get("rssi") is not None: e["rssi"] = max(n["rssi"], e["rssi"] if e["rssi"] is not None else n["rssi"])
    ssids = []
    for s, e in ss.items():
        mine_aps = sum(1 for g in e["aps"] if aps[g]["owner"] == "mine")
        lab = e["label"]
        owner = lab.get("owner") or ("mine" if s == auto_ssid else "mine" if mine_aps and mine_aps == len(e["aps"]) else
                                     "neighbour" if not mine_aps else "mixed")
        ssids.append(dict(ssid=s, owner=owner, set_by_you=bool(lab.get("owner")), name=lab.get("name"), aps=len(e["aps"]), mine_aps=mine_aps,
                          bssids=e["bssids"], rssi=e["rssi"], pi=s == auto_ssid))
    ap_list = []
    for g, A in aps.items():
        mem = [by_b[b] for b in A["members"] if not by_b[b].get("phantom")]
        if not mem: continue
        ap_list.append(dict(ap_id=g, owner=A["owner"], why=A["why"], name=A["name"], auto_name=A.get("auto_name"), ssids=A["ssids"],
                            bssids=[m["bssid"] for m in mem], channels=sorted({m.get("channel") for m in mem if m.get("channel")}),
                            rssi=max((m.get("rssi") for m in mem if m.get("rssi") is not None), default=None),
                            set_by_you=any(LB.get(b, {}).get("owner") for b in A["members"]),
                            named_by_you=any(LB.get(b, {}).get("name") for b in A["members"]), pi=bool(pi and pi["ap_id"] == g)))
    ap_list.sort(key=lambda a: (a["owner"] != "mine", -(a["rssi"] or -200)))
    ssids.sort(key=lambda s: (s["owner"] not in ("mine", "mixed"), -(s["rssi"] or -200)))
    return dict(aps=ap_list, ssids=ssids, pi=pi)


def seed_from_legacy(db, nets):
    """Once: names from ap_names.json onto the APs heard, so they can be edited on the page. Ownership stays automatic
    (resolve() still counts a listed AP as yours if nothing else says so)."""
    ensure_table(db)
    if db.execute("SELECT value FROM meta WHERE key = 'netlabels_seeded'").fetchone(): return False
    leg = legacy_names()
    if not leg or not nets: return False
    gid = group_bssids([n["bssid"] for n in nets])
    named = {}
    for b, g in gid.items():
        k = ":".join(b.split(":")[1:5])
        if k in leg: named[g] = leg[k]
    if not named: return False
    for b, g in gid.items():
        if g in named: set_label(db, "bssid", b, name=named[g])
    db.execute("INSERT OR REPLACE INTO meta VALUES ('netlabels_seeded', ?)", (json.dumps(time.time()),))
    db.commit()
    return True
