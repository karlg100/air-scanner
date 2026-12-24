"""ACARS: text messages between airliners and the ground around 131 MHz (ARINC 618). AM, with MSK at 2400 baud in the audio:
1200 Hz for a changed bit, 2400 Hz for the same bit again. Characters have 7 bits and odd parity, a block ends in a CRC-16."""
import re
import numpy as np
from . import dsp

CHANNELS = (129.125, 129.35, 129.45, 129.525, 129.9, 130.025, 130.425, 130.45, 131.125, 131.425, 131.45, 131.475, 131.525, 131.55, 131.725, 131.825,
            136.65, 136.7, 136.75, 136.8, 136.85)
RANGES = [(129.1, 131.85), (136.64, 136.86)]
BAUD, BW, FS_AUDIO = 2400.0, 9e3, 24e3
PART = 128                        # bits over which phase and timing are taken as constant
HEAD = "".join(format(c, "08b")[::-1] for c in (0x16, 0x16, 0x01))         # SYN SYN SOH, parity included, lowest bit first
KIND = {"_\x7f": "acknowledgement", "_d": "acknowledgement", "Q0": "link test", "QA": "left the gate", "QB": "took off", "QC": "landed", "QD": "at the gate",
        "QE": "left the gate", "QF": "took off", "QG": "left the gate", "QH": "left the gate", "QK": "landed", "QL": "arrival", "QM": "arrival", "QN": "diverting",
        "QP": "left the gate", "QQ": "took off", "QR": "landed", "QS": "at the gate", "QT": "left the gate", "H1": "flight computer", "SA": "link status", "SQ": "ground station",
        "5U": "weather request", "B1": "ocean clearance request", "B2": "ocean clearance reply", "B3": "departure clearance request", "A3": "departure clearance",
        "B9": "airport information request", "A9": "airport information", "AA": "controller message", "BA": "controller message", "C1": "printer", "54": "voice call request"}


def _crc(b):
    c = 0
    for v in b: c = (c >> 8) ^ int(dsp._CRC[(c ^ v) & 0xFF])
    return c


