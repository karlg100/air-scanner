"""DMR (ETSI TS 102 361): business, utility and some public-safety radio. Two calls share a channel in 30 ms turns (slots).

Reads the colour code, talkgroup, radio numbers, encryption and what a trunked system's control channel says about itself. The
speech itself stays silent: its codec, AMBE+2, is patented in the US until May 2028. Every 60 ms a slot sends one burst of 132
symbols with a sync or signalling in the middle; between a repeater's bursts, 12 more symbols say which slot comes next."""
import numpy as np
from .fec import DMR_7, GF256, QR16, bptc_decode, crc16, emb_lc_decode, golay_ext, to_bytes, to_int
from .symbols import DMR_RX, FS, SPS, Symbols, bits_of, dibits

NAME, LETTER = "DMR", "m"
SYNC = {"base voice": "755FD7DF75F7", "base data": "DFF57D75DF5D", "radio voice": "7F7D5DD57DFD", "radio data": "D5D7F77FD757",
        "direct voice 1": "5D577F7757FF", "direct data 1": "F7FDD5DDFD55", "direct voice 2": "7DFFD5F55D5F", "direct data 2": "D7557F5FF7F5"}
TURN = 288                                       # symbols between one slot's bursts
PI, HEAD, END, CSBK = 0, 1, 2, 3                 # data burst types
WHO = ("slot", "tg", "to", "unit", "units", "enc", "alg", "emergency")       # belongs to one slot's call, not to the channel
ALGS = {0x01: "RC4", 0x02: "DES", 0x04: "AES-128", 0x05: "AES-256", 0x21: "RC4", 0x22: "DES", 0x24: "AES-128", 0x25: "AES-256"}


