"""UAT decoder: ADS-B on 978 MHz, which small US aircraft use below 18,000 ft instead of 1090 MHz, from raw I/Q.

Frequency-shift keying at 1.041667 Mbit/s, +-312.5 kHz. A message is a 36-bit sync word, then 18 or 34 bytes with 12 or 14
Reed-Solomon bytes that repair up to 6 or 7 wrong ones and prove the rest. Aircraft send one a second, and every one has a
position. Ground stations answer with weather for pilots (FIS-B): the same sync word upside down, then 6 interleaved blocks of 72
bytes with 20 Reed-Solomon bytes each.
Reference: RTCA DO-282B; the field layout was checked against dump978's documentation of it.
"""
import math, re
import numpy as np

FREQ = 978.0
BIT = 1e6 * 25 / 24                # bits per second
SYNC = 0xEACDDA4E2                # 36 bits
OVER = 5                          # steps per sample
_S = np.array([1 if SYNC >> (35 - i) & 1 else -1 for i in range(36)], np.int8)
WRONG = 4                         # wrong bits allowed in the sync word
LONG, SHORT = (48, 34), (30, 18)

# ---- Reed-Solomon over GF(256) ----
_EXP = np.zeros(512, int); _LOG = np.zeros(256, int)
_x = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _x; _LOG[_x] = _i; _x <<= 1
    if _x & 256: _x ^= 0x187
_EXP[510:] = _EXP[:2]
FIRST = 120


def _mul(a, b): return int(_EXP[_LOG[a] + _LOG[b]]) if a and b else 0


def _poly(p, x):                  # highest power first
    y = 0
    for c in p: y = _mul(y, x) ^ int(c)
    return y


def rs_encode(data, nroots):
    g = [1]
    for i in range(nroots):
        r = int(_EXP[(FIRST + i) % 255]); g = [a ^ _mul(b, r) for a, b in zip(g + [0], [0] + g)]
    rem = [0] * nroots
    for d in data:
        f = d ^ rem[0]; rem = [a ^ _mul(f, b) for a, b in zip(rem[1:] + [0], g[1:])]
    return bytes(data) + bytes(rem)


def rs_decode(word, nroots):
    """(the repaired word, how many bytes were wrong), or None when there are too many."""
    w = list(word); n = len(w)
    S = [_poly(w, int(_EXP[(FIRST + i) % 255])) for i in range(nroots)]
    if not any(S): return bytes(w), 0
    C, B, L, m, b = [1], [1], 0, 1, 1                                    # Berlekamp-Massey; lowest power first
    for k in range(nroots):
        d = S[k]
        for i in range(1, L + 1):
            if i < len(C): d ^= _mul(C[i], S[k - i])
        if d == 0: m += 1; continue
        f = _mul(d, int(_EXP[255 - _LOG[b]])); T = C[:]; C = C + [0] * (len(B) + m - len(C))
        for i, c in enumerate(B): C[i + m] ^= _mul(f, c)
        if 2 * L <= k: L, B, b, m = k + 1 - L, T, d, 1
        else: m += 1
    if L > nroots // 2: return None
    wrong = [p for p in range(n) if _poly(C[::-1], int(_EXP[(255 - p) % 255])) == 0]      # p: power of x, 0 = last byte
    if len(wrong) != L: return None
    O = [0] * nroots
    for i, s in enumerate(S):
        for k, c in enumerate(C[:nroots - i]): O[i + k] ^= _mul(s, c)
    D = [c if i % 2 == 0 else 0 for i, c in enumerate(C[1:])]             # the derivative
    for p in wrong:
        xi = int(_EXP[(255 - p) % 255]); den = _poly(D[::-1], xi)
        if not den: return None
        v = _mul(_poly(O[::-1], xi), int(_EXP[255 - _LOG[den]])); w[n - 1 - p] ^= _mul(v, int(_EXP[(p * (1 - FIRST)) % 255]))
    if any(_poly(w, int(_EXP[(FIRST + i) % 255])) for i in range(nroots)): return None
    return bytes(w), L


