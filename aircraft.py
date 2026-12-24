"""Aircraft from their transponder messages: modes.py reads single messages, this puts them together.

Tracker keeps what each address has said: positions need an even and an odd message, and a reply that carries no checksum of
its own only counts for an address heard before. registration(), country() and airline() turn an address or a callsign into
something readable, from how the numbers are handed out: no lookup service, nothing leaves the scanner.
"""
import json, math
import modes

FORGET_S = 900                    # an address not heard for this long starts afresh
CPR_PAIR_S = 10                   # an even and an odd position may be this far apart
MAX_KT = 1500                     # faster than this between two positions: one of them is wrong
NM = 3440.065

# ---- what an address says ----
_L = "ABCDEFGHJKLMNPQRSTUVWXYZ"    # US registrations have no I or O


def _suffix(n):
    """The letters after a US registration's digits: 0 -> "", 1 -> A, 2 -> AA, 3 -> AB ..."""
    if n == 0: return ""
    a, b = divmod(n - 1, 25)
    return _L[a] + (_L[b - 1] if b else "")


def registration(icao):
    """The tail number, for the countries that build it into the address: the US and Canada. Otherwise None."""
    try: v = int(icao, 16)
    except ValueError: return None
    if 0xA00001 <= v <= 0xADF7C7:
        n, out = v - 0xA00001, "N"
        d, n = divmod(n, 101711); out += str(d + 1)
        for size in (10111, 951, 35):
            if n < 601: return out + _suffix(n)
            d, n = divmod(n - 601, size); out += str(d)
        if n == 0: return out
        return out + (_L[n - 1] if n <= 24 else str(n - 25))
    if 0xC00001 <= v <= 0xC0CDF8:
        n = v - 0xC00001; a, n = divmod(n, 26 ** 3); b, n = divmod(n, 676); c, d = divmod(n, 26)
        return f"C-{'FG'[a]}{chr(65 + b)}{chr(65 + c)}{chr(65 + d)}" if a < 2 else None
    return None


_BLOCKS = [(int(a, 16), int(b, 16), c) for a, b, c in (x.split(" ", 2) for x in """
008000 00FFFF South Africa|010000 017FFF Egypt|018000 01FFFF Libya|020000 027FFF Morocco|028000 02FFFF Tunisia|040000 040FFF Ethiopia
04C000 04CFFF Kenya|064000 064FFF Nigeria|06A000 06AFFF Qatar|0A0000 0A7FFF Algeria|0A8000 0A8FFF Bahamas|0AC000 0ACFFF Colombia
0AE000 0AEFFF Costa Rica|0B0000 0B0FFF Cuba|0B2000 0B2FFF El Salvador|0B4000 0B4FFF Guatemala|0BA000 0BAFFF Honduras|0BE000 0BEFFF Jamaica
0C0000 0C0FFF Nicaragua|0C2000 0C2FFF Panama|0C4000 0C4FFF Dominican Republic|0C6000 0C6FFF Trinidad and Tobago|0D0000 0D7FFF Mexico
0D8000 0DFFFF Venezuela|100000 1FFFFF Russia|300000 33FFFF Italy|340000 37FFFF Spain|380000 3BFFFF France|3C0000 3FFFFF Germany
400000 43FFFF United Kingdom|440000 447FFF Austria|448000 44FFFF Belgium|450000 457FFF Bulgaria|458000 45FFFF Denmark|460000 467FFF Finland
468000 46FFFF Greece|470000 477FFF Hungary|478000 47FFFF Norway|480000 487FFF Netherlands|488000 48FFFF Poland|490000 497FFF Portugal
498000 49FFFF Czechia|4A0000 4A7FFF Romania|4A8000 4AFFFF Sweden|4B0000 4B7FFF Switzerland|4B8000 4BFFFF Turkey|4C0000 4C7FFF Serbia
4CA000 4CAFFF Ireland|4CC000 4CCFFF Iceland|4D0000 4D03FF Luxembourg|4D2000 4D23FF Malta|501C00 501FFF Croatia|502C00 502FFF Latvia
503C00 503FFF Lithuania|505C00 505FFF Slovakia|506C00 506FFF Slovenia|508000 50FFFF Ukraine|511000 5113FF Estonia|700000 700FFF Afghanistan
710000 717FFF Saudi Arabia|718000 71FFFF South Korea|728000 72FFFF Iraq|730000 737FFF Iran|738000 73FFFF Israel|740000 747FFF Jordan
748000 74FFFF Lebanon|750000 757FFF Malaysia|758000 75FFFF Philippines|760000 767FFF Pakistan|768000 76FFFF Singapore|770000 777FFF Sri Lanka
780000 7BFFFF China|7C0000 7FFFFF Australia|800000 83FFFF India|840000 87FFFF Japan|880000 887FFF Thailand|888000 88FFFF Vietnam
894000 894FFF Bahrain|896000 896FFF United Arab Emirates|899000 8993FF Taiwan|8A0000 8A7FFF Indonesia|A00000 AFFFFF United States|C00000 C3FFFF Canada
C80000 C87FFF New Zealand|C88000 C88FFF Fiji|E00000 E3FFFF Argentina|E40000 E7FFFF Brazil|E80000 E80FFF Chile|E84000 E84FFF Ecuador
E8C000 E8CFFF Peru|E90000 E90FFF Uruguay""".strip().replace("\n", "|").split("|"))]