class Decoder:
    def __init__(self):
        self.s = Symbols(DMR_RX, SYNC); self.at = 0.0; self.info = {"voice": "no codec"}; self.ended = False
        self.todo = []                           # voice bursts to come: (place of the middle, which of B-F, slot state, offset, deviation)
        self.slots = {}; self.ccs = {}; self.shown = None; self.shown_at = 0.0      # shown: the slot whose call info describes

    def feed(self, d):
        self.s.feed(d)
        while self._step(): pass
        return np.zeros(0, np.int16)

    def _step(self):
        s = self.s; end = s.end - s.n - 80 * SPS                            # a burst runs on for 78 symbols after its sync starts
        if self.todo and self.todo[0][0] <= end:
            t, k, st, off, dev = self.todo.pop(0); self._embedded(bits_of(dibits(s.read(t, 24, off, dev))), k, st, t); return True
        if end <= self.at: return False
        hit = s.find(self.at, end, 0.82)
        if hit is None: self.at = max(self.at, end - 8); return False
        t0, name, _ = hit; off, dev = s.scale(t0, name); self.at = t0 + 100 * SPS
        a = t0 - 66 * SPS                                                   # from the CACH before the burst
        if dev <= 0 or a < s.base + 2: return True
        b = bits_of(dibits(s.read(a, 144, off, dev)))
        slot = int(name[-1]) if name[-1] in "12" else None
        if name.startswith("base"):
            r = DMR_7.decode(to_int(b[[0, 4, 8, 12, 14, 18, 22]])); slot = 1 + (r[0] >> 2 & 1) if r else None
        st = self.slots.setdefault(slot, {"lc": {}, "who": {"slot": slot} if slot else {}})
        if "voice" in name:
            self._talking(st, t0, 0.06); self.todo = [x for x in self.todo if x[2] is not st]
            self.todo += [(t0 + k * TURN * SPS, k, st, off, dev) for k in range(1, 6)]; self.todo.sort(key=lambda x: x[0])
        else: self._data(b[24:], st, t0)
        return True

    def _talking(self, st, t, secs):
        """A slot is sending speech. With calls in both, the first stays the one shown until it ends or goes quiet."""
        if self.shown is not st:
            if self.shown and not self.ended and t - self.shown_at < 0.5 * FS: return
            self.shown = st
        i = self.info; self.ended = False; self.shown_at = t; i["voice_s"] = round(i.get("voice_s", 0) + secs, 2); self._show(st)

    def _show(self, st):
        if self.shown is not st: return
        for k in WHO: self.info.pop(k, None)
        self.info.update(st["who"])

    def _colour(self, cc):
        self.ccs[cc] = self.ccs.get(cc, 0) + 1; self.info["cc"] = max(self.ccs, key=self.ccs.get)

    # ---- the signalling inside voice bursts ----
    def _embedded(self, b, k, st, t):
        r = QR16.decode(to_int(np.r_[b[:8], b[40:]]))
        if r is None: st["lc"] = {}; return
        cc = r[0] >> 3; self._colour(cc); self._talking(st, t, 0.06)
        if k <= 4: st["lc"][k] = b[8:40]
        if k == 4:
            L, st["lc"] = st["lc"], {}
            x = emb_lc_decode(np.concatenate([L[j] for j in range(1, 5)])) if len(L) == 4 else None
            if x and any(x): self._link(x, st)

    # ---- data bursts: headers, terminators, control messages ----
    def _data(self, b, st, t):
        r = golay_ext(to_int(np.r_[b[98:108], b[156:166]]), 8)
        if r is None: return
        cc, kind = r[0] >> 4, r[0] & 15; self._colour(cc)
        if kind not in (PI, HEAD, END, CSBK): return
        x = bptc_decode(np.r_[b[:98], b[166:]])
        if x is None: return
        m = to_bytes(x[0])
        if kind in (HEAD, END):
            mask = 0x96 if kind == HEAD else 0x99; r = GF256.decode(list(m[:9]) + [v ^ mask for v in m[9:]], 3)
            if r is None or r[1] or not any(m[:9]): return
            if kind == HEAD:
                for k in ("enc", "alg", "emergency"): st["who"].pop(k, None)
                self._talking(st, t, 0)
            self._link(m[:9], st)
            if kind == END and self.shown in (st, None): self.ended = True
        elif kind == PI and crc16(m[:10]) ^ 0x6969 == m[10] << 8 | m[11]:
            st["who"].update(enc=True, alg=ALGS.get(m[0], f"algorithm {m[0]:02X}")); self._show(st)
        elif kind == CSBK and crc16(m[:10]) ^ 0xA5A5 == m[10] << 8 | m[11]: self._control(m)

    def _link(self, x, st):
        """Link control: who is talking to whom."""
        i = st["who"]; op = x[0] & 0x3F
        if x[0] & 0x80 or op not in (0, 3) or x[1] not in (0, 0x10): return
        to, u = int.from_bytes(x[3:6], "big"), int.from_bytes(x[6:9], "big")
        i["to" if op else "tg"] = to; i.pop("tg" if op else "to", None)
        if x[2] & 0x80: i["emergency"] = True
        if x[2] & 0x40: i["enc"] = True
        elif not i.get("alg"): i["enc"] = False
        if u:
            i["unit"] = u
            if u not in i.setdefault("units", []): i["units"].append(u)
        if self.shown is None: self.shown = st                              # only the end of a call was heard
        self._show(st)

    def _control(self, m):
        i = self.info; op, maker = m[0] & 0x3F, m[1]
        if m[0] & 0x40: return
        if maker == 0 and op in (25, 40):                                   # Tier III: the control channel naming its system
            i.update(control=True, system=f"Tier III {m[5] << 8 | m[6]:04X}"); self.ended = True
        elif maker == 0 and op in (48, 49, 50, 51, 52):
            G = i.setdefault("grants", {}); G[int.from_bytes(m[4:7], "big")] = {"unit": int.from_bytes(m[7:10], "big")}; i["control"] = True
            while len(G) > 40: G.pop(next(iter(G)))
        elif maker == 0x10 and op in (0x3E, 0x3B): i.update(system="Capacity Plus" if op == 0x3E else "Capacity Max")
        elif maker == 0x06 and op in (1, 3): i.update(control=True, system="Connect Plus")
