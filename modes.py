"""Mode S and ADS-B decoder: what aircraft transponders send on 1090 MHz, from raw I/Q.

A message is an 8 us preamble (four 0.5 us pulses) and then 56 or 112 bits at 1 Mbit/s, each a pulse in the first or the
second half of its microsecond. demodulate() finds them in I/Q and checks their 24-bit parity; parse() reads the fields.

  DF17/18   ADS-B: the address in the clear and a real checksum: callsign, position, speed, climb, emergency
  DF11      all-call reply: the address, with a checksum
  DF0/4/5/16/20/21   replies to a radar: altitude, squawk, sometimes the callsign. Their parity is XORed with the address, so
            they only count for an address already heard in one of the others.

Nothing here keeps state between messages; aircraft.py does that (positions need two messages). References: ICAO Annex 10
vol. IV, RTCA DO-260B, and J. Sun, "The 1090 Megahertz Riddle".
"""
import math
import numpy as np

FREQ = 1090.0
GRID = 12e6                       # chips are measured on a 12 MHz grid: 0.5 us = 6 steps, and 5 steps per sample at 2.4 MS/s
CHIP = 6
HIGH = (0, 2, 7, 9)               # preamble: half-microseconds with a pulse, and without
LOW = (1, 3, 4, 5, 6, 8, 10, 11, 12, 13, 14, 15)
SPAN = (16 + 224) * CHIP + 8      # grid steps from the start of a preamble to the end of a long message
MIN_SNR = 2.3                     # preamble pulses over the noise (amplitude) for a candidate; the checksum does the rest
SURE_SNR = 3.0                    # what messages without a checksum of their own need, and those with a bit put right
LONG = {16, 17, 18, 19, 20, 21, 24}
_KNOWN_DF = np.isin(np.arange(32), (0, 4, 5, 11, 16, 17, 18, 20, 21))
POLY = 0x1FFF409
CHARS = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"


# ---- parity ----
def _syndromes(nbits):
    """What each bit of a message adds to its 24-bit remainder."""
    out = np.zeros(nbits, np.int64)
    r = 1
    for i in range(nbits):                       # from the last bit back: x^i mod the generator
        out[nbits - 1 - i] = r
        r <<= 1
        if r & 0x1000000: r ^= POLY
    return out


_SYN = {n: _syndromes(n) for n in (56, 112)}
_SYNBITS = {n: ((s[:, None] >> np.arange(23, -1, -1)) & 1).astype(np.float32) for n, s in _SYN.items()}
_FIX = {int(s): i for i, s in enumerate(_SYN[112])}
_FILT = {}
_W24 = (1 << np.arange(23, -1, -1)).astype(np.int64)


def remainders(bits):
    """24-bit remainder of each row of bits (n, 56 or 112). 0 = intact, for messages with a plain checksum."""
    return ((bits.astype(np.float32) @ _SYNBITS[bits.shape[1]]).astype(np.int64) & 1) @ _W24


def crc(msg):
    """Remainder of one message (bytes)."""
    return int(remainders(np.unpackbits(np.frombuffer(msg, np.uint8))[None])[0])


# ---- I/Q to messages ----
def _chip_filters(fs, steps, taps=5, noise=0.05):
    """For each grid step inside a sample, the weights that read the half-microsecond starting there out of the samples around
    it with the least noise and the least of its neighbours: at 2.4 MS/s a pulse is 1.2 samples, so most samples straddle two."""
    w = 0.5e-6 * fs; out = []
    for p in range(steps):
        at = p / steps + w * np.arange(-4, 5)                            # where the pulses around it start, in samples from the first tap + 1
        t = np.arange(taps)[:, None] - 1
        A = np.clip(np.minimum(t + 1, at + w) - np.maximum(t, at), 0, None)
        out.append(np.linalg.solve(A @ A.T + noise * np.eye(taps), A[:, 4]).astype(np.float32))
    return out


def _grid(x, fs):
    """Amplitude of the half-microsecond starting at every step of the 12 MHz grid."""
    k = GRID / fs
    if abs(k - round(k)) > 1e-6:                                         # another rate: resample to 2.4 MS/s first
        n = int(len(x) * 2.4e6 / fs); t = np.arange(n) * fs / 2.4e6; i = np.arange(len(x))
        x = np.interp(t, i, x.real) + 1j * np.interp(t, i, x.imag); fs = 2.4e6; k = 5
    k = int(round(k)); x = np.concatenate((np.zeros(1), x, np.zeros(3))).astype(np.complex64)
    n = len(x) - 4; E = np.empty((n, k), np.float32)
    for p, h in enumerate(_FILT.setdefault((fs, k), _chip_filters(fs, k))):
        E[:, p] = np.abs(np.convolve(x, h[::-1], "valid"))
    return E.reshape(-1)


