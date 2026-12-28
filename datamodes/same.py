"""SAME: the data burst before a weather radio alert (NOAA Weather Radio and the Emergency Alert System).

Three copies of a header, "ZCZC-WXR-TOR-025017+0030-3591830-KBOX/NWS-", as 520.83 baud tones (1 = 2083.3 Hz, 0 = 1562.5 Hz)
on the station's audio, least significant bit first, after sixteen 0xAB bytes. The three copies are combined byte by byte,
so one bad copy doesn't lose the alert. There's no checksum, so every byte must be the same in at least two copies; a
single copy isn't believed. "NNNN" ends it."""
import re
import numpy as np
from . import dsp

CHANNELS = (162.400, 162.425, 162.450, 162.475, 162.500, 162.525, 162.550)
RANGES = [(162.39, 162.56)]
BAUD, MARK, SPACE = 520.833, 2083.333, 1562.5
SYNC = "".join(format(v, "08b")[::-1] for v in (0xAB, 0xAB)) + "".join(format(ord(c), "08b")[::-1] for c in "ZCZC")
EVENTS = {"ADR": "administrative message", "AVA": "avalanche watch", "AVW": "avalanche warning", "BLU": "blue alert", "BZW": "blizzard warning", "CAE": "child abduction emergency",
          "CDW": "civil danger warning", "CEM": "civil emergency message", "CFA": "coastal flood watch", "CFW": "coastal flood warning", "DMO": "practice or demonstration",
          "DSW": "dust storm warning", "EAN": "national emergency", "EQW": "earthquake warning", "EVI": "evacuate immediately", "EWW": "extreme wind warning", "FFA": "flash flood watch",
          "FFS": "flash flood statement", "FFW": "flash flood warning", "FLA": "flood watch", "FLS": "flood statement", "FLW": "flood warning", "FRW": "fire warning", "FSW": "flash freeze warning",
          "HLS": "hurricane statement", "HMW": "hazardous materials warning", "HUA": "hurricane watch", "HUW": "hurricane warning", "HWA": "high wind watch", "HWW": "high wind warning",
          "LAE": "local area emergency", "LEW": "law enforcement warning", "MEP": "missing and endangered person", "NIC": "national information center", "NPT": "national periodic test",
          "NUW": "nuclear power plant warning", "RHW": "radiological hazard warning", "RMT": "required monthly test", "RWT": "required weekly test", "SMW": "special marine warning", "SPS": "special weather statement", "SPW": "shelter in place warning",
          "SQW": "snow squall warning", "SSA": "storm surge watch", "SSW": "storm surge warning", "SVA": "severe thunderstorm watch", "SVR": "severe thunderstorm warning", "SVS": "severe weather statement",
          "TOA": "tornado watch", "TOE": "911 telephone outage", "TOR": "tornado warning", "TRA": "tropical storm watch", "TRW": "tropical storm warning", "TSA": "tsunami watch",
          "TSW": "tsunami warning", "VOW": "volcano warning", "WSA": "winter storm watch", "WSW": "winter storm warning"}
SENDERS = {"WXR": "National Weather Service", "CIV": "civil authorities", "EAS": "broadcaster", "PEP": "national authorities"}
HEADER = re.compile(r"ZCZC-([A-Z]{3})-([A-Z0-9]{3})((?:-\d{6}){1,31})\+(\d{4})-(\d{7})-([ -,.-~]{1,8})-")


def copies(audio, fs):
    """Every copy of a header in FM audio: [(t, bytes)], read until it stops looking like text."""
    soft = dsp.afsk_soft(audio, fs, MARK, SPACE, BAUD); got = []
    for bits, t0 in dsp.slices(soft, fs, BAUD):
        for i in dsp.find(bits, SYNC, 4):
            b = bits[i + 16:i + 16 + 8 * 268]; b = np.packbits(b[:len(b) // 8 * 8], bitorder="little").tobytes()
            end = next((k for k in range(4, len(b)) if not any(32 <= v < 127 for v in b[k:k + 3])), len(b))
            got.append((i / BAUD + t0, b[:end]))
    whole = lambda b: (bool(HEADER.search(b.decode("latin-1"))), len(b))
    out = []                                                    # one per place: the timing phase that read it best
    for t, b in sorted(got):
        if out and t - out[-1][0] < 0.02:
            if whole(b) > whole(out[-1][1]): out[-1] = (out[-1][0], b)
        else: out.append((t, b))
    return out


def alerts(audio, fs):
    """Alerts in FM audio: [dict]. Copies within a few seconds of each other are one alert."""
    G = []
    for t, b in copies(audio, fs):
        if G and t - G[-1][-1][0] < 5: G[-1].append((t, b))
        else: G.append([(t, b)])
    out = []
    for g in G:
        n = max(len(b) for _, b in g); vote = bytearray()
        for k in range(n):
            v = [b[k] for _, b in g if k < len(b)]; top = max(v, key=v.count)
            vote.append(top if v.count(top) >= 2 else 0)                        # 0 never fits a header
        m = HEADER.search(vote.decode("latin-1"))
        if m: out.append(dict(header(m), t=round(g[0][0], 2), copies=len(g)))
    return out


def header(m):
    org, ev, area, dur, when, who = m.groups(); mins = int(dur[:2]) * 60 + int(dur[2:]); name = EVENTS.get(ev, f"alert {ev}")
    areas = area.strip("-").split("-")
    return dict(model="Weather alert", id=who.strip(), event=name, event_code=ev, sender=SENDERS.get(org, org), areas=areas, valid_minutes=mins,
                issued=f"day {int(when[:3])}, {when[3:5]}:{when[5:]} UTC", header=m[0],
                summary=f"{name}, for {len(areas)} area{'s' if len(areas) > 1 else ''} ({', '.join(areas[:6])}{'...' if len(areas) > 6 else ''}), valid {mins} min, from {who.strip()}")


class Watch:
    """Watches a station's FM audio while it plays: feed() returns alerts once their three headers have gone by."""
    KEEP_S = 20.0

    def __init__(self, fs):
        self.fs = fs; self.buf = np.zeros(0, np.float32); self.new = 0; self.t = 0.0; self.heard = None

    def feed(self, disc):
        self.buf = np.concatenate([self.buf, np.asarray(disc, np.float32)])[-int(self.KEEP_S * self.fs):]
        self.new += len(disc); self.t += len(disc) / self.fs
        if self.new < self.fs / 2: return []
        x = self.buf[-self.new:]; self.new = 0; x = x - x.mean(); t = np.arange(len(x)) / self.fs
        tone = sum(np.mean(np.abs(dsp.movavg(x * np.exp(-2j * np.pi * f * t), self.fs / BAUD)) ** 2) for f in (MARK, SPACE))
        if tone > 0.2 * np.mean(x ** 2): self.heard = self.t                    # speech and music put far less on the two tones
        if self.heard is None or self.t - self.heard < 3: return []
        self.heard = None
        out = alerts(self.buf, self.fs)
        if out: self.buf = self.buf[:0]
        return out


def decode(x, fs, fc_mhz):
    want = [f for f in CHANNELS if abs(f - fc_mhz) * 1e6 < fs / 2 - 8e3]
    if not want: return []
    C = dsp.Channeliser(x, fs); out = []
    for f in want:
        y, fo = C.channel((f - fc_mhz) * 1e6, 14e3, 25e3)
        out += [dict(a, freq=f) for a in alerts(dsp.discriminate(y, fo), fo)]
    return out
