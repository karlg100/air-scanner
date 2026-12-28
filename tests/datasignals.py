"""Makes the signals the data decoders are tested on: bits, tones and FM as a transmitter would send them."""
import struct
import numpy as np
from datamodes import dsp, lora, same, sonde, pager, tpms


def fm(freq_hz, fs, amp=1.0):
    return (amp * np.exp(2j * np.pi * np.cumsum(freq_hz) / fs)).astype(np.complex64)


def on_air(sig, fs, offset_hz, snr_db, bw, before=0.3, after=0.3, seed=1):
    """The signal at an offset in noise; snr_db is measured in `bw` Hz."""
    rng = np.random.default_rng(seed); a, b = int(before * fs), int(after * fs); n = a + len(sig) + b
    p = float(np.mean(np.abs(sig) ** 2)) / 10 ** (snr_db / 10) * fs / bw
    x = (rng.normal(size=n) + 1j * rng.normal(size=n)) * np.sqrt(p / 2)
    x[a:a + len(sig)] += sig * np.exp(2j * np.pi * offset_hz / fs * np.arange(len(sig)))
    return x.astype(np.complex64)


def nrz(bits, baud, fs, smooth=0.0):
    n = int(len(bits) * fs / baud); s = np.asarray(bits, float)[np.minimum((np.arange(n) * baud / fs).astype(int), len(bits) - 1)] * 2 - 1
    return dsp.movavg(s, smooth * fs / baud) if smooth else s


def tones(bits, baud, fs, mark, space):
    f = np.where(nrz(bits, baud, fs) > 0, mark, space)
    return np.sin(2 * np.pi * np.cumsum(f) / fs)


def hdlc(frame, flags=(30, 4)):
    """Bytes -> NRZI-coded bits with check bytes, stuffing and flags."""
    c = 0xFFFF
    for v in frame: c = (c >> 8) ^ int(dsp._CRC[(c ^ v) & 0xFF])
    b = np.unpackbits(np.frombuffer(frame + struct.pack("<H", c ^ 0xFFFF), np.uint8), bitorder="little")
    s = "01111110" * flags[0] + "".join(map(str, b)).replace("11111", "111110") + "01111110" * flags[1]
    out, level = [], 1
    for ch in s:
        if ch == "0": level ^= 1
        out.append(level)
    return np.array(out, np.uint8)


def ax25(src, dest, info, via=()):
    def call(c, last=0):
        n, _, s = c.partition("-")
        return bytes(ord(ch) << 1 for ch in n.ljust(6)) + bytes([0x60 | int(s or 0) << 1 | last])
    A = [dest, src, *via]
    return b"".join(call(c, i == len(A) - 1) for i, c in enumerate(A)) + b"\x03\xf0" + info.encode("latin-1")


def aprs(frame, fs, dev=3000.0):
    return fm(dev * tones(hdlc(frame), 1200, fs, 1200, 2200), fs)