def _candidates(E):
    n = len(E) - SPAN
    if n <= 0: return np.empty(0, int), None, 1e-3
    noise = max(float(np.median(E)), 1e-3)
    hi = E[HIGH[0] * CHIP:][:n].copy(); lowest = hi.copy()
    for k in HIGH[1:]:
        e = E[k * CHIP:][:n]; hi += e; np.minimum(lowest, e, out=lowest)
    hi /= 4
    i = np.flatnonzero((hi > MIN_SNR * noise) & (lowest > 0.5 * hi))
    if not len(i): return i, hi, noise
    lo = np.zeros(len(i), np.float32)
    for k in LOW: lo += E[i + k * CHIP]
    lo /= len(LOW)
    ok = hi[i] > 1.5 * lo
    i, q = i[ok], (hi[i] - lo)[ok]
    if not len(i): return i, hi, noise
    # of neighbouring starts, the one the preamble fits best
    s = np.zeros(n, np.float32); s[i] = q
    best = s[i].copy()
    for d in range(1, CHIP):
        best = np.maximum(best, np.maximum(s[np.maximum(i - d, 0)], s[np.minimum(i + d, n - 1)]))
    return i[s[i] >= best], hi, noise


def demodulate(x, fs, known=()):
    """Messages in complex samples `x`, in order: [dict(t (s from the start), msg (bytes), snr (dB), level (dB, relative), fixed)].
    `known`: addresses heard lately; replies that carry no checksum of their own, and repairs, count only for those."""
    E = _grid(x, fs)
    i, hi, noise = _candidates(E)
    if not len(i): return []
    known = np.fromiter(known, np.int64) if known else np.empty(0, np.int64)
    at = (16 + 2 * np.arange(112)) * CHIP
    got = {}
    for off in (0, -1, 1, -2, 2):                                        # the preamble's best fit can be a step or two out
        s = np.clip(i + off, 0, len(E) - SPAN)
        p = s[:, None] + at[:5]
        s = s[_KNOWN_DF[(E[p] > E[p + CHIP]) @ np.array([16, 8, 4, 2, 1])]]       # most noise falls out here, before the costly part
        if not len(s): continue
        bits = np.empty((len(s), 112), np.uint8)
        for a in range(0, len(s), 4096):
            p = s[a:a + 4096, None] + at
            bits[a:a + 4096] = E[p] > E[p + CHIP]
        df = bits[:, :5] @ np.array([16, 8, 4, 2, 1])
        snr = hi[s] / noise
        r112, r56 = remainders(bits), remainders(bits[:, :56])
        addr = bits[:, 8:32].astype(np.int64) @ _W24
        sure = snr >= SURE_SNR
        es = (df == 17) | (df == 18)
        ok = es & (r112 == 0) & (addr != 0)
        ok |= (df == 11) & (addr != 0) & ((r56 == 0) | ((r56 < 80) & np.isin(addr, known)))
        if len(known):
            ok |= sure & np.isin(df, (0, 4, 5)) & np.isin(r56, known)
            ok |= sure & np.isin(df, (16, 20, 21)) & np.isin(r112, known)
        for k in np.flatnonzero(ok): _keep(got, s[k], bits[k], int(df[k]), snr[k], hi[s[k]], False)
        if off == 0 and len(known):                                      # one wrong bit: put it right if that gives an aircraft we know
            for k in np.flatnonzero(es & sure & (r112 != 0)):
                b = _FIX.get(int(r112[k]))
                if b is None or b < 5: continue
                f = bits[k].copy(); f[b] ^= 1
                if int(f[8:32].astype(np.int64) @ _W24) in known: _keep(got, s[k], f, int(df[k]), snr[k], hi[s[k]], True)
    out = []
    for p in sorted(got):
        if out and p - out[-1][0] < 60 * CHIP and got[p]["msg"] == out[-1][1]["msg"]: continue
        out.append((p, got[p]))
    return [dict(m, t=p / GRID) for p, m in out]


