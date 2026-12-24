"""Weather balloons: Vaisala RS41 radiosondes on 400-406 MHz, 4800 baud GFSK, one frame a second.

A frame is 320 scrambled bytes: a header, Reed-Solomon parity (not used here) and blocks that each carry their own CRC, so
position, height and speed are only given when that block arrived intact. Temperature and humidity need calibration data that
the sonde sends in 51 pieces over 51 s, longer than the scanner listens, so they aren't decoded."""
import math, struct
import numpy as np
from . import dsp

RANGES = [(400.0, 406.1)]
BAUD, BW = 4800.0, 12e3
HEADER = "0000100001101101010100111000100001000100011010010100100000011111"
MASK = bytes.fromhex("96833E51B14908983205590EF944C6262160C2EA795D6DA15469470CDCE85CF1F776827F0799A22C937C3063F5102E61D0BCB4B606AAF423786E3BAEBF7B4CC1")
LEN = 320


def crc16(b):
    c = 0xFFFF
    for v in b:
        c ^= v << 8
        for _ in range(8): c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
    return c


def carriers(C, fc_mhz, lo, hi, width, top=6, over_db=8.0):
    """Offsets (Hz) of the strongest signals about `width` Hz wide between lo and hi MHz."""
    P = np.abs(C.X) ** 2; n = len(P); g = max(1, int(1000 / C.fs * n))                       # 1 kHz steps
    m = n // g; q = np.fft.fftshift(P)[(n - m * g) // 2:][:m * g].reshape(m, g).mean(1)
    f = (np.arange(m) + 0.5) * g / n * C.fs - m * g / n * C.fs / 2
    s = dsp.movavg(q, max(1, width / 1000)); s = np.where((f / 1e6 + fc_mhz >= lo) & (f / 1e6 + fc_mhz <= hi) & (np.abs(f) < C.fs * 0.46) & (np.abs(f) > 1500), s, 0)
    if not s.any(): return []
    floor = np.median(s[s > 0]); out = []
    for _ in range(top):
        i = int(np.argmax(s))
        if s[i] < floor * 10 ** (over_db / 10): break
        near = np.abs(f - f[i]) < width; w = np.maximum(q[near] - floor, 0)
        out.append(float((f[near] * w).sum() / max(w.sum(), 1e-20))); s[np.abs(f - f[i]) < 1.5 * width] = 0
    return out


def decode(x, fs, fc_mhz):
    C = dsp.Channeliser(x, fs); out = []
    for df in carriers(C, fc_mhz, 400.0, 406.1, 9e3):
        y, fo = C.channel(df, BW, 48e3); soft = dsp.fsk_soft(y, fo, BAUD); got = []
        for bits, t0 in dsp.slices(soft, fo, BAUD):
            for i in dsp.find(bits, HEADER, 4):
                b = bits[i:i + LEN * 8]
                if len(b) < 0x5D * 8: continue
                b = np.packbits(b[:len(b) // 8 * 8], bitorder="little").tobytes()
                f = frame(bytes(v ^ MASK[k % 64] for k, v in enumerate(b)))
                if f: got.append((i / BAUD + t0, f))
        best = []                                                # the phase that read the most blocks of each frame
        for t, f in sorted(got, key=lambda e: e[0]):
            if best and t - best[-1][0] < 0.1:
                if len(f) > len(best[-1][1]): best[-1] = (best[-1][0], f)
            else: best.append((t, f))
        out += [dict(f, freq=round(fc_mhz + df / 1e6, 3), t=round(t, 3)) for t, f in best]
    return out


def geodetic(x, y, z):
    """Earth-centred metres -> (lat, lon, height above the WGS84 ellipsoid)."""
    a = 6378137.0; e2 = 6.69437999014e-3; lon = math.atan2(y, x); p = math.hypot(x, y); lat = math.atan2(z, p * (1 - e2)); h = 0.0
    for _ in range(6):
        n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2); h = p / max(math.cos(lat), 1e-9) - n; lat = math.atan2(z, p * (1 - e2 * n / (n + h)))
    return math.degrees(lat), math.degrees(lon), h


def frame(b):
    """An unscrambled RS41 frame -> fields from its intact blocks, or None if not even the serial number is."""
    B = {}; k = 0x39
    while k + 4 <= len(b):
        n = b[k + 1]; d = b[k + 2:k + 2 + n]
        if len(d) < n or k + 4 + n > len(b): break
        if crc16(d) == int.from_bytes(b[k + 2 + n:k + 4 + n], "little"): B.setdefault(b[k], d)
        k += n + 4
    s = B.get(0x79)
    if not s or len(s) < 11: return None
    sn = s[2:10].decode("latin-1")
    if not sn.isalnum(): return None
    out = dict(model="Weather balloon RS41", id=sn, frame=int.from_bytes(s[:2], "little"), battery_V=s[10] / 10)
    p = B.get(0x7B)
    if p and len(p) >= 19:
        X = [v / 100 for v in struct.unpack("<3i", p[:12])]; V = [v / 100 for v in struct.unpack("<3h", p[12:18])]
        if math.hypot(*X) > 6.2e6:
            lat, lon, h = geodetic(*X); a, o = math.radians(lat), math.radians(lon)
            ve = -math.sin(o) * V[0] + math.cos(o) * V[1]
            vn = -math.sin(a) * math.cos(o) * V[0] - math.sin(a) * math.sin(o) * V[1] + math.cos(a) * V[2]
            up = math.cos(a) * math.cos(o) * V[0] + math.cos(a) * math.sin(o) * V[1] + math.sin(a) * V[2]
            out.update(lat=round(lat, 5), lon=round(lon, 5), height_m=round(h), climb_m_s=round(up, 1), speed_km_h=round(math.hypot(ve, vn) * 3.6, 1),
                       course=round(math.degrees(math.atan2(ve, vn))) % 360, satellites=p[18])
    out["summary"] = f"{out['height_m'] / 1000:.1f} km up at {out['lat']:.4f}, {out['lon']:.4f}, " + \
        (f"rising {out['climb_m_s']:.0f} m/s" if out["climb_m_s"] > 0.5 else f"falling {-out['climb_m_s']:.0f} m/s" if out["climb_m_s"] < -0.5 else "level") + \
        f", {out['speed_km_h']:.0f} km/h" if "lat" in out else "no position in this frame"
    return out