# ---- I/Q to messages ----
def _oversample(x, fs):
    """Filtered to the signal's width, at OVER steps per sample."""
    n = np.arange(-8 * OVER, 8 * OVER + 1) / OVER; w = 0.62e6 / fs * 2
    h = (np.sinc(w * n) * w * np.hanning(len(n) + 2)[1:-1]).astype(np.float32)
    y = np.empty((len(x), OVER), np.complex64); x = np.asarray(x, np.complex64)
    for p in range(OVER): y[:, p] = np.convolve(x, h[p::OVER], "same") if len(h[p::OVER]) <= len(x) else 0
    return y.reshape(-1)


def demodulate(x, fs):
    """Messages in complex samples `x` centred on 978 MHz: [dict(t, end, msg, errors, level)]. msg has 18 or 34 bytes from an
    aircraft, 432 from a ground station."""
    if len(x) < 1200: return []
    y = _oversample(x, fs); sps = fs * OVER / BIT; lag = int(round(sps)); n = len(y) - int(sps * (36 + 241)) - lag
    if n <= 0: return []
    up = (y[lag:].imag * y[:-lag].real > y[lag:].real * y[:-lag].imag).view(np.int8)                          # turning forwards: a 1
    score = np.zeros(n, np.int8)
    for k, s in enumerate(_S):
        a = int(round(k * sps)); score += up[a:a + n] if s > 0 else 1 - up[a:a + n]
    hit = np.flatnonzero((score >= 36 - WRONG) | (score <= WRONG)); out = []; done = -1; i = 0
    while i < len(hit):
        j = i
        while j + 1 < len(hit) and hit[j + 1] - hit[j] <= 3: j += 1
        g = hit[i:j + 1]; i = j + 1; q = np.abs(score[g] - 18.0); at = int(np.median(g[q == q.max()])); ground = score[at] < 18
        if at < done: continue
        for d in (0, 2, -2, 4, -4):
            m = _message(y, at + d, sps, ground)
            if m:
                done = at + int(sps * (36 + m.pop("bits"))); out.append(dict(m, t=max(at + d, 0) / OVER / fs, end=done / OVER / fs)); break
    return out


def _bytes(y, at, sps, n):
    b = at + np.round((36 + np.arange(n * 8 + 1)) * sps).astype(int)
    if at < 0 or b[-1] >= len(y): return None, None
    p = y[b]; return np.packbits(np.angle(p[1:] * np.conj(p[:-1])) > 0), round(20 * math.log10(max(float(np.abs(p).mean()), 1e-3)), 1)


def _message(y, at, sps, ground=False):
    if ground:
        w, level = _bytes(y, at, sps, 552)
        if w is None: return None
        out = b""; errors = 0
        for k in range(6):
            r = rs_decode(w[k::6].tolist(), 20)
            if not r: return None
            out += r[0][:72]; errors += r[1]
        return dict(msg=out, errors=errors, level=level, bits=552 * 8) if any(out) else None
    for total, data in (LONG, SHORT):
        w, level = _bytes(y, at, sps, total)
        r = rs_decode(w.tolist(), total - data) if w is not None else None
        if not r or not any(r[0]) or ((r[0][0] >> 3) == 0) != (data == 18): continue      # type 0 is the short one
        return dict(msg=r[0][:data], errors=r[1], level=level, bits=total * 8)
    return None


def modulate(msg, fs, phase=0.0):
    """One message on the air, complex, amplitude 1. For tests."""
    if len(msg) == 432: w = np.array([list(rs_encode(msg[k:k + 72], 20)) for k in range(0, 432, 72)], np.uint8).T.tobytes()
    else: w = rs_encode(msg, 14 if len(msg) == 34 else 12)
    bits = np.concatenate(((_S > 0) ^ (len(msg) == 432), np.unpackbits(np.frombuffer(w, np.uint8)))).astype(int)
    k = np.clip(((np.arange(int((len(bits) + 1) * fs / BIT * 8)) / 8 - phase) * BIT / fs), 0, len(bits) - 1).astype(int)
    f = np.cumsum((2.0 * bits[k] - 1) * 312.5e3 / fs / 8); return np.exp(2j * np.pi * f)[::8]