def _keep(got, p, bits, df, snr, level, fixed):
    near = [q for q in range(int(p) - CHIP, int(p) + CHIP + 1) if q in got]
    if near and not (got[near[0]]["fixed"] and not fixed): return
    for q in near: del got[q]
    b = bits if df in LONG else bits[:56]
    got[int(p)] = dict(msg=np.packbits(b).tobytes(), snr=round(20 * math.log10(max(float(snr), 1e-3)), 1),
                       level=round(20 * math.log10(max(float(level), 1e-3)), 1), fixed=fixed)


def modulate(msg, fs, phase=0.0, amp=1.0):
    """The envelope of one message (bytes) at `fs`, starting `phase` samples in. For tests and the made-up data."""
    chips = np.zeros(16 + 16 * len(msg), np.float64); chips[list(HIGH)] = 1
    b = np.unpackbits(np.frombuffer(msg, np.uint8)); chips[16::2] = b; chips[17::2] = 1 - b
    fine = np.repeat(chips, 50); step = 1e8 / fs                         # 10 ns steps, averaged over each sample
    n = int(len(fine) / step + phase) + 2
    c = np.concatenate(([0.0], np.cumsum(fine)))
    e = np.interp((np.arange(n + 1) - phase) * step, np.arange(len(c)), c)
    return amp * np.diff(e) / step


# ---- messages to fields ----
def _b(v, n, a, w=1):
    """Bits a .. a+w-1 (counted from 1, as the standards do) of the n-bit number v."""
    return (v >> (n - a - w + 1)) & ((1 << w) - 1)


def _callsign(v):
    s = "".join(CHARS[(v >> (42 - 6 * i)) & 63] for i in range(8))
    return s.strip() if "#" not in s else None


def _gillham(c1, a1, c2, a2, c4, a4, b1, d1, b2, d2, b4, d4):
    """Altitude in feet from the older 100 ft Gray-coded format, or None."""
    n500 = 0
    for k in (d1, d2, d4, a1, a2, a4, b1, b2, b4): n500 = (n500 << 1) | (k ^ (n500 & 1))
    n100 = 0
    for k in (c1, c2, c4): n100 = (n100 << 1) | (k ^ (n100 & 1))
    if n100 in (0, 5, 6): return None
    if n100 == 7: n100 = 5
    if n500 % 2: n100 = 6 - n100
    alt = n500 * 500 + n100 * 100 - 1300
    return alt if -1200 <= alt <= 126700 else None


def altitude13(v):
    """Altitude (ft) from the 13-bit field of radar replies."""
    if v == 0: return None
    b = [(v >> (12 - i)) & 1 for i in range(13)]                # C1 A1 C2 A2 C4 A4 M B1 Q B2 D2 B4 D4
    if b[6]: return None                                        # metres: not in use
    if b[8]: return ((v >> 2) & 0x7E0 | (v >> 1) & 0x10 | v & 0xF) * 25 - 1000
    return _gillham(b[0], b[1], b[2], b[3], b[4], b[5], b[7], 0, b[9], b[10], b[11], b[12])


def altitude12(v):
    """Altitude (ft) from the 12-bit field of ADS-B positions: the same without the M bit."""
    return altitude13(((v & 0xFC0) << 1) | (v & 0x3F))


def squawk13(v):
    b = [(v >> (12 - i)) & 1 for i in range(13)]                # C1 A1 C2 A2 C4 A4 X B1 D1 B2 D2 B4 D4
    return "%d%d%d%d" % (b[1] + 2 * b[3] + 4 * b[5], b[7] + 2 * b[9] + 4 * b[11], b[0] + 2 * b[2] + 4 * b[4], b[8] + 2 * b[10] + 4 * b[12])


def _ground_speed(v):
    """Surface movement field -> knots."""
    if v == 0 or v > 124: return None
    if v == 1: return 0.0
    if v == 124: return 175.0
    for lo, hi, base, step in ((2, 8, 0.125, 0.125), (9, 12, 1, 0.25), (13, 38, 2, 0.5), (39, 93, 15, 1), (94, 108, 70, 2), (109, 123, 100, 5)):
        if lo <= v <= hi: return base + (v - lo) * step