AIRLINES = dict(x.split(" ", 1) for x in """AAL American|AAY Allegiant|ACA Air Canada|AFR Air France|AIC Air India|AMX Aeromexico|ANA All Nippon|ANZ Air New Zealand
ASA Alaska|ASH Mesa|ATN Air Transport International|AUA Austrian|AVA Avianca|BAW British Airways|CAL China Airlines|CCA Air China|CES China Eastern|CKS Kalitta Air
CLX Cargolux|CMP Copa|CPA Cathay Pacific|CSN China Southern|DAL Delta|DLH Lufthansa|EDV Endeavor|EIN Aer Lingus|EJA NetJets|EJM Executive Jet Management|ELY El Al
ENY Envoy|ETD Etihad|ETH Ethiopian|EVA EVA Air|EZY easyJet|FDX FedEx|FFT Frontier|FIN Finnair|GEC Lufthansa Cargo|GTI Atlas Air|HAL Hawaiian|IBE Iberia|ICE Icelandair
JAL Japan Airlines|JBU JetBlue|JIA PSA Airlines|KAL Korean Air|KLM KLM|LAN LATAM|LOT LOT Polish|LXJ Flexjet|MXY Breeze|NKS Spirit|PDT Piedmont|POE Porter|QFA Qantas
QTR Qatar|QXE Horizon|ROU Air Canada Rouge|RPA Republic|RYR Ryanair|SAS SAS|SCX Sun Country|SIA Singapore|SKW SkyWest|SWA Southwest|SWR Swiss|TAP TAP Portugal
THY Turkish|TSC Air Transat|UAE Emirates|UAL United|UPS UPS|VIR Virgin Atlantic|VOI Volaris|WJA WestJet|WUP Wheels Up|JZA Jazz|XOJ XO|KAP Cape Air|GJS GoJet|CJT Cargojet
ABX ABX Air|RCH US Air Force (Reach)|CNV US Navy (Convoy)""".replace("\n", "|").split("|"))


def country(icao):
    try: v = int(icao, 16)
    except ValueError: return None
    if 0xADF7C8 <= v <= 0xAFFFFF: return "United States (military)"
    return next((c for a, b, c in _BLOCKS if a <= v <= b), None)


def airline(callsign):
    """Whose flight it is, when the callsign is an airline's code and a flight number."""
    cs = callsign or ""
    return AIRLINES.get(cs[:3]) if len(cs) > 3 and cs[3].isdigit() else None


# ---- distances ----
def distance_nm(a, b):
    p, q = math.radians(a[0]), math.radians(b[0]); d = math.radians(b[1] - a[1])
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(d / 2) ** 2
    return 2 * NM * math.asin(min(1.0, math.sqrt(h)))


def home(meta):
    """Where the scanner is: the position set for satellite passes, else the place picked for Police & Fire. (lat, lon) or None."""
    for k in ("station", "chan_loc"):
        try: p = json.loads(meta.get(k) or "null") or {}
        except ValueError: continue
        if p.get("lat") is not None and p.get("lon") is not None: return float(p["lat"]), float(p["lon"])
    return None


