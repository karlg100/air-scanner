#!/usr/bin/env python3
"""Boil the FCC's private land mobile licence file down to a small nationwide list of police, fire, EMS and local government
channels, for the scanner's Police & Fire page.

    python3 scripts/build-channels.py --out channels-us.db.gz [--zip l_LMpriv.zip] [--zcta 2024_Gaz_zcta_national.zip]

Sources, both US government works in the public domain:
  FCC Universal Licensing System, weekly "Land Mobile - Private" licences (about 425 MB to download, 2.5 GB unpacked, streamed)
  Census Bureau gazetteer of ZIP code areas (their centre points)
Names of people, phone numbers, e-mail and street addresses in the FCC file are NOT copied. Standard library only."""
import argparse, collections, datetime, gzip, io, os, re, shutil, sqlite3, sys, tempfile, urllib.request, zipfile

FCC = "https://data.fcc.gov/download/pub/uls/complete/l_LMpriv.zip"
ZCTA = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_zcta_national.zip"
# FCC radio service codes: PW public safety pool; YW/YP/YF/SY trunked public safety; SG/SL/SP/GP/GF conventional 700/800
CONV, TRUNK = {"PW", "SG", "SL", "SP", "GP", "GF"}, {"YW", "YP", "YF", "SY"}
LAPSED_YEARS = 5        # agencies often go on using a channel after the licence ran out: kept, marked lapsed

POLICE = re.compile(r"\b(POLICE|SHERIFF|CONSTABLE|MARSHAL|HIGHWAY PATROL|STATE PATROL|TROOPERS?|LAW ENFORCEMENT|PD)\b")
FIRE = re.compile(r"\b(FIRE|FIREFIGHTERS?|FPD|FD|HOSE CO\w*|ENGINE CO\w*)\b")
EMS = re.compile(r"\b(EMS|AMBULANCE|EMERGENCY MEDICAL|MEDICAL SERVICES?|PARAMEDICS?|RESCUE|MEDIC|FIRST AID)\b")
OTHER = re.compile(r"\b(SCHOOLS?|UNIVERSITY|COLLEGE|ISD|EDUCATION|TRANSIT|TRANSPORTATION|PUBLIC WORKS|DPW|HIGHWAY (DEPT|DEPARTMENT|DISTRICT)|"
                   r"ROADS?|WATER|SEWER|UTILITY|UTILITIES|PARKS?|HOSPITALS?|HEALTH|MEDICAL CENTER|CLINIC|CHURCH|LIBRARY|AIRPORT|HOUSING|FORESTRY|SANITATION|ELECTRIC|IRRIGATION|DOT)\b")
VOL = re.compile(r"\b(FIRE (DEPT|DEPARTMENT|DISTRICT|PROTECTION|CO|COMPANY|RESCUE)|VOLUNTEER FIRE|AMBULANCE|RESCUE SQUAD|EMERGENCY MEDICAL)\b")
SPLIT = (0.6, 1.0, 3.0, 5.0, 30.0, 45.0)      # MHz between a repeater's output and its input
MODES = "apmnd"                              # analog, P25, DMR, NXDN, other digital


def category(name, attn="", mail=""):
    for s in (name.upper(), attn.upper(), re.sub(r"[^A-Z]+", " ", mail.split("@")[0].upper())):
        p, f, e = POLICE.search(s), FIRE.search(s), EMS.search(s)
        if p and (f or e): return "dispatch"
        if p: return "police"
        if f: return "fire"
        if e: return "ems"
        if OTHER.search(s): return "other"
    return "local"


def mode(em):
    """What an FCC emission designator (11K2F3E, 8K10F1E, 7K60FXE...) means for a listener; "" for data only."""
    m = re.match(r"^(\d+)([HKM])(\d*)([A-Z])([0-9A-Z])([A-Z])", em)
    if not m: return ""
    bw = float(f"{m[1]}.{m[3] or 0}") * {"H": .001, "K": 1, "M": 1000}[m[2]]
    if m[6] not in "EW": return ""
    if m[5] in "38" and m[6] == "E": return "a"
    if m[5] == "3": return "a"
    if bw <= 4.2 or 8.2 < bw < 8.4: return "n"             # NXDN: 4K00 and 8K30, which is inside P25's range
    if 8.0 <= bw <= 10.2: return "p"
    if 7.0 <= bw < 8.0: return "m"
    return "d"