def ais(payload, fs):
    """An AIVDM payload (six-bit armour) as a GMSK burst."""
    v = [ord(c) - 48 for c in payload]; bits = "".join(format(x - 8 if x > 40 else x, "06b") for x in v)
    bits = bits[:len(bits) // 8 * 8]; fr = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    s = dsp.movavg(nrz(np.r_[np.tile([0, 0, 1, 1], 6), hdlc(fr, (1, 1))], 9600, fs), 0.6 * fs / 9600)
    return fm(2400.0 * s, fs)


def same_audio(header, fs, times=3):
    b = np.unpackbits(np.frombuffer(b"\xab" * 16 + header.encode(), np.uint8), bitorder="little")
    one = np.r_[tones(b, same.BAUD, fs, same.MARK, same.SPACE), np.zeros(int(fs))]
    return np.tile(one, times)


def rs41_frame(serial="V1234567", lat=40.1, lon=-100.5, height=12000.0, climb=5.0, east=20.0, north=0.0, number=4321, battery=2.8):
    import math
    a, o = math.radians(lat), math.radians(lon); e2 = 6.69437999014e-3; n = 6378137 / math.sqrt(1 - e2 * math.sin(a) ** 2)
    X = ((n + height) * math.cos(a) * math.cos(o), (n + height) * math.cos(a) * math.sin(o), (n * (1 - e2) + height) * math.sin(a))
    V = (-math.sin(o) * east - math.sin(a) * math.cos(o) * north + math.cos(a) * math.cos(o) * climb,
         math.cos(o) * east - math.sin(a) * math.sin(o) * north + math.cos(a) * math.sin(o) * climb, math.cos(a) * north + math.sin(a) * climb)
    block = lambda k, d: bytes([k, len(d)]) + d + struct.pack("<H", sonde.crc16(d))
    f = bytes.fromhex("8635F44093DF1A60") + bytes(48) + b"\x0f"
    f += block(0x79, struct.pack("<H", number) + serial.encode() + bytes([int(round(battery * 10))]) + bytes(29))
    f += block(0x7A, bytes(42)) + block(0x7C, struct.pack("<HI", 2400, 432000000) + bytes(24)) + block(0x7D, bytes(89))
    f += block(0x7B, struct.pack("<3i", *(int(round(v * 100)) for v in X)) + struct.pack("<3h", *(int(round(v * 100)) for v in V)) + bytes([9, 5, 12]))
    f += block(0x76, bytes(sonde.LEN - len(f) - 4))
    return f


def rs41(frames, fs):
    b = b"".join(bytes(v ^ sonde.MASK[k % 64] for k, v in enumerate(f)) for f in frames)
    bits = np.unpackbits(np.frombuffer(b, np.uint8), bitorder="little")
    gap = np.tile([0, 1], 200); L = sonde.LEN * 8
    s = np.concatenate([np.r_[gap, bits[i:i + L]] for i in range(0, len(bits), L)])
    return fm(2400.0 * nrz(s, 4800, fs, 0.6), fs)


def pocsag(pages, baud, fs, dev=4500.0, batches=2):
    """pages: [(pager number, function, [20-bit message words])]"""
    W = [pager.IDLE] * (16 * batches)
    for cap, fn, msg in pages:
        k = next(i for i in range((cap & 7) * 2, len(W), 16) if W[i] == pager.IDLE)
        W[k] = dsp.bch_make((cap >> 3) << 2 | fn)
        for j, m in enumerate(msg): W[k + 1 + j] = dsp.bch_make(1 << 20 | m)
    bits = "10" * 288 + "".join(dsp.bits_of(pager.SYNC, 32) + "".join(dsp.bits_of(w, 32) for w in W[i:i + 16]) for i in range(0, len(W), 16))
    return fm(-dev * nrz([int(c) for c in bits], baud, fs, 0.2), fs)


def flex(cycle, frame, fs, code=0x870C, dev=4800.0):
    v = cycle << 4 | frame << 8; v |= (15 - sum(v >> k & 15 for k in (4, 8, 12, 16)) - (v >> 20)) & 15
    fiw = dsp.bch_make(int(dsp.bits_of(v, 21)[::-1], 2)) ^ 0xFFFFFFFF
    s = "10" * 480 + dsp.bits_of(code, 16) + dsp.bits_of(pager.FLEX_MARK, 32) + dsp.bits_of(code ^ 0xFFFF, 16) + "10" * 8 + dsp.bits_of(fiw, 32) + "10" * 1200
    return fm(-dev * nrz([int(c) for c in s], 1600, fs, 0.2), fs)


def lora_symbols(payload, sf, cr):
    """The symbols of a packet with a header and a CRC."""
    nib = [len(payload) >> 4, len(payload) & 15, cr << 1 | 1]; k = lora._check(nib); nib += [k >> 4, k & 15]; c = lora.crc16(payload)
    nib += [n for v in [v ^ lora._WHITE[i] for i, v in enumerate(payload)] + [c & 255, c >> 8] for n in (v & 15, v >> 4)]; S = []
    while nib:
        head = not S; rows, w = (sf - 2, 8) if head else (sf, 4 + cr); block = (nib[:rows] + [0] * rows)[:rows]; nib = nib[rows:]; B = []
        for v in block:
            d = [v >> i & 1 for i in range(4)]; p = [d[0] ^ d[1] ^ d[2], d[1] ^ d[2] ^ d[3], d[0] ^ d[1] ^ d[3], d[0] ^ d[2] ^ d[3]]
            B.append(d + (p[:w - 4] if w > 5 else [sum(d) & 1]))
        for i in range(w):
            x = sum(B[(i - j - 1) % rows][i] << (rows - 1 - j) for j in range(rows)); y = 0
            while x: y ^= x; x >>= 1
            S.append((y * 4 + 1 if head else y + 1) % (1 << sf))
    return S


def lora_packet(payload, sf, bw, fs, sync=0x2B, cr=1, ppm=0.0):
    """A packet at baseband; ppm: how fast the sender's crystal runs, which stretches the chirps."""
    n = 1 << sf; r = fs / bw / (1 + ppm * 1e-6)
    K = [(0, 1)] * 8 + [((sync >> 4) * 8, 1), ((sync & 15) * 8, 1)] + [(0, -1)] * 3 + [(k, 1) for k in lora_symbols(payload, sf, cr)]
    E = np.r_[0, np.cumsum([n] * 12 + [n / 4] + [n] * (len(K) - 13))]; c = np.arange(int(E[-1] * r)) / r; i = np.clip(np.searchsorted(E, c, "right") - 1, 0, len(K) - 1)
    k, up = np.array(K).T[:, i]; f = ((c - E[i] + k) % n / n - 0.5) * up
    return fm(f * bw * (1 + ppm * 1e-6), fs)


def tire(fs, sensor=0x0123456, pressure=126, temp=41, flags=0x10, chip=100.9e-6, dev=40e3, first=-1):
    """One packet of a PMV-107J tire pressure sensor. Checked against rtl_433."""
    v = (sensor << 30 | flags << 24 | pressure << 16 | (pressure ^ 255) << 8 | temp).to_bytes(8, "big"); v = int.from_bytes(v + bytes([tpms.crc8(v)]), "big")
    c = [first] * 6 + [-first] * 6 + [first] * 2
    for b in format(v, "066b"): c.append(-c[-1]); c.append(c[-1] if b == "1" else -c[-1])
    c += [-c[-1]] * 2                                               # a tone after the last bit, without which rtl_433 drops it
    return fm(nrz([k > 0 for k in c], 1 / chip, fs) * dev, fs)


def toyota(fs, sensor=0xF1234567, psi=31.25, temp=12, state=0, chip=49.63e-6, dev=23.8e3, first=-1):
    """One packet of a PMV-C210 tire pressure sensor. Checked against rtl_433."""
    p = int((psi + 7) * 4); v = (sensor << 32 | (state >> 7) << 31 | p << 23 | (temp + 40) << 15 | (state & 127) << 8 | p ^ 255).to_bytes(8, "big")
    c = [first if k == "0" else -first for k in "01010101001111"]
    for b in v + bytes([tpms.crc8(v, 0x07, 0x80)]):
        for k in dsp.bits_of(b, 8): c.append(-c[-1]); c.append(c[-1] if k == "1" else -c[-1])
    c += [-c[-1]] * 2
    return fm(nrz([k > 0 for k in c], 1 / chip, fs) * dev, fs)


def ford(fs, sensor=0x89ABCDEF, psi=31.5, temp=None, flags=0x46, chip=52.0e-6, dev=33.4e3):
    """One packet of a Ford tire pressure sensor. Checked against rtl_433."""
    v = sensor.to_bytes(4, "big") + bytes([int(psi * 4) & 255, 0x85 if temp is None else temp + 56, flags]); v += bytes([sum(v) & 255])
    c = "01" * 15 + "10" + "".join("10" if k == "1" else "01" for b in v for k in dsp.bits_of(b, 8)) + "11"
    return fm(nrz([k == "1" for k in c], 1 / chip, fs) * dev, fs)