# ---- what each aircraft has said ----
KEEP = ("callsign", "category", "altitude_ft", "altitude_gnss_ft", "speed_kt", "airspeed_kt", "track", "heading", "climb_fpm", "squawk", "emergency",
        "on_ground", "selected_altitude_ft", "via")
FRESH_S = 60                      # a number older than this isn't repeated as the current one


class Tracker:
    def __init__(self):
        self.ac = {}              # address -> dict(first, last, n, v {field: (value, ts)}, cpr {odd: (lat17, lon17, ts, ground)}, pos, ...)

    def known(self):
        """Addresses to accept checksum-less replies for: those whose own checksum was right not long ago."""
        return {int(a, 16) for a, e in self.ac.items() if a[0] != "~" and e["proved"]}

    def add(self, msg, ts, level=None, snr=None):
        """Take in one message (bytes, parity checked). Returns the address, or None if it says nothing usable."""
        p = modes.parse(msg); a = p.get("icao")
        if not a: return None
        e = self.ac.get(a); proof = p["df"] in (11, 17, 18)
        if e is None:
            if not proof: return None
            e = self.ac[a] = dict(first=ts, last=ts, n=0, v={}, cpr={}, pos=None, hint=None, maybe={}, proved=False, level=None, snr=None)
        e["last"] = ts; e["n"] += 1; e["proved"] = e["proved"] or proof; e["freq"] = modes.FREQ
        if level is not None: e["level"] = max(level, e["level"]) if e["level"] is not None else level
        if snr is not None: e["snr"] = max(snr, e["snr"]) if e["snr"] is not None else snr
        for k in KEEP:
            if k not in p: continue
            if not proof and not self._agrees(e, k, p[k], ts): continue
            e["v"][k] = (p[k], ts)
        if "cpr" in p: self._place(e, p["cpr"], p["on_ground"], ts)
        return a

    def say(self, p, ts, level=None, freq=modes.FREQ):
        """Take in what an aircraft said elsewhere (uat.parse): proved, and with a whole position in `pos`."""
        a = p.get("icao")
        if not a: return None
        e = self.ac.setdefault(a, dict(first=ts, last=ts, n=0, v={}, cpr={}, pos=None, hint=None, maybe={}, proved=True, level=None, snr=None))
        e["last"] = ts; e["n"] += 1; e["freq"] = freq
        if level is not None: e["level"] = max(level, e["level"]) if e["level"] is not None else level
        for k in KEEP:
            if k in p: e["v"][k] = (p[k], ts)
        if p.get("pos"): e["pos"] = (*p["pos"], ts); e["hint"] = None
        return a

    def _agrees(self, e, k, val, ts):
        """A field from a reply without its own checksum counts once it's said twice, or fits what is known: noise can look like one."""
        old = e["v"].get(k)
        near = (lambda a, b: abs(a - b) <= 1000) if k == "altitude_ft" else (lambda a, b: a == b)
        if old and ts - old[1] < FRESH_S and near(old[0], val): return True
        m = e["maybe"].get(k); e["maybe"][k] = (val, ts)
        return bool(m and ts - m[1] < FRESH_S and near(m[0], val))

    def _place(self, e, cpr, ground, ts):
        odd, y, x = cpr; e["cpr"][odd] = (y, x, ts, ground); o = e["cpr"].get(1 - odd); got = None
        last = e["pos"]
        if last and ts - last[2] < 120: got = modes.cpr_local(odd, y, x, last[:2], ground)
        elif o and ts - o[2] <= CPR_PAIR_S and o[3] == ground:
            ref = last[:2] if last else self.home
            got = modes.cpr_global((y, x) if not odd else o[:2], (y, x) if odd else o[:2], odd, ground, ref)
        if got is None: return
        reach = lambda q: distance_nm(q, got) <= 1.0 + MAX_KT * max(ts - q[2], 0) / 3600
        if last and ts - last[2] < 120 and not reach(last):
            e["pos"] = None; e["hint"] = None; return                    # the two don't fit: start again from a fresh pair
        if last is None or ts - last[2] >= 120:                          # a first position counts when a second pair says the same
            h = e["hint"]; e["hint"] = (*got, ts)
            if not (h and ts - h[2] < 30 and reach(h)): return
        e["pos"] = (*got, ts)

    home = None                   # (lat, lon) of the scanner, when it's set: places aircraft on the ground

    def forget(self, now):
        for a in [a for a, e in self.ac.items() if now - e["last"] > FORGET_S]: del self.ac[a]

    def report(self, since, least=2):
        """What to store for every aircraft heard since `since`, in decoded.store's form. `least`: messages needed."""
        return [item(a, e) for a, e in self.ac.items() if e["last"] >= since and e["n"] >= least]