def nice(name):
    """SPRINGFIELD, TOWN OF -> Town of Springfield"""
    n = re.sub(r"\s+", " ", name.strip().strip(",."))
    m = re.match(r"^(.*?),\s*((?:CITY|TOWN|COUNTY|VILLAGE|BOROUGH|STATE|COMMONWEALTH|TOWNSHIP|PARISH|UNIVERSITY)(?: (?:AND|&) (?:COUNTY|TOWN|CITY))?)(?: OF)?$", n, re.I)
    if m: n = f"{m[2]} OF {m[1]}" if n.upper() == n else f"{m[2]} of {m[1]}"
    m = re.match(r"^(.*?),\s*((?:CITY|TOWN|COUNTY|VILLAGE|BOROUGH|TOWNSHIP) OF) ([^,]+)$", n, re.I)      # SPRINGFIELD, TOWN OF POLICE DEPARTMENT
    if m: n = f"{m[2]} {m[1]} {m[3]}"
    if n.upper() == n or n.lower() == n:
        n = " ".join(w if re.search(r"\d", w) else w.lower() if w.lower() in ("of", "and", "the", "for", "in") and i else
                     w.upper() if w.upper() in ("EMS", "PD", "FD", "FPD", "ESD", "DPW", "ISD", "USA", "US", "II", "III") else
                     "-".join(x[:1].upper() + x[1:].lower() for x in w.split("-")) for i, w in enumerate(n.split()))
        n = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m[1].upper(), n)
    return n[:80]


def rows(z, name):
    with z.open(name) as f:
        for line in io.TextIOWrapper(f, "latin-1", newline="\n"):
            yield line.rstrip("\r\n").split("|")


def year(s):
    m = re.match(r"\d\d/\d\d/(\d{4})", s or ""); return int(m[1]) if m else 0


def dms(d, m, s, h):
    try: v = float(d) + float(m or 0) / 60 + float(s or 0) / 3600
    except ValueError: return None
    return -v if h in ("S", "W") else v