CATEGORY = {(4, 1): "light aircraft", (4, 2): "small aircraft", (4, 3): "large aircraft", (4, 4): "large aircraft (strong wake)", (4, 5): "heavy aircraft",
            (4, 6): "high-performance aircraft", (4, 7): "helicopter", (3, 1): "glider", (3, 2): "balloon or airship", (3, 3): "parachutist",
            (3, 4): "ultralight or paraglider", (3, 6): "drone", (3, 7): "spacecraft", (2, 1): "emergency vehicle", (2, 3): "ground vehicle",
            (2, 4): "obstacle", (2, 5): "obstacle"}
EMERGENCY = {1: "general emergency", 2: "medical emergency", 3: "low fuel", 4: "no radio", 5: "unlawful interference", 6: "downed aircraft"}
SQUAWK_ALERT = {"7500": "unlawful interference", "7600": "no radio", "7700": "general emergency"}


def _extended(me):
    """The 56-bit ADS-B part."""
    tc = _b(me, 56, 1, 5); d = dict(tc=tc)
    if 1 <= tc <= 4:
        cs = _callsign(me & ((1 << 48) - 1))
        if cs: d["callsign"] = cs
        c = CATEGORY.get((tc, _b(me, 56, 6, 3)))
        if c: d["category"] = c
    elif 5 <= tc <= 8:
        d.update(on_ground=True, cpr=(_b(me, 56, 22), _b(me, 56, 23, 17), _b(me, 56, 40, 17)))
        g = _ground_speed(_b(me, 56, 6, 7))
        if g is not None: d["speed_kt"] = g
        if _b(me, 56, 13): d["track"] = round(_b(me, 56, 14, 7) * 360 / 128, 1)
    elif 9 <= tc <= 18 or 20 <= tc <= 22:
        d.update(on_ground=False, cpr=(_b(me, 56, 22), _b(me, 56, 23, 17), _b(me, 56, 40, 17)))
        a = _b(me, 56, 9, 12)
        if tc <= 18:
            a = altitude12(a)
            if a is not None: d["altitude_ft"] = a
        elif a: d["altitude_gnss_ft"] = round(a * 3.28084)
    elif tc == 19:
        st = _b(me, 56, 6, 3); k = 4 if st in (2, 4) else 1               # 2 and 4: supersonic, in steps of 4 kt
        s1, v1, s2, v2 = _b(me, 56, 14), _b(me, 56, 15, 10), _b(me, 56, 25), _b(me, 56, 26, 10)
        if st in (1, 2) and v1 and v2:
            vx, vy = (v1 - 1) * k * (-1 if s1 else 1), (v2 - 1) * k * (-1 if s2 else 1)
            d.update(speed_kt=round(math.hypot(vx, vy)), track=round(math.degrees(math.atan2(vx, vy)) % 360, 1))
        elif st in (3, 4):
            if s1: d["heading"] = round(v1 * 360 / 1024, 1)
            if v2: d["airspeed_kt"] = (v2 - 1) * k
        r = _b(me, 56, 38, 9)
        if r: d["climb_fpm"] = (r - 1) * 64 * (-1 if _b(me, 56, 37) else 1)
    elif tc == 28 and _b(me, 56, 6, 3) == 1:
        e = EMERGENCY.get(_b(me, 56, 9, 3))
        d["emergency"] = e or ""
        d["squawk"] = squawk13(_b(me, 56, 12, 13))
    elif tc == 29 and _b(me, 56, 6, 2) == 1:
        a = _b(me, 56, 10, 11)
        if a: d["selected_altitude_ft"] = (a - 1) * 32
    elif tc == 31 and _b(me, 56, 6, 3) in (0, 1):
        d["adsb_version"] = _b(me, 56, 41, 3)
    return d


