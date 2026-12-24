"""AIS: ships, coast stations and buoys on 161.975 and 162.025 MHz. GMSK at 9600 baud, HDLC frames (ITU-R M.1371)."""
from . import dsp

CHANNELS = (161.975, 162.025)
RANGES = [(161.96, 162.04)]
BAUD, BW = 9600.0, 20e3
STATUS = ("under way", "at anchor", "not under command", "restricted manoeuvrability", "constrained by draught", "moored", "aground", "fishing", "sailing")
TYPES = {3: "special craft", 4: "high-speed craft", 6: "passenger ship", 7: "cargo ship", 8: "tanker", 9: "other"}
KINDS = {30: "fishing boat", 31: "towing", 32: "towing", 33: "dredger", 35: "military", 36: "sailing boat", 37: "pleasure craft", 50: "pilot boat", 51: "search and rescue",
         52: "tug", 53: "port tender", 55: "law enforcement", 58: "medical transport"}


def decode(x, fs, fc_mhz):
    want = [f for f in CHANNELS if abs(f - fc_mhz) * 1e6 < fs / 2 - BW / 2]
    if not want: return []
    C = dsp.Channeliser(x, fs); out = []
    for f in want:
        y, fo = C.channel((f - fc_mhz) * 1e6, BW, 48e3); got = []
        for a, b in dsp.bursts(y, fo, 0.018):
            a = max(0, a - int(0.001 * fo)); soft = dsp.fsk_soft(y, fo, BAUD * 1.3, a, b + int(0.001 * fo))
            for bits, t0 in dsp.slices(soft, fo, BAUD):
                for i, fr in dsp.hdlc(bits, 10, 140): got.append((a / fo + i / BAUD + t0, fr, (a / fo + i / BAUD + t0, fr)))
        for t, fr in dsp.unique(got):
            m = message(fr)
            if m: out.append(dict(m, freq=f, t=round(t, 3)))
    return out


class Bits:
    def __init__(self, b): self.s = "".join(format(v, "08b") for v in b)
    def __len__(self): return len(self.s)
    def u(self, a, n): return int(self.s[a:a + n].ljust(n, "0"), 2)
    def i(self, a, n):
        v = self.u(a, n)
        return v - (1 << n) if v >> (n - 1) else v
    def text(self, a, n):
        t = "".join(chr(v + 64 if v < 32 else v) for v in (self.u(k, 6) for k in range(a, min(a + n, len(self.s) - 5), 6)))
        return t.split("@")[0].strip()


def _pos(b, at, div=600000.0, n=28):
    lon, lat = b.i(at, n) / div, b.i(at + n, n - 1) / div
    return dict(lat=round(lat, 5), lon=round(lon, 5)) if abs(lat) <= 90 and abs(lon) <= 180 else {}


def _move(b, sog, cog):
    out = {}; s = b.u(sog, 10); c = b.u(cog, 12)
    if s < 1023: out["speed_kn"] = s / 10
    if c < 3600: out["course"] = c / 10
    return out


def _kind(t):
    return KINDS.get(t) or TYPES.get(t // 10)


def message(frame):
    b = Bits(frame); t = b.u(0, 6); mmsi = b.u(8, 30)
    if not 1 <= t <= 27: return None
    out = dict(model="AIS", id=f"{mmsi:09d}", type=t)
    if t in (1, 2, 3) and len(b) >= 160:
        st = b.u(38, 4); out.update(station="ship", **_pos(b, 61), **_move(b, 50, 116))
        if st < len(STATUS): out["status"] = STATUS[st]
        if b.u(128, 9) < 360: out["heading"] = b.u(128, 9)
    elif t == 4: out.update(station="base station", **_pos(b, 79))
    elif t == 5 and len(b) >= 420:
        out.update(station="ship", name=b.text(112, 120), callsign=b.text(70, 42), ship=_kind(b.u(232, 8)), destination=b.text(302, 120),
                   length_m=b.u(240, 9) + b.u(249, 9), draught_m=b.u(294, 8) / 10)
        if b.u(40, 30): out["imo"] = b.u(40, 30)
    elif t in (18, 19): out.update(station="small boat", **_pos(b, 57), **_move(b, 46, 112)); out.update(dict(name=b.text(143, 120)) if t == 19 else {})
    elif t == 21: out.update(station="buoy or beacon", name=b.text(43, 120), **_pos(b, 164))
    elif t == 24:
        out["station"] = "small boat"
        if b.u(38, 2) == 0: out["name"] = b.text(40, 120)
        else: out.update(ship=_kind(b.u(40, 8)), callsign=b.text(90, 42))
    elif t == 27: out.update(station="ship", **_pos(b, 44, 600.0, 18))
    elif t == 9: out.update(station="rescue aircraft", **_pos(b, 61))
    out = {k: v for k, v in out.items() if v not in (None, "")}
    s = [out.get("name"), out.get("ship") or out.get("station") or f"message type {t}", out.get("status")]
    if "lat" in out: s.append(f"at {out['lat']:.4f}, {out['lon']:.4f}")
    if out.get("speed_kn"): s.append(f"{out['speed_kn']:.1f} kn")
    if out.get("destination"): s.append(f"to {out['destination']}")
    out["summary"] = ", ".join(v for v in s if v)
    return out