def soft_bits(a, fs):
    """MSK in audio samples `a` -> (soft bits, + is 1 or all of them upside down; seconds of the first one)."""
    sps = fs / BAUD; n = int(len(a) / sps) - 2
    if n < 40: return np.zeros(0), 0.0
    t = np.arange(len(a)) / fs; k = np.arange(-int(sps), int(sps) + 1); h = np.cos(np.pi * k / (2 * sps))
    z = np.convolve((a - a.mean()) * np.exp(-2j * np.pi * 1800 * t), h, "same")
    turn = (-1j) ** (np.arange(n) % 4); steps = np.arange(8) / 8 * sps
    V = np.array([z[np.round(sps + s + np.arange(n) * sps).astype(int).clip(0, len(z) - 1)] * turn for s in steps])       # at 8 timings
    out = np.empty(n); last = None
    for i in range(0, n, PART):
        j = slice(max(0, i - PART // 4), min(n, i + PART + PART // 4)); q = (V[:, j] ** 2).sum(1); b = int(np.argmax(np.abs(q)))
        ph = np.angle(q[b]) / 2
        if last is not None: ph += np.pi * round((last - ph) / np.pi)      # the half turn stays as it was
        last = ph; out[i:i + PART] = (V[b, i:i + PART] * np.exp(-1j * ph)).real
    return out, sps / fs


def _repair(b, crc_end):
    """A block whose CRC is right, after putting right up to two characters with wrong parity."""
    if _crc(b) == 0: return b
    bad = [i for i in range(crc_end) if bin(b[i]).count("1") % 2 == 0]
    if not 1 <= len(bad) <= 2: return None
    for m in range(8 ** len(bad)):
        c = bytearray(b)
        for i in bad: c[i] ^= 1 << (m & 7); m >>= 3
        if _crc(c) == 0: return bytes(c)
    return None


def blocks(soft):
    """[(first bit, block from mode to the end character)] with a correct CRC."""
    out = []; s = (soft > 0).astype(np.int8)
    for flip in (0, 1):
        bits = s ^ flip
        for at in dsp.find(bits, HEAD, 2):
            at = int(at) + 24; by = np.packbits(bits[at:at + 8 * (len(bits[at:]) // 8)][:8 * 250], bitorder="little").tobytes()
            for n in range(12, len(by) - 2):                                 # up to ETX or ETB, one wrong bit allowed
                if bin(by[n] ^ 0x83).count("1") > 1 and bin(by[n] ^ 0x97).count("1") > 1: continue
                b = _repair(by[:n + 3], n + 1)
                if b: out.append((at, bytes(c & 127 for c in b[:-3]))); break
    return out


def from_audio(a, fs):
    """[(seconds, message)] in the audio of one channel."""
    s, t0 = soft_bits(np.asarray(a, np.float64), fs)
    return [(t0 + at / BAUD, m) for at, b in blocks(s) for m in [message(b)] if m]


def decode(x, fs, fc_mhz):
    want = [f for f in CHANNELS if abs(f - fc_mhz) * 1e6 < fs / 2 * 0.98 - BW / 2]
    if not want: return []
    C = dsp.Channeliser(x, fs); out = []
    for f in want:
        y, fo = C.channel((f - fc_mhz) * 1e6, BW, FS_AUDIO)
        for a, b in dsp.bursts(y, fo, 0.05):
            a = max(0, a - int(0.01 * fo))
            for t, m in from_audio(np.abs(y[a:b + int(0.01 * fo)]), fo): out.append(dict(m, freq=f, t=round(a / fo + t, 3)))
    return out


def _place(text):
    m = re.search(r"([NS])(\d\d)(\d\d)(\d),?([EW])(\d{3})(\d\d)(\d)(?!\d)", text)          # N38338W121179: degrees, minutes, tenths
    if not m or int(m[3]) > 59 or int(m[7]) > 59: return {}
    la, lo = int(m[2]) + int(m[3] + m[4]) / 600, int(m[6]) + int(m[7] + m[8]) / 600
    return dict(lat=round(-la if m[1] == "S" else la, 4), lon=round(-lo if m[5] == "W" else lo, 4)) if la <= 90 and lo <= 180 else {}


def message(b):
    """Fields of a block: mode, address (7), acknowledgement, label (2), block id, then the text."""
    s = b.decode("latin-1"); reg = s[1:8].strip("."); label = s[9:11]; down = s[11:12].isdigit()
    text = s[13:] if s[12:13] == "\x02" else ""; out = dict(model="ACARS", label=label.replace("\x7f", "?"), direction="from the aircraft" if down else "to the aircraft")
    if not re.fullmatch(r"[A-Z0-9-]*", reg): return None
    if down and re.fullmatch(r"[A-Z]\d\d[A-Z][A-Z0-9]{2}\d[0-9A-Z]{3}", text[:10]): out.update(flight=text[4:6] + text[6:10].lstrip("0")); text = text[10:]
    text = re.sub(r"[^\x20-\x7e\n]+", "", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
    kind = KIND.get(label); out.update(id=reg or "ground", kind_of=kind, text=text, **_place(text)); out = {k: v for k, v in out.items() if v not in (None, "")}
    who = " ".join(v for v in (f"flight {out['flight']}" if "flight" in out else "", f"({reg})" if reg and "flight" in out else reg) if v) or "ground station"
    out["summary"] = f"{who}, {out['direction']}: {kind or 'message'}" + (f": {' '.join(text.split())[:120]}" if text else "")
    return out


def modulate(b, fs, lead=64):
    """Audio of one block (mode to end character, 7-bit), -1..1. For tests."""
    par = lambda c: c | (0 if bin(c).count("1") % 2 else 128)
    b = bytes(par(c) for c in b); c = _crc(b); b = bytes([0xAB, 0x2A, 0x16, 0x16, 0x01]) + b + bytes([c & 255, c >> 8, 0x7F])
    bits = np.concatenate((np.ones(lead, int), np.unpackbits(np.frombuffer(b, np.uint8), bitorder="little")))
    f = np.where(np.concatenate(([1], bits[1:] == bits[:-1])), 2400.0, 1200.0)
    k = (np.arange(int(len(bits) * fs / BAUD)) * BAUD / fs).astype(int).clip(0, len(bits) - 1)
    return np.sin(2 * np.pi * np.cumsum(f[k]) / fs)