def parse(msg):
    """Fields of one message (bytes) whose parity has been checked. `icao` is the address as six hex digits; one that isn't an
    ICAO address (some ground-station rebroadcasts) starts with "~"."""
    n = len(msg) * 8; v = int.from_bytes(msg, "big"); df = v >> (n - 5)
    if df == 24: return dict(df=24)
    d = dict(df=df)
    if df in (17, 18):
        cf = _b(v, n, 6, 3) if df == 18 else 0
        d["icao"] = "%06X" % _b(v, n, 9, 24)
        if df == 18:
            if cf in (1, 5): d["icao"] = "~" + d["icao"]
            if cf in (4, 7): return d                             # ground-station housekeeping and reserved formats
            if cf: d["via"] = "ADS-R" if cf == 6 else "TIS-B"     # what a ground station repeats of other aircraft
            if cf == 3: return d                                  # coarse positions, another format
        d.update(_extended(_b(v, n, 33, 56)))
    elif df == 11:
        d["icao"] = "%06X" % _b(v, n, 9, 24)
    elif df in (0, 4, 5, 16, 20, 21):
        d["icao"] = "%06X" % crc(msg)
        f = _b(v, n, 20, 13)
        if df in (5, 21): d["squawk"] = squawk13(f)
        else:
            a = altitude13(f)
            if a is not None: d["altitude_ft"] = a
        if df in (4, 5, 20, 21): d["on_ground"] = True if _b(v, n, 6, 3) in (1, 3) else None
        if df in (0, 16) and _b(v, n, 6): d["on_ground"] = True
        if d.get("on_ground") is None: d.pop("on_ground", None)
        if df in (20, 21) and _b(v, n, 33, 8) == 0x20:            # register 2,0: the callsign
            cs = _callsign(_b(v, n, 41, 48))
            if cs: d["callsign"] = cs
    return d


# ---- positions (CPR): 17 bits each way; an even and an odd message together place it on the globe, or one with a place nearby ----
def _nl(lat):
    """Longitude zones at a latitude."""
    lat = abs(lat)
    if lat < 1e-9: return 59
    if lat >= 87: return 2 if lat == 87 else 1
    a = 1 - (1 - math.cos(math.pi / 30)) / math.cos(math.radians(lat)) ** 2
    return int(2 * math.pi / math.acos(max(-1.0, a)))


def cpr_global(even, odd, odd_newer, surface=False, ref=None):
    """(lat, lon) from an even and an odd (lat17, lon17) pair, or None when they fall in different zones. On the ground a position
    is one of several, 90 degrees apart: `ref` (a nearby position) settles it."""
    full = 90.0 if surface else 360.0
    ye, xe, yo, xo = even[0] / 131072, even[1] / 131072, odd[0] / 131072, odd[1] / 131072
    j = math.floor(59 * ye - 60 * yo + 0.5)
    le, lo = full / 60 * (j % 60 + ye), full / 59 * (j % 59 + yo)
    if surface:
        if ref is None: return None
        if ref[0] < 0: le -= 90; lo -= 90
    else:
        if le >= 270: le -= 360
        if lo >= 270: lo -= 360
    if abs(le) > 90 or abs(lo) > 90 or _nl(le) != _nl(lo): return None
    lat = lo if odd_newer else le; nl = _nl(lat); ni = max(nl - odd_newer, 1)
    m = math.floor(xe * (nl - 1) - xo * nl + 0.5)
    lon = full / ni * (m % ni + (xo if odd_newer else xe))
    if surface: lon = min((lon + 90 * k for k in range(4)), key=lambda o: abs((o - ref[1] + 180) % 360 - 180))
    return lat, (lon + 180) % 360 - 180


def cpr_local(odd, yz, xz, ref, surface=False):
    """(lat, lon) of one message, given a position within half a zone (180 NM in the air, 45 on the ground)."""
    full = 90.0 if surface else 360.0
    y, x = yz / 131072, xz / 131072
    dlat = full / (60 - odd)
    lat = dlat * (math.floor(ref[0] / dlat) + math.floor(0.5 + (ref[0] % dlat) / dlat - y) + y)
    if abs(lat) > 90: return None
    dlon = full / max(_nl(lat) - odd, 1)
    lon = dlon * (math.floor(ref[1] / dlon) + math.floor(0.5 + (ref[1] % dlon) / dlon - x) + x)
    return lat, (lon + 180) % 360 - 180


def decode(x, fs, fc=FREQ):
    """For raw captures that take in 1090 MHz: dict(messages, aircraft) or None."""
    if abs(fc - FREQ) > max(fs / 2e6 - 0.5, 0.05) or fs < 2e6: return None
    x = np.asarray(x, np.complex64)
    if abs(fc - FREQ) > 0.02: x = x * np.exp(-2j * np.pi * (FREQ - fc) * 1e6 / fs * np.arange(len(x)))
    first = demodulate(x, fs)
    seen = {int(p["icao"], 16) for p in (parse(m["msg"]) for m in first) if p.get("icao", "~")[0] != "~"}
    ms = demodulate(x, fs, seen) if seen else first
    return dict(messages=len(ms), aircraft=sorted({p["icao"] for p in (parse(m["msg"]) for m in ms) if p.get("icao")}),
                hex=[m["msg"].hex().upper() for m in ms[:50]])
