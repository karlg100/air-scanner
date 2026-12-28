"""APRS: amateur packet radio on 144.39 MHz (North America), AX.25 frames as 1200 baud Bell 202 tones on FM.

Stations, cars, digipeaters and weather stations send their position and readings to everyone. The format is the APRS
Protocol Reference 1.0.1. Amateur radio isn't encrypted and every packet carries its sender's call sign."""
import re
from . import dsp

CHANNELS = {"NA": 144.39, "EU": 144.8}
RANGES = [(144.38, 144.40), (144.79, 144.81)]
MARK, SPACE, BAUD, BW = 1200.0, 2200.0, 1200.0, 15e3
MICE = {**{chr(48 + i): (i, 0) for i in range(10)}, **{chr(65 + i): (i, 1) for i in range(10)}, **{chr(80 + i): (i, 1) for i in range(10)}, "K": (0, 1), "L": (0, 0), "Z": (0, 1)}
SYMBOLS = {"/>": "car", "/k": "truck", "/_": "weather station", "/-": "house", "/#": "digipeater", "/&": "gateway", "/[": "person", "/b": "bicycle", "/<": "motorcycle",
           "/^": "aircraft", "/'": "small aircraft", "/O": "balloon", "/s": "boat", "/Y": "sailboat", "/u": "lorry", "/j": "jeep", "/v": "van", "/r": "repeater", "\\_": "weather station"}


def channel_audio(C, df):
    y, fs = C.channel(df, BW, 25e3)
    return dsp.discriminate(y, fs), fs


def decode(x, fs, fc_mhz, channels=None):
    """Packets on the APRS channels inside this capture, or on `channels` (MHz)."""
    want = channels or [f for f in CHANNELS.values() if abs(f - fc_mhz) * 1e6 < fs / 2 - BW]
    if not want: return []
    C = dsp.Channeliser(x, fs); out = []
    for f in want:
        d, fo = channel_audio(C, (f - fc_mhz) * 1e6); got = []
        # the tones arrive at different strengths, depending on the sender's pre-emphasis: try both ways
        for g in (1.0, 0.45, 2.2):
            soft = dsp.afsk_soft(d, fo, MARK, SPACE, BAUD, g)
            for bits, t0 in dsp.slices(soft, fo, BAUD):
                for i, b in dsp.hdlc(bits, 16, 330): got.append((i / BAUD + t0, b, (i / BAUD + t0, b)))
        for t, b in dsp.unique(got, 0.3):
            p = packet(b)
            if p: out.append(dict(p, freq=f, t=round(t, 3)))
    return out


def _call(b):
    c = "".join(chr(v >> 1) for v in b[:6]).strip(); ssid = b[6] >> 1 & 15
    return c + (f"-{ssid}" if ssid else "") if re.fullmatch(r"[A-Z0-9]+", c) else None


def packet(b):
    """An AX.25 frame -> what it says, or None if it isn't a UI frame."""
    n = next((i for i in range(6, min(len(b), 70), 7) if b[i] & 1), None)              # last address byte has its low bit set
    if n is None or (n + 1) % 7 or n < 13 or len(b) < n + 3 or b[n + 1] & 0xEF != 0x03: return None
    A = [b[i:i + 7] for i in range(0, n + 1, 7)]; dest, src = _call(A[0]), _call(A[1])
    if not src or dest is None: return None
    via = [_call(a) + ("*" if a[6] & 0x80 else "") for a in A[2:] if _call(a)]
    info = b[n + 3:].decode("latin-1")
    out = dict(model="APRS", id=src, to=dest, via=via, text=_clean(info))
    try: out.update(parse(info, dest))
    except (ValueError, IndexError, KeyError): pass
    out["summary"] = _summary(out)
    return out


def _clean(s):
    return "".join(c if " " <= c <= "~" or c >= "\xa0" else " " for c in s).strip()


def _latlon(s):
    """DDMM.hhN/DDDMM.hhW$ -> (lat, lon, symbol)"""
    m = re.match(r"(\d\d)([\d ]{2}\.[\d ]{2})([NSns])(.)(\d{3})([\d ]{2}\.[\d ]{2})([EWew])(.)", s)
    if not m: return None
    lat = int(m[1]) + float(m[2].replace(" ", "5")) / 60; lon = int(m[5]) + float(m[6].replace(" ", "5")) / 60
    if lat > 90 or lon > 180: return None
    return round(-lat if m[3] in "Ss" else lat, 5), round(-lon if m[7] in "Ww" else lon, 5), m[4] + m[8]


def _compressed(s):
    if len(s) < 13 or not all("!" <= c <= "{" for c in s[1:9]): return None
    v = lambda t: sum((ord(c) - 33) * 91 ** (3 - i) for i, c in enumerate(t))
    return round(90 - v(s[1:5]) / 380926, 5), round(-180 + v(s[5:9]) / 190463, 5), s[0] + s[9]


