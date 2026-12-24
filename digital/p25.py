"""P25 Phase 1 (TIA-102.BAAA): what most digital police and fire channels in North America use. Voice, who is talking, encryption
labels, and a trunked system's control channel.

On the air: a 48-bit sync, a network identifier (NAC and what follows), then a header, a stretch of nine voice frames, a control
message or a terminator. Every 36th symbol is a status symbol and is dropped. The two kinds of voice stretch alternate, one
carrying who is talking (link control) and one how it is encrypted; nothing is played before that has been read."""
import numpy as np
from . import imbe
from .fec import GF64, P25_10, crc16, golay_ext, nid_decode, to_bits, to_bytes, to_int, trellis_decode
from .symbols import FS, P25_RX, SPS, Symbols, Upsample, bits_of, dibits

NAME, LETTER = "P25", "p"
SYNC = {"any": "5575F5FF77FF"}
HDU, TDU, LDU1, TSDU, LDU2, PDU, TDULC = 0, 3, 5, 7, 10, 12, 15
SIZE = {HDU: 396, TDU: 72, LDU1: 864, LDU2: 864, TDULC: 216, TSDU: 360}   # symbols on the air, sync included; a TSDU can be shorter
VOICE = (0, 72, 164, 256, 348, 440, 532, 624, 712)                       # where things sit in a voice stretch, in symbols
EXTRA = (144, 236, 328, 420, 512, 604)
ALGS = {0x00: "Accordion", 0x01: "Baton", 0x02: "Firefly", 0x03: "Mayfly", 0x04: "Saville", 0x81: "DES", 0x83: "Triple DES", 0x84: "AES-256",
        0x85: "AES-128", 0x9F: "DES-XL", 0xA0: "DVI-XL", 0xA1: "DVP-XL", 0xAA: "ADP"}
CLEAR = 0x80


def hexbits(sym, par, lost):
    """Reed-Solomon over the 6-bit symbols -> bytes, or None. A code that corrects all it can fits noise too, so two symbols' worth of
    parity is always left over as a check."""
    if len(lost) > par - 2: return None
    r = GF64.decode(sym, par, lost)
    return to_bytes([b for h in r[0] for b in to_bits(h, 6)]) if r and 2 * r[1] - len(lost) <= par - 2 else None


PLAIN = np.array([b for h in GF64.encode([0] * 12 + [CLEAR >> 2] + [0] * 3, 8) for b in to_bits(P25_10.encode(h), 10)])