def item(a, e):
    now = e["last"]; v = {k: x for k, (x, t) in e["v"].items() if now - t <= (FORGET_S if k in ("callsign", "category", "squawk", "via") else FRESH_S)}
    if v.get("emergency") == "": v.pop("emergency")
    alert = v.get("emergency") or modes.SQUAWK_ALERT.get(v.get("squawk"))
    if alert: v["emergency"] = alert
    reg, land, line = registration(a), country(a), airline(v.get("callsign"))
    d = dict(ts=now, freq_mhz=e.get("freq", modes.FREQ), kind="aircraft", model="Aircraft", id=a, title=v.get("callsign") or reg or a, line=brief(v),
             rssi=e["level"], snr=e["snr"], data=dict(v, messages=e["n"], **{k: x for k, x in (("registration", reg), ("country", land), ("airline", line)) if x}))
    f = {}
    if alert: f["Emergency"] = alert
    if v.get("callsign"): f["Callsign"] = v["callsign"]
    if line: f["Airline"] = line
    if reg: f["Registration"] = reg
    if land: f["Registered in"] = land
    if v.get("category"): f["Type"] = v["category"]
    if v.get("on_ground"): f["Altitude"] = "on the ground"
    elif "altitude_ft" in v: f["Altitude"] = f"{v['altitude_ft']:,} ft"
    elif "altitude_gnss_ft" in v: f["Altitude"] = f"{v['altitude_gnss_ft']:,} ft (GPS)"
    if "climb_fpm" in v and not v.get("on_ground"): f["Climb"] = climb(v["climb_fpm"])
    if "speed_kt" in v: f["Ground speed"] = f"{v['speed_kt']:.0f} kt"
    if "airspeed_kt" in v: f["Airspeed"] = f"{v['airspeed_kt']} kt"
    if "track" in v: f["Track"] = f"{v['track']:.0f}°"
    elif "heading" in v: f["Heading"] = f"{v['heading']:.0f}°"
    if "selected_altitude_ft" in v: f["Autopilot altitude"] = f"{v['selected_altitude_ft']:,} ft"
    if "squawk" in v: f["Squawk"] = v["squawk"]
    if e["pos"] and now - e["pos"][2] <= FRESH_S:
        d.update(lat=round(e["pos"][0], 5), lon=round(e["pos"][1], 5)); f["Position"] = f"{d['lat']:.4f}, {d['lon']:.4f}"
    f["Address"] = a
    if v.get("via"): f["Heard through"] = f"a ground station ({v['via']})"
    f["Messages"] = e["n"]
    d["fields"] = f
    return d


def climb(fpm):
    return "level" if abs(fpm) < 200 else f"{'climbing' if fpm > 0 else 'descending'} {abs(fpm):,} ft/min"


def brief(v):
    """One line: 35,000 ft, 451 kt, heading 270."""
    out = []
    if v.get("emergency"): out.append(v["emergency"].upper())
    if v.get("on_ground"): out.append("on the ground")
    elif "altitude_ft" in v:
        c = v.get("climb_fpm") or 0
        out.append(f"{v['altitude_ft']:,} ft" + (" climbing" if c >= 300 else " descending" if c <= -300 else ""))
    if "speed_kt" in v: out.append(f"{v['speed_kt']:.0f} kt")
    if "track" in v: out.append(f"heading {v['track']:.0f}°")
    return ", ".join(out) or "heard, no details yet"