def _position(s):
    """A position and what follows it -> fields."""
    p = _latlon(s); n = 19
    if not p:
        p = _compressed(s); n = 13
        if not p: return {}
    out = dict(lat=p[0], lon=p[1], symbol=SYMBOLS.get(p[2], p[2])); rest = s[n:]
    if p[2][1] == "_": out.update(weather(rest)); return out
    m = re.match(r"(\d{3})/(\d{3})", rest)
    if m:
        if int(m[2]): out.update(course=int(m[1]) % 360, speed_km_h=round(int(m[2]) * 1.852, 1))
        rest = rest[7:]
    m = re.search(r"/A=(-?\d{5,6})", rest)
    if m: out["altitude_m"] = round(int(m[1]) * 0.3048); rest = rest.replace(m[0], "")
    if _clean(rest): out["comment"] = _clean(rest)
    return out


def weather(s):
    out = {}; m = re.match(r"(\d{3}|\.{3})/(\d{3}|\.{3})", s)
    if m:
        if m[1].isdigit(): out["wind_dir_deg"] = int(m[1])
        if m[2].isdigit(): out["wind_avg_km_h"] = round(int(m[2]) * 1.609, 1)
        s = s[7:]
    for k, name, f in (("g", "wind_max_km_h", lambda v: round(v * 1.609, 1)), ("t", "temperature_C", lambda v: round((v - 32) / 1.8, 1)), ("h", "humidity", lambda v: v or 100),
                       ("b", "pressure_hPa", lambda v: v / 10), ("r", "rain_1h_mm", lambda v: round(v * 0.254, 1)), ("p", "rain_24h_mm", lambda v: round(v * 0.254, 1))):
        m = re.search(k + (r"(\d{5})" if k == "b" else r"(\d\d)" if k == "h" else r"(-\d\d|\d{3})"), s)
        if m: out[name] = f(int(m[1]))
    return out


def _mice(info, dest):
    """Mic-E: the latitude is in the destination address, the rest in seven bytes."""
    D = dest.split("-")[0]
    if len(D) != 6: return {}
    v = [MICE[c] for c in D]; blank = lambda i: 5 if D[i] in "KLZ" else v[i][0]
    lat = blank(0) * 10 + v[1][0] + (blank(2) * 10 + blank(3) + (blank(4) * 10 + blank(5)) / 100) / 60
    c = [ord(ch) - 28 for ch in info[1:7]]
    lon = c[0] + (100 if D[4] >= "P" else 0)
    if 180 <= lon <= 189: lon -= 80
    elif 190 <= lon <= 199: lon -= 190
    m = c[1] - 60 if c[1] >= 60 else c[1]
    lon += (m + c[2] / 100) / 60
    sp = c[3] * 10 + c[4] // 10; co = (c[4] % 10) * 100 + c[5]
    sp = sp - 800 if sp >= 800 else sp; co = co - 400 if co >= 400 else co
    if lat > 90 or lon > 180: return {}
    out = dict(lat=round(lat if D[3] >= "P" else -lat, 5), lon=round(-lon if D[5] >= "P" else lon, 5), symbol=SYMBOLS.get(info[8] + info[7], info[8] + info[7]))
    if sp: out.update(speed_km_h=round(sp * 1.852, 1), course=co % 360)
    rest = info[9:]; m = re.search(r"([!-{]{3})\}", rest[:6])
    if m:
        out["altitude_m"] = sum((ord(ch) - 33) * 91 ** (2 - i) for i, ch in enumerate(m[1])) - 10000; rest = rest.replace(m[0], "", 1)
    c = _clean(rest).lstrip("`>]'").strip()
    if c: out["comment"] = c
    return out


def parse(info, dest):
    k = info[:1]
    if k in "!=": return dict(type="position", **_position(info[1:]))
    if k in "/@": return dict(type="position", **_position(info[8:]))
    if k in "`'": return dict(type="position", **_mice(info, dest))
    if k == ":" and info[10:11] == ":":
        to = info[1:10].strip()
        if re.match(r"(PARM|UNIT|EQNS|BITS)\.", info[11:]): return dict(type="telemetry definition")
        return dict(type="bulletin" if to.startswith("BLN") else "message", addressee=to, message=_clean(info[11:]))
    if k == ">": return dict(type="status", comment=_clean(re.sub(r"^\d{6}z", "", info[1:])))
    if k == ";" and len(info) > 18: return dict(type="object", object=info[1:10].strip(), **_position(info[18:]))
    if k == ")":
        m = re.match(r"\)([^!_]{3,9})[!_](.*)", info, re.S)
        return dict(type="object", object=m[1].strip(), **_position(m[2])) if m else {}
    if k == "_": return dict(type="weather", **weather(re.sub(r"c(...)s(...)", r"\1/\2", info[9:])))
    if k == "T": return dict(type="telemetry")
    if k == "}": return dict(type="relayed from the internet")
    return dict(type="other")


def _summary(p):
    out = [p.get("object") and f"object {p['object']}", p.get("symbol") if len(p.get("symbol") or "") > 2 else None]
    if "lat" in p: out.append(f"at {p['lat']:.4f}, {p['lon']:.4f}")
    if p.get("speed_km_h"): out.append(f"{p['speed_km_h']:.0f} km/h")
    if "temperature_C" in p: out.append(f"{p['temperature_C']:.1f} °C")
    if p.get("addressee"): out.append(f"to {p['addressee']}: {p['message']}")
    if p.get("comment"): out.append(p["comment"])
    return ", ".join(o for o in out if o)[:160] or p["text"][:120]