def parse(z, today=None, log=lambda *_: None):
    now = (today or datetime.date.today()).year
    lic = {}                                                   # id -> [call, lapsed year or 0, trunked, business?]
    for a in rows(z, "HD.dat"):
        if len(a) < 10: continue
        svc, st = a[6], a[5]
        if svc not in CONV and svc not in TRUNK and svc != "IG": continue
        if st == "A": lapsed = 0
        elif st == "E" and svc != "IG" and year(a[8]) >= now - LAPSED_YEARS: lapsed = year(a[8])
        else: continue
        lic[a[1]] = [a[4], lapsed, svc in TRUNK, svc == "IG"]
    log("licences", len(lic))
    who = {}                                                   # id -> (name, state, category)
    for a in rows(z, "EN.dat"):
        if len(a) < 21 or a[5] != "L" or a[1] not in lic: continue
        name = a[7].strip()
        if not name or (len(a) > 23 and a[23] == "I"): continue  # an individual: not ours to list
        if lic[a[1]][3] and not VOL.search(name.upper()): continue
        who[a[1]] = (nice(name), a[17], category(name, a[20], a[14]))
    lic = {k: v for k, v in lic.items() if k in who}
    log("agency licences", len(lic))
    loc = collections.defaultdict(dict); towns = collections.defaultdict(list)
    for a in rows(z, "LO.dat"):
        if len(a) < 27 or a[1] not in lic: continue
        la, lo = dms(*a[19:23]), dms(*a[23:27])
        if la is None or lo is None or not la: continue
        loc[a[1]][a[8]] = (round(la, 3), round(lo, 3), a[12].strip().title())
        if a[12] and a[14]: towns[(a[12].strip().title(), a[14])].append((la, lo))
    em = collections.defaultdict(set)
    for a in rows(z, "EM.dat"):
        if len(a) > 9 and a[1] in lic:
            m = mode(a[9])
            if m: em[(a[1], a[7])].add(m)
    log("emissions", len(em))
    base, mob = {}, {}                                         # (id, MHz) -> locations
    for a in rows(z, "FR.dat"):
        if len(a) < 11 or a[1] not in lic: continue
        try: f = round(float(a[10]), 5)
        except ValueError: continue
        if not 25 <= f <= 1000 or not em.get((a[1], a[10])): continue
        (base if a[8].startswith("FB") else mob).setdefault((a[1], f), [set(), a[10]])[0].add(a[6])
    out = {}                                                   # (agency, state, MHz, category) -> channel
    bases = collections.defaultdict(set)
    for i, f in base: bases[i].add(f)
    for src, kind in ((base, "b"), (mob, "m")):
        for (i, f), (L, raw) in src.items():
            if kind == "m":
                if (i, f) in base or any(abs(abs(f - b) - s) < 1e-4 for b in bases[i] for s in SPLIT): continue
            sites = {loc[i][n] for n in L if n in loc[i]} or set(list(loc[i].values())[:1])
            if not sites: continue
            n, st, cat = who[i]; k = (n, st, f, cat)
            c = out.setdefault(k, dict(kind=kind, call=lic[i][0], lapsed=lic[i][1], trunk=lic[i][2], modes=set(), sites=set()))
            if kind == "b": c["kind"] = "b"
            if c["lapsed"] and not lic[i][1]: c["lapsed"], c["call"] = 0, lic[i][0]          # a current licence wins
            c["modes"] |= em[(i, raw)]; c["sites"] |= sites
    med = lambda v: sorted(v)[len(v) // 2]
    return out, {k: (round(med([p[0] for p in v]), 3), round(med([p[1] for p in v]), 3)) for k, v in towns.items()}


def write(path, chans, towns, zips, src_date):
    db = sqlite3.connect(path)
    db.executescript("""PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA page_size=4096;
      CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);
      CREATE TABLE agency (id INTEGER PRIMARY KEY, name TEXT, state TEXT);
      CREATE TABLE chan (id INTEGER PRIMARY KEY, agency INTEGER, mhz REAL, cat TEXT, kind TEXT, modes TEXT, trunk INTEGER, lapsed INTEGER, call TEXT);
      CREATE TABLE site (lat REAL, lon REAL, chan INTEGER, town TEXT);
      CREATE TABLE place (name TEXT, state TEXT, lat REAL, lon REAL);
      CREATE TABLE zip (zip TEXT PRIMARY KEY, lat REAL, lon REAL) WITHOUT ROWID;""")
    ag = {}
    for n, st, *_ in sorted(chans): ag.setdefault((n, st), len(ag) + 1)
    db.executemany("INSERT INTO agency VALUES (?,?,?)", [(i, n, s) for (n, s), i in ag.items()])
    S = []
    for j, (k, c) in enumerate(sorted(chans.items()), 1):
        db.execute("INSERT INTO chan VALUES (?,?,?,?,?,?,?,?,?)", (j, ag[k[:2]], k[2], k[3], c["kind"],
                   "".join(m for m in MODES if m in c["modes"]), int(c["trunk"]), c["lapsed"], c["call"]))
        S += [(la, lo, j, t) for la, lo, t in c["sites"]]
    db.executemany("INSERT INTO site VALUES (?,?,?,?)", sorted(S))
    db.executemany("INSERT INTO place VALUES (?,?,?,?)", sorted((n, s, a, o) for (n, s), (a, o) in towns.items()))
    db.executemany("INSERT OR IGNORE INTO zip VALUES (?,?,?)", zips)
    db.executemany("INSERT INTO info VALUES (?,?)", [("format", "1"), ("country", "US"), ("source", "FCC ULS (public domain); ZIP centres: US Census Bureau"),
                                                     ("source_date", src_date), ("channels", str(len(chans))), ("agencies", str(len(ag)))])
    db.executescript("CREATE INDEX site_lat ON site(lat); CREATE INDEX place_name ON place(name COLLATE NOCASE);")
    db.commit(); db.execute("VACUUM"); db.close()
    return len(ag), len(S)


def fetch(url, path):
    with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f: shutil.copyfileobj(r, f, 1 << 20)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--out", required=True); a.add_argument("--zip"); a.add_argument("--zcta"); a = a.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if not a.zip: a.zip = os.path.join(tmp, "l.zip"); fetch(FCC, a.zip)
        if not a.zcta: a.zcta = os.path.join(tmp, "z.zip"); fetch(ZCTA, a.zcta)
        with zipfile.ZipFile(a.zcta) as z:
            L = z.read(z.namelist()[0]).decode("utf-8-sig").splitlines(); h = [x.strip() for x in re.split(r"[\t|]", L[0])]
            zips = [(r[0].strip(), round(float(r[h.index("INTPTLAT")]), 3), round(float(r[h.index("INTPTLONG")]), 3))
                    for r in (re.split(r"[\t|]", l) for l in L[1:] if l.strip())]
        with zipfile.ZipFile(a.zip) as z:
            date = "%04d-%02d-%02d" % z.getinfo("HD.dat").date_time[:3]
            chans, towns = parse(z, log=lambda *x: print(*x, flush=True))
        if len(chans) < 50000: sys.exit(f"only {len(chans)} channels: the FCC file looks incomplete, not writing")
        p = os.path.join(tmp, "c.db"); n, s = write(p, chans, towns, zips, date)
        with open(p, "rb") as f, open(a.out, "wb") as raw, gzip.GzipFile("", "wb", 9, raw, mtime=0) as g: shutil.copyfileobj(f, g, 1 << 20)
        print(f"{len(chans)} channels, {n} agencies, {s} sites, {len(towns)} towns, {len(zips)} ZIPs; {os.path.getsize(p)/1e6:.1f} MB, {os.path.getsize(a.out)/1e6:.1f} MB packed")


if __name__ == "__main__": main()