class Decoder:
    def __init__(self):
        self.s = Symbols(P25_RX, SYNC); self.at = 0.0; self.next = None; self.voice = imbe.Decoder(); self.up = Upsample()
        self.held = []; self.info = {}; self.ended = False; self.nacs = {}; self.heard = 0.0; self.odd = None

    def feed(self, d):
        self.s.feed(d); out = []
        while self._step(out): pass
        return np.concatenate(out) if out else np.zeros(0, np.int16)

    def _step(self, out):
        s = self.s; hit = None
        if self.next is not None:                                         # the next frame starts where the last one ends
            if not s.ready(self.next, 60): return False
            hit = s.find(self.next - 2.5, self.next + 2.5, 0.6); t = self.next; self.next = None
            if hit is None: self.at = t - 4; return True
        else:
            b = s.end - s.n - 4
            if b <= self.at: return False
            hit = s.find(self.at, b, 0.8)
            if hit is None: self.at = max(self.at, b - 8); return False
            if not s.ready(hit[0], 60): self.at = hit[0] - 4; return False
        t0, name, _ = hit; off, dev = s.scale(t0, name); self.at = t0 + 20 * SPS
        if dev <= 0: return True
        v = np.delete(s.read(t0 + 24 * SPS, 33, off, dev), 11); nid = nid_decode(to_int(bits_of(dibits(v))))
        if nid is None: return True
        nac, duid, _ = nid; n = SIZE.get(duid)
        if n is None: return True                                          # data packets: wait for the next sync
        if not s.ready(t0, n): self.next = t0; return False
        k = np.arange(n); lv = s.read(t0, n, off, dev)[k % 36 != 35][56:]
        self.nacs[nac] = self.nacs.get(nac, 0) + 1; self.info["nac"] = f"{max(self.nacs, key=self.nacs.get):03X}"
        if duid == TSDU: n = self._control(lv)
        elif duid == HDU: self._header(dibits(lv)); self.heard = t0 + SIZE[HDU] * SPS        # the voice after it is the same call
        elif duid in (LDU1, LDU2): self._ldu(dibits(lv), duid, t0, out)
        else: self._end(dibits(lv), duid)
        self.next = t0 + n * SPS
        return True

    # ---- voice ----
    def _ldu(self, d, duid, t0, out):
        if self.ended or t0 - self.heard > 0.5 * FS: self._fresh()          # it stopped, or faded long enough to be someone else
        self.heard = t0 + 864 * SPS; b = bits_of(d); sym, lost = [], []
        for i in range(24):
            p = EXTRA[i // 4] + 5 * (i % 4); r = P25_10.decode(to_int(b[2 * p:2 * p + 10]))
            if r is None: lost.append(i)
            sym.append(r[0] if r else 0)
        x = hexbits(sym, 12 if duid == LDU1 else 8, lost)
        if x is None and duid == LDU2:                                     # a call that isn't encrypted always sends the same 240 bits: known by sight,
            r = np.concatenate([b[2 * p + 10 * j:2 * p + 10 * j + 10] for p in EXTRA for j in range(4)])      # when half would differ by chance
            if (r != PLAIN).mean() < 0.25: self._crypt(CLEAR, 0)
        if x and duid == LDU1: self._link(x)
        elif x and any(x): self._crypt(x[9], to_int(to_bits(x[10], 8) + to_bits(x[11], 8)))
        self.info["voice_s"] = round(self.info.get("voice_s", 0) + 0.18, 2)
        if self.info.get("enc"): self.held = []; return
        self.held += [b[2 * p:2 * p + 144] for p in VOICE]
        if self.info.get("enc") is None:                                   # not known yet: keep it, and play it once it's known to be clear
            self.held = self.held[-45:]; return
        out += [self.up(self.voice.frame(f)) for f in self.held]; self.held = []

    def _header(self, d):
        self._fresh(); b = bits_of(d); sym, lost = [], []
        for i in range(36):
            r = golay_ext(to_int(b[18 * i:18 * i + 18]), 6)
            if r is None: lost.append(i)
            sym.append(r[0] if r else 0)
        x = hexbits(sym, 16, lost)
        if x and any(x):
            self._crypt(x[10], x[11] << 8 | x[12])
            if x[13] << 8 | x[14]: self.info["tg"] = x[13] << 8 | x[14]

    def _crypt(self, alg, key):
        """What a call says about its encryption. An algorithm that isn't in the standard's list has to be said twice: it may be a misread."""
        i = self.info; odd, self.odd = self.odd, None
        if alg == CLEAR: i["enc"] = False; i.pop("alg", None); i.pop("key", None); return
        if alg not in ALGS and (alg, key) != odd: self.odd = (alg, key); i.pop("enc", None); return      # until then nothing is played
        self.odd = (alg, key); i.update(enc=True, alg=ALGS.get(alg, f"algorithm {alg:02X}"), key=key)

    def _link(self, x):
        """Link control: who is talking to whom."""
        i = self.info; op = x[0] & 0x3F
        if x[0] & 0x80: i["enc"] = True; return                            # the message itself is encrypted
        if x[0] & 0x40 or x[1] not in (0, 1, 0x90) or op not in (0, 3) or x[1] == 0x90 and op: return
        if op == 0: i["tg"] = x[4] << 8 | x[5]
        else: i["to"] = int.from_bytes(x[3:6], "big")
        if x[2] & 0x80: i["emergency"] = True
        u = int.from_bytes(x[6:9], "big")
        if u:
            i["unit"] = u
            if u not in i.setdefault("units", []): i["units"].append(u)

    def _end(self, d, duid):
        if duid == TDULC:
            b = bits_of(d); sym, lost = [], []
            for i in range(12):
                r = golay_ext(to_int(b[24 * i:24 * i + 24]), 12); v = r[0] if r else 0; sym += [v >> 6, v & 63]
                if r is None: lost += [2 * i, 2 * i + 1]
            x = hexbits(sym, 12, lost)
            if x and any(x): self._link(x)
        self.held = []; self.ended = True                                  # speech still held never said whether it was encrypted

    def _fresh(self):
        """A new transmission: whether it's encrypted has to be learnt again."""
        for k in ("enc", "alg", "key"): self.info.pop(k, None)
        self.held = []; self.ended = False; self.odd = None; self.voice.reset()

    # ---- control channel ----
    def _control(self, lv):
        """Up to three trunking messages; -> how long the frame was, in symbols."""
        i = self.info; n = 0
        for k in range(3):
            m = trellis_decode(lv[98 * k:98 * k + 98]); n = k + 1
            if crc16(m[:10]) != m[10] << 8 | m[11]: continue
            i["control"] = True; self.ended = True; op = m[0] & 0x3F; a = int.from_bytes(m[2:10], "big")
            if not m[0] & 0x40 and m[1] in (0, 1):
                if op == 0x3B: i["system"] = f"{a >> 36 & 0xFFFFF:05X}-{a >> 24 & 0xFFF:03X}"
                elif op == 0x3A: i["site"] = f"{a >> 32 & 0xFF}-{a >> 24 & 0xFF}"
                elif op in (0x34, 0x3D): i.setdefault("bands", {})[a >> 60] = ((a & 0xFFFFFFFF) * 5e-6, (a >> 32 & 0x3FF) * 125e-6)
                elif op == 0x00: self._grant(a >> 24 & 0xFFFF, a >> 40 & 0xFFFF, a & 0xFFFFFF, bool(a >> 56 & 0x40))
                elif op == 0x02:
                    for tg, ch in ((a >> 32 & 0xFFFF, a >> 48 & 0xFFFF), (a & 0xFFFF, a >> 16 & 0xFFFF)): self._grant(tg, ch)
            if m[0] & 0x80: break
        return (180, 288, 360)[n - 1]

    def _grant(self, tg, ch, unit=None, enc=None):
        G = self.info.setdefault("grants", {}); g = G.setdefault(tg, {}); b = self.info.get("bands", {}).get(ch >> 12)
        if b: g["mhz"] = round(b[0] + (ch & 0xFFF) * b[1], 5)
        if unit: g["unit"] = unit
        if enc is not None: g["enc"] = enc
        while len(G) > 40: G.pop(next(iter(G)))