# ---- fields ----
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ  .."
CATEGORY = {1: "light aircraft", 2: "small aircraft", 3: "large aircraft", 4: "large aircraft (strong wake)", 5: "heavy aircraft", 6: "high-performance aircraft",
            7: "helicopter", 9: "glider", 10: "balloon or airship", 11: "parachutist", 12: "ultralight or paraglider", 14: "drone", 15: "spacecraft",
            17: "emergency vehicle", 18: "ground vehicle", 19: "obstacle", 20: "obstacle", 21: "obstacle"}


def parse(m):
    """Fields of a message, named as in modes.parse(), with `pos` (lat, lon) when it has one."""
    from modes import EMERGENCY
    kind, q = m[0] >> 3, m[0] & 7
    d = dict(icao=("" if q in (0, 2) else "~") + m[1:4].hex().upper())
    if q in (2, 3, 6): d["via"] = "ADS-R" if q == 6 else "TIS-B"      # what a ground station repeats of other aircraft
    if kind > 10 or len(m) < 17: return d
    la, lo = m[4] << 15 | m[5] << 7 | m[6] >> 1, (m[6] & 1) << 23 | m[7] << 15 | m[8] << 7 | m[9] >> 1
    if m[11] & 15 or la or lo:
        lat, lon = la * 360 / 2 ** 24, lo * 360 / 2 ** 24
        d["pos"] = (lat - 180 if lat > 90 else lat, lon - 360 if lon > 180 else lon)
    a = m[10] << 4 | m[11] >> 4
    if a: d["altitude_gnss_ft" if m[9] & 1 else "altitude_ft"] = (a - 1) * 25 - 1000
    st = m[12] >> 6; v1 = (m[12] & 31) << 6 | m[13] >> 2; v2 = (m[13] & 3) << 9 | m[14] << 1 | m[15] >> 7
    if st < 2:
        d["on_ground"] = False
        if v1 & 1023 and v2 & 1023:
            ns, ew = (((v & 1023) - 1) * (-1 if v & 1024 else 1) * (4 if st else 1) for v in (v1, v2))
            d.update(speed_kt=round(math.hypot(ns, ew)), track=round(math.degrees(math.atan2(ew, ns)) % 360, 1))
        r = (m[15] & 127) << 4 | m[16] >> 4
        if r & 511: d["climb_fpm"] = ((r & 511) - 1) * 64 * (-1 if r & 512 else 1)
    elif st == 2:
        d["on_ground"] = True
        if v1 & 1023: d["speed_kt"] = (v1 & 1023) - 1
        if v2 >> 9: d["track" if v2 >> 9 == 1 else "heading"] = round((v2 & 511) * 360 / 512, 1)
    if kind in (1, 3) and len(m) == 34:
        w = [m[17] << 8 | m[18], m[19] << 8 | m[20], m[21] << 8 | m[22]]
        cs = "".join(ALPHABET[c] for c in (w[0] // 40 % 40, w[0] % 40, *(k for v in w[1:] for k in (v // 1600 % 40, v // 40 % 40, v % 40)))).strip()
        c = CATEGORY.get(w[0] // 1600 % 40)
        if c: d["category"] = c
        if cs and m[26] & 2: d["callsign"] = cs
        elif len(cs) == 4 and set(cs) <= set("01234567"): d["squawk"] = cs
        e = m[23] >> 5
        d["emergency"] = EMERGENCY.get(e, "")
    return d


# ---- what ground stations send: weather and notices for pilots (FIS-B) ----
TEXT = 413                        # the product with written reports; the others are pictures (radar) and drawings
DLAC = "\x03ABCDEFGHIJKLMNOPQRSTUVWXYZ\x1a\t\x1e\n| !\"#$%&'()*+,-./0123456789:;<=>?"


def dlac(b):
    """Text packed in 6-bit letters."""
    n = int.from_bytes(b, "big") >> (len(b) * 8 % 6); k = len(b) * 8 // 6; out = []; tab = False
    for i in range(k):
        c = n >> 6 * (k - 1 - i) & 63
        if tab: out.append(" " * c); tab = False
        elif c == 28: tab = True
        else: out.append(DLAC[c])
    return "".join(out)


def ground(m):
    """A ground station's message: dict(pos (lat, lon) or None, slot, products [ids], texts [str])."""
    la, lo = m[0] << 15 | m[1] << 7 | m[2] >> 1, (m[2] & 1) << 23 | m[3] << 15 | m[4] << 7 | m[5] >> 1
    lat, lon = la * 360 / 2 ** 24, lo * 360 / 2 ** 24
    out = dict(pos=(lat - 180 if lat > 90 else lat, lon - 360 if lon > 180 else lon) if la or lo else None, slot=m[6] & 31, products=[], texts=[])
    if not m[6] & 32: return out
    d = m[8:]
    while len(d) > 2:
        n = d[0] << 1 | d[1] >> 7; f = d[2:2 + n]; kind = d[1] & 15; d = d[2 + n:]
        if len(f) < n or not n and not kind: break
        if kind or n < 6: continue
        product = (f[0] & 31) << 6 | f[1] >> 2; out["products"].append(product)
        if product == TEXT and not f[1] & 2:                               # bit 1: a part of a longer one
            for t in dlac(f[(4, 5, 5, 6)[(f[1] & 1) << 1 | f[2] >> 7]:]).split("\x1e"):
                t = " ".join(t.split("\x03")[0].split())
                if t: out["texts"].append(t)
    return out


NAMES = {"METAR": "airport weather", "SPECI": "airport weather, special report", "TAF": "airport forecast", "TAF.AMD": "airport forecast, amended", "PIREP": "pilot report",
         "WINDS": "winds aloft", "NOTAM": "notice", "AIRMET": "weather warning", "SIGMET": "weather warning", "CWA": "weather warning"}
WEATHER = {"TS": "thunderstorm", "RA": "rain", "SN": "snow", "DZ": "drizzle", "FG": "fog", "BR": "mist", "HZ": "haze", "FU": "smoke", "GR": "hail", "PL": "ice pellets",
           "FZRA": "freezing rain", "SHRA": "rain showers", "SHSN": "snow showers", "TSRA": "thunderstorm with rain", "VCTS": "thunderstorm nearby", "VCSH": "showers nearby"}
SKY = {"CLR": "clear", "SKC": "clear", "FEW": "few clouds", "SCT": "scattered clouds", "BKN": "broken clouds", "OVC": "overcast", "VV": "sky hidden"}


def report(text):
    """A written report as dict(kind, station, title, text, fields {label: value}, line)."""
    w = text.split(); kind = w[0]; st = w[1] if len(w) > 1 else ""; f = {}
    if kind in ("METAR", "SPECI"):
        for t in text.split(" RMK")[0].split()[3:]:
            t = t.rstrip("="); bare = t.lstrip("+-")
            if m := re.fullmatch(r"(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT", t):
                f["Wind"] = "calm" if not int(m[2]) else ("variable" if m[1] == "VRB" else f"from {m[1]}°") + f", {int(m[2])} kt" + (f", gusts {int(m[3])} kt" if m[3] else "")
            elif m := re.fullmatch(r"(M?\d{2})/(M?\d{2})?", t):
                f["Temperature"] = f"{int(m[1].replace('M', '-'))} °C"
                if m[2]: f["Dew point"] = f"{int(m[2].replace('M', '-'))} °C"
            elif re.fullmatch(r"M?[\d/]+SM", t): f["Visibility"] = ("under " if t[0] == "M" else "") + t.strip("MS") + " miles"
            elif m := re.fullmatch(r"A(\d{2})(\d{2})", t): f["Pressure"] = f"{m[1]}.{m[2]} inHg"
            elif m := re.fullmatch(r"(CLR|SKC|FEW|SCT|BKN|OVC|VV)(\d{3})?(CB|TCU)?", t):
                f["Sky"] = (f["Sky"] + "; " if "Sky" in f else "") + SKY[m[1]] + (f" at {int(m[2]) * 100:,} ft" if m[2] else "")
            elif bare in WEATHER: f["Weather"] = {"+": "heavy ", "-": "light "}.get(t[0], "") + WEATHER[bare]
    line = ", ".join(f[k] for k in ("Temperature", "Weather", "Sky") if k in f) + (f", wind {f['Wind']}" if "Wind" in f else "") if f else " ".join(w[2:])
    return dict(kind=kind, station=st, title=f"{st} {NAMES.get(kind, kind.lower())}".strip(), text=text, fields=f, line=line.lstrip(", ")[:160])
