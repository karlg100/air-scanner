"""Made-up aircraft on the air: ADS-B messages for a flight, and the I/Q a receiver would get from several of them."""
import math
import numpy as np
import modes


def seal(v88):
    """88 bits + parity -> 14 bytes."""
    b = (v88 << 24).to_bytes(14, "big")
    return b[:11] + modes.crc(b).to_bytes(3, "big")


def es(icao, me, ca=5):
    return seal(((17 << 3 | ca) << 80) | (int(icao, 16) << 56) | me)


def all_call(icao):
    b = ((11 << 3 | 5) << 24 | int(icao, 16)).to_bytes(4, "big") + b"\0\0\0"
    return b[:4] + modes.crc(b).to_bytes(3, "big")


def radar_reply(icao, alt_ft):
    n = (alt_ft + 1000) // 25; f = (n & 0x7E0) << 2 | (n & 0x10) << 1 | 0x10 | (n & 0xF)
    b = ((4 << 27) | f).to_bytes(4, "big") + b"\0\0\0"
    return b[:4] + (modes.crc(b) ^ int(icao, 16)).to_bytes(3, "big")


def ident(icao, cs, cat=3):
    me = (4 << 3 | cat) << 48
    for i, ch in enumerate(cs.ljust(8)): me |= modes.CHARS.index(ch) << (42 - 6 * i)
    return es(icao, me)


def position(icao, lat, lon, alt_ft, odd):
    dlat = 360 / (60 - odd); y = math.floor(131072 * (lat % dlat) / dlat + 0.5)
    rlat = dlat * (y / 131072 + math.floor(lat / dlat)); dlon = 360 / max(modes._nl(rlat) - odd, 1)
    x = math.floor(131072 * (lon % dlon) / dlon + 0.5)
    n = (alt_ft + 1000) // 25; a = (n & 0x7F0) << 1 | 0x10 | (n & 0xF)
    return es(icao, 11 << 51 | a << 36 | odd << 34 | (y & 131071) << 17 | (x & 131071))


def velocity(icao, kt, track, fpm):
    vx, vy = round(kt * math.sin(math.radians(track))), round(kt * math.cos(math.radians(track)))
    me = 19 << 51 | 1 << 48 | (vx < 0) << 42 | (abs(vx) + 1) << 32 | (vy < 0) << 31 | (abs(vy) + 1) << 21
    return es(icao, me | (fpm < 0) << 19 | (abs(fpm) // 64 + 1) << 10)


class Flight:
    def __init__(self, icao, cs, lat, lon, alt, kt, track, fpm=0, snr_db=20):
        self.icao, self.cs, self.lat, self.lon, self.alt, self.kt, self.track, self.fpm, self.snr = icao, cs, lat, lon, alt, kt, track, fpm, snr_db

    def at(self, t):
        d = self.kt * t / 3600 / 60
        return self.lat + d * math.cos(math.radians(self.track)), self.lon + d * math.sin(math.radians(self.track)) / math.cos(math.radians(self.lat))

    def messages(self, t0, t1, rng):
        """(time, bytes) of what it sends: position and speed twice a second, callsign every 5 s, a reply now and then."""
        out = []; k = 0
        for t in np.arange(t0, t1, 0.5):
            u = t + rng.uniform(0, 0.2); la, lo = self.at(u); k += 1
            out.append((u, position(self.icao, la, lo, int(round((self.alt + self.fpm * u / 60) / 25)) * 25, k % 2)))
            out.append((u + 0.22, velocity(self.icao, self.kt, self.track, self.fpm)))
            if k % 10 == 1: out.append((u + 0.1, ident(self.icao, self.cs)))
            if k % 4 == 0: out.append((u + 0.15, radar_reply(self.icao, self.alt)))
        return [m for m in out if m[0] < t1 - 2e-4]


def on_air(flights, t0, seconds, fs=2.4e6, noise=2.0, seed=1):
    """I/Q (whole steps of an 8-bit receiver) of `flights` for `seconds` from t0. snr_db: pulse power over noise power."""
    rng = np.random.default_rng(seed); n = int(seconds * fs)
    x = ((rng.normal(size=n) + 1j * rng.normal(size=n)) * noise / math.sqrt(2)).astype(np.complex64)
    for f in flights:
        for t, m in f.messages(t0, t0 + seconds, rng):
            at = (t - t0) * fs; i = int(at); e = modes.modulate(m, fs, at - i, noise * 10 ** (f.snr / 20))[:n - i]
            x[i:i + len(e)] += e * np.exp(1j * (rng.uniform(0, 6.28) + 2 * np.pi * rng.uniform(-3e4, 3e4) / fs * np.arange(len(e))))
    return (np.clip(np.round(x.real), -128, 127) + 1j * np.clip(np.round(x.imag), -128, 127)).astype(np.complex64)
