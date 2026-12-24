"""Pictures sent as audio tones: HF weather fax (WEFAX) and slow-scan TV (SSTV). numpy only.

Both put brightness on a tone between 1500 Hz (black) and 2300 Hz (white); SSTV syncs on 1200 Hz. ToneFreq tracks that
tone's frequency from the demodulated audio (audio.Demodulator output, 31.25 kHz): mix 1900 Hz down to 0, filter, and
take the phase step per sample.

  WEFAX (120 lines/min, IOC 576: 1809 pixels a line): a 300 Hz start tone (black/white at 300 Hz), ~30 s of phasing
  lines (a short pulse at the line start, which sets the left edge), the chart, a 450 Hz stop tone. Received in USB
  with the dial 1.9 kHz below the assigned frequency.
  SSTV: the VIS header names the mode (leader 1900 Hz, start bit 1200, 7 bits + parity at 30 ms: 1100 = 1, 1300 = 0),
  then lines in that mode's timing. Martin, Scottie, Robot 36 and PD modes. Each line is re-anchored on its 1200 Hz
  sync, so a clock that's a little off doesn't slant the picture.

Images grow line by line into PNG files (data/images/<id>.png with <id>.json beside it).
"""
import json, os, struct, time, zlib
import numpy as np

import audio

FS_IN = audio.FS_AUDIO                 # 31250 Hz audio in
DEC = 4
FS = FS_IN / DEC                       # 7812.5 tone-frequency samples per second


# ---------------- tone frequency ----------------
class ToneFreq:
    """Audio (int16 or float) -> instantaneous tone frequency (Hz) at FS, and its level."""
    def __init__(self, center=1900.0, cut=1150.0):
        self.c = center; self.n = 0
        self.lp = audio.DecimFIR(audio.lowpass(cut, FS_IN, 101), DEC)
        self.prev = np.complex64(1)

    def __call__(self, a):
        a = np.asarray(a, np.float32) / 32768.0
        ph = (-2 * np.pi * self.c / FS_IN) * (np.arange(len(a), dtype=np.float64) + self.n)
        self.n = (self.n + len(a)) % 1_000_000_000
        z = self.lp((a * (np.cos(ph) + 1j * np.sin(ph))).astype(np.complex64))
        if not len(z): return np.zeros(0, np.float32), np.zeros(0, np.float32)
        zz = np.concatenate([[self.prev], z]); self.prev = z[-1]
        f = self.c + np.angle(zz[1:] * np.conj(zz[:-1])) * FS / (2 * np.pi)
        return f.astype(np.float32), np.abs(z).astype(np.float32)


def lum(f):
    """Tone frequency -> 0..255 (1500 Hz black, 2300 Hz white)."""
    return np.clip((np.asarray(f) - 1500.0) * (255.0 / 800.0), 0, 255)


# ---------------- PNG (no imaging library on the Pi) ----------------
def png(rows, rgb=False):
    """rows: uint8 array (h, w) or (h, w, 3). -> PNG bytes"""
    a = np.ascontiguousarray(rows, np.uint8)
    h, w = a.shape[:2]
    raw = b"".join(b"\x00" + a[i].tobytes() for i in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if rgb else 0, 0, 0, 0)) + \
          chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def write_png(path, rows, rgb=False):
    """Written atomically (readers never see half a file)."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as f: f.write(png(rows, rgb))
    os.replace(tmp, path)


class ImageSink:
    """One picture being received: rows accumulate, the PNG and its JSON are rewritten every few seconds."""
    def __init__(self, folder, sid, n, kind, label, mhz, width, rgb=False, extra=None):
        os.makedirs(folder, exist_ok=True)
        self.id = f"{sid}-{n}"; self.path = os.path.join(folder, self.id + ".png"); self.meta_path = os.path.join(folder, self.id + ".json")
        self.rows = []; self.rgb = rgb; self.width = width; self.t_save = 0.0
        self.meta = dict(id=self.id, session=sid, kind=kind, label=label, mhz=mhz, width=width, started=time.time(),
                         state="receiving", lines=0, file=self.id + ".png", **(extra or {}))
        self.save(force=True)

    def add(self, row):
        self.rows.append(np.asarray(row, np.uint8)); self.save()

    def save(self, force=False, state=None):
        if state: self.meta["state"] = state
        if not force and time.time() - self.t_save < 4: return
        self.t_save = time.time()
        self.meta.update(lines=len(self.rows), updated=time.time())
        if self.rows: write_png(self.path, np.stack(self.rows), self.rgb)
        tmp = self.meta_path + ".tmp"
        with open(tmp, "w") as f: json.dump(self.meta, f)
        os.replace(tmp, self.meta_path)

    def done(self, state="done", **kw):
        self.meta.update(ended=time.time(), **kw); self.save(force=True, state=state)


def _tone_share(f, hz, fs=FS):
    """How much of the brightness signal's variation is a `hz` tone (0..1): WEFAX start (300) and stop (450) tones."""
    x = f - f.mean()
    if len(x) < 64 or not x.any(): return 0.0
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2; fr = np.fft.rfftfreq(len(x), 1 / fs)
    band = np.abs(fr - hz) <= 8
    return float(S[band].sum() / max(S[fr > 20].sum(), 1e-12))


# ---------------- WEFAX ----------------
class Wefax:
    """120 LPM, IOC 576 weather fax. Feed tone frequencies (ToneFreq at FS); pictures go to ImageSinks."""
    WIDTH = 1809
    LINE_S = 0.5

    def __init__(self, folder, sid, mhz, free_run=False, on_done=None):
        self.folder, self.sid, self.mhz = folder, sid, mhz
        self.buf = np.zeros(0, np.float32); self.pos = 0.0           # pos: next line start within buf (fractional)
        self.state = "idle"; self.n = 0; self.img = None; self.phase_lines = []; self.offset = 0
        self.free_run = free_run; self.fax_like = 0.0; self.on_done = on_done
        self.spl = self.LINE_S * FS
        self.tone_t = 0.0; self.hist = np.zeros(0, np.float32); self.t = 0; self.hold = 0

    def feed(self, f):
        self.buf = np.concatenate([self.buf, f])
        self.hist = np.concatenate([self.hist, f])[-int(FS):]; self.t += len(f)
        # start / stop tones, judged on the last second
        if len(self.hist) >= int(FS):
            last = self.hist
            start, stop = _tone_share(last, 300), _tone_share(last, 450)
            in_band = float(np.mean((last > 1400) & (last < 2400)))
            if start > 0.35 and self.state in ("idle", "image", "free"):
                if self.state != "idle": self._finish("done")
                self.state = "start"; self.tone_t = time.time()
            elif self.state == "start" and start < 0.15:
                self.state = "phasing"; self.phase_lines = []; self.buf = self.buf[-int(FS * 0.2):]; self.pos = 0.0
            elif stop > 0.35 and self.state in ("image", "phasing", "free"):
                if self.img: del self.img.rows[-2:]                      # the stop tone heard before it was recognised
                self._finish("done"); self.state = "idle"
            self.fax_like = 0.9 * self.fax_like + 0.1 * in_band
            if self.state == "idle" and self.free_run and self.fax_like > 0.8 and self.t > self.hold and max(start, stop) < 0.1:
                self._open(aligned=False); self.state = "free"
        if self.state in ("phasing", "image", "free"): self._lines()
        else: self.buf = self.buf[-int(2 * FS):]; self.pos = 0.0

    def _open(self, aligned):
        self.n += 1
        self.img = ImageSink(self.folder, self.sid, self.n, "wefax", "Weather fax", self.mhz, self.WIDTH,
                             extra=dict(mode="WEFAX 120/576", aligned=aligned))

    def _lines(self):
        x = np.arange(self.WIDTH) * (self.spl / self.WIDTH)
        while self.pos + self.spl + 1 < len(self.buf):
            seg = np.interp(self.pos + x, np.arange(len(self.buf)), self.buf)
            self.pos += self.spl
            row = lum(seg)
            if self.state == "phasing":
                self.phase_lines.append(row)
                if len(self.phase_lines) >= 20:
                    prof = np.median(np.stack(self.phase_lines), 0)
                    sm = np.convolve(prof - np.median(prof), np.ones(15) / 15, "same")
                    self.offset = int(np.argmax(np.abs(sm)))           # the phasing pulse: the line's left edge
                    self.state = "image"; self._open(aligned=True); self.prof = np.roll(prof, -self.offset)
                continue
            row = np.roll(row, -self.offset)
            if self.state == "image" and not self.img.rows and np.mean(np.abs(row - self.prof)) < 30: continue   # more phasing
            self.img.add(row)
            if len(self.img.rows) >= 3000: self._finish("done"); self.state = "idle"
        k = int(self.pos)
        if k > 0: self.buf = self.buf[k:]; self.pos -= k

    def _finish(self, state):
        self.hold = self.t + int(8 * FS)                 # no free-running picture straight after one ends
        if self.img:
            if len(self.img.rows) < 10:                   # a scrap, not a chart
                for p in (self.img.path, self.img.meta_path):
                    try: os.remove(p)
                    except OSError: pass
            else:
                self.img.done(state)
                if self.on_done: self.on_done(self.img.meta)
        self.img = None

    def close(self):
        if self.img: self._finish("done" if len(self.img.rows) > 50 else "partial")


# ---------------- SSTV ----------------
# name: (vis, width, lines, kind, timing). kind: "martin" G,B,R after sync; "scottie" G,B, sync, R; "robot36"; "pd".
# times in ms: martin/scottie (sync, porch/sep, scan); robot36 (sync, porch, y, sep, porch2, c); pd (sync, porch, scan)
SSTV_MODES = {
    44: ("Martin M1", 320, 256, "martin", (4.862, 0.572, 146.432)),
    40: ("Martin M2", 320, 256, "martin", (4.862, 0.572, 73.216)),
    60: ("Scottie S1", 320, 256, "scottie", (9.0, 1.5, 138.240)),
    56: ("Scottie S2", 320, 256, "scottie", (9.0, 1.5, 88.064)),
    8: ("Robot 36", 320, 240, "robot36", (9.0, 3.0, 88.0, 4.5, 1.5, 44.0)),
    99: ("PD 90", 320, 256, "pd", (20.0, 2.08, 170.240)),
    95: ("PD 120", 640, 496, "pd", (20.0, 2.08, 121.600)),
    96: ("PD 180", 640, 496, "pd", (20.0, 2.08, 183.040)),
}


def mode_line_ms(kind, t):
    if kind == "martin": s, p, c = t; return s + p + 3 * (c + p)
    if kind == "scottie": s, p, c = t; return 3 * (c + p) + s
    if kind == "robot36": return sum(t)
    if kind == "pd": s, p, c = t; return s + p + 4 * c


def yuv(y, u, v):
    y, u, v = (np.asarray(a, np.float32) for a in (y, u, v))
    r = y + 1.402 * (v - 128); g = y - 0.344136 * (u - 128) - 0.714136 * (v - 128); b = y + 1.772 * (u - 128)
    return np.clip(np.stack([r, g, b], -1), 0, 255).astype(np.uint8)


class SSTV:
    """Finds VIS headers and decodes the pictures that follow. Feed tone frequencies (ToneFreq at FS)."""
    def __init__(self, folder, sid, mhz, on_done=None):
        self.folder, self.sid, self.mhz, self.on_done = folder, sid, mhz, on_done
        self.buf = np.zeros(0, np.float32); self.base = 0       # buf[0] is absolute sample `base`
        self.state = "vis"; self.n = 0; self.img = None; self.mode = None
        self.t_line = 0.0; self.line = 0; self.chroma = {}

    def feed(self, f):
        self.buf = np.concatenate([self.buf, f])
        if self.state == "vis": self._vis()
        if self.state == "image": self._lines()

    # VIS: 10 ms bins. leader >= 150 ms at 1900, start bit >= 20 ms at 1200, then 8 bits of 30 ms and a stop bit.
    def _vis(self):
        b = int(FS * 0.010)
        nb = len(self.buf) // b
        if nb < 60: return
        m = self.buf[:nb * b].reshape(nb, b).mean(1)
        lead = np.abs(m - 1900) < 70; low = np.abs(m - 1200) < 80
        i = 16
        while i < nb - 1:
            if low[i] and low[i + 1] and lead[i - 16:i - 1].all():
                t0 = i * b                                       # start bit begins (to within a bin)
                # refine to the exact edge: first sample below 1550 Hz
                w = self.buf[max(0, t0 - b): t0 + b]
                e = np.argmax(w < 1550) if (w < 1550).any() else b
                t0 = max(0, t0 - b) + int(e)
                need = t0 + int(FS * 0.30) + b
                if need > len(self.buf): return                  # wait for the whole header
                bits = []
                for k in range(8):
                    c = t0 + int(FS * (0.030 * (k + 1) + 0.015))
                    seg = self.buf[c - int(FS * 0.008): c + int(FS * 0.008)]
                    bits.append(1 if np.median(seg) < 1200 else 0)
                code = sum(bit << k for k, bit in enumerate(bits[:7]))
                parity_ok = (sum(bits[:7]) % 2) == bits[7]
                if parity_ok and code in SSTV_MODES:
                    self._start(code, t0 + int(FS * 0.300))       # image timing starts after the stop bit
                    return
                i += 3
                continue
            i += 1
        keep = int(FS * 0.6)                                     # keep enough to see a header that's arriving
        if len(self.buf) > keep:
            drop = len(self.buf) - keep; self.buf = self.buf[drop:]; self.base += drop

    def _start(self, code, at):
        name, w, h, kind, t = SSTV_MODES[code]
        self.mode = (name, w, h, kind, t); self.n += 1; self.line = 0; self.chroma = {}
        self.L = mode_line_ms(kind, t) / 1000 * FS
        self.img = ImageSink(self.folder, self.sid, self.n, "sstv", "SSTV", self.mhz, w, rgb=True, extra=dict(mode=name, height=h))
        self.buf = self.buf[at:]; self.base += at
        # Scottie starts with a sync before the first line's green; everyone else with the line's own sync
        self.t_line = 0.0
        self.state = "image"

    def _sync_at(self, lo, hi, dur):
        """Start of the 1200 Hz sync pulse between samples lo..hi (None if not clear)."""
        lo, hi = max(0, int(lo)), min(len(self.buf), int(hi))
        if hi - lo < dur: return None
        s = (self.buf[lo:hi] < 1350).astype(np.float32)
        k = max(1, int(dur * 0.8))
        run = np.convolve(s, np.ones(k), "valid")
        j = int(np.argmax(run))
        return lo + j if run[j] >= 0.8 * k else None

    def _scan(self, start_ms_from_line, scan_ms, n):
        p = self.t_line + (start_ms_from_line / 1000 * FS) + (np.arange(n) + 0.5) * (scan_ms / 1000 * FS / n)
        return lum(np.interp(p, np.arange(len(self.buf)), self.buf))

    def _lines(self):
        name, w, h, kind, t = self.mode
        rows_per = 2 if kind == "pd" else 1
        while self.line < h:
            if self.t_line + self.L + FS * 0.05 > len(self.buf): return
            # re-anchor on this line's sync (it drifts if the clocks differ a little)
            if kind in ("martin", "robot36", "pd"):
                s = self._sync_at(self.t_line - FS * 0.004, self.t_line + FS * 0.006 + t[0] / 1000 * FS, t[0] / 1000 * FS)
                if s is not None: self.t_line = float(s)
            if kind == "martin":
                sy, p, c = t
                g = self._scan(sy + p, c, w); b = self._scan(sy + 2 * p + c, c, w); r = self._scan(sy + 3 * p + 2 * c, c, w)
                self.img.add(np.stack([r, g, b], -1).astype(np.uint8))
            elif kind == "scottie":
                sy, p, c = t
                s = self._sync_at(self.t_line + (2 * p + 2 * c - 3) / 1000 * FS, self.t_line + (2 * p + 2 * c + sy + 3) / 1000 * FS, sy / 1000 * FS)
                if s is not None: self.t_line = float(s) - (2 * p + 2 * c) / 1000 * FS
                g = self._scan(p, c, w); b = self._scan(2 * p + c, c, w); r = self._scan(2 * p + 2 * c + sy + p, c, w)
                self.img.add(np.stack([r, g, b], -1).astype(np.uint8))
            elif kind == "robot36":
                sy, p, ys, sep, p2, cs = t
                y = self._scan(sy + p, ys, w); c = self._scan(sy + p + ys + sep + p2, cs, w)
                self.chroma["v" if self.line % 2 == 0 else "u"] = c
                u = self.chroma.get("u", np.full(w, 128.0)); v = self.chroma.get("v", np.full(w, 128.0))
                self.img.add(yuv(y, u, v))
            else:   # pd: Y(even), R-Y, B-Y, Y(odd)
                sy, p, c = t
                y1 = self._scan(sy + p, c, w); v = self._scan(sy + p + c, c, w); u = self._scan(sy + p + 2 * c, c, w)
                y2 = self._scan(sy + p + 3 * c, c, w)
                self.img.add(yuv(y1, u, v)); self.img.add(yuv(y2, u, v))
            self.line += rows_per
            self.t_line += self.L
            k = int(self.t_line - FS * 0.02)
            if k > 0: self.buf = self.buf[k:]; self.base += k; self.t_line -= k
        self._finish("done")

    def _finish(self, state):
        if self.img:
            self.img.done(state)
            if self.on_done: self.on_done(self.img.meta)
        self.img = None; self.state = "vis"

    def close(self):
        if self.img: self._finish("partial")


class Decoder:
    """What a listening session runs on its audio: 'wefax', 'sstv' or 'auto' (both). Audio in, pictures out."""
    def __init__(self, which, folder, sid, mhz, on_done=None):
        self.tf = ToneFreq()
        self.parts = []
        if which in ("wefax", "auto"): self.parts.append(Wefax(folder, sid, mhz, free_run=which == "wefax", on_done=on_done))
        if which in ("sstv", "auto"): self.parts.append(SSTV(folder, sid, mhz, on_done=on_done))

    def feed(self, pcm):
        f, _lvl = self.tf(pcm)
        for p in self.parts: p.feed(f)

    def status(self):
        out = []
        for p in self.parts:
            img = getattr(p, "img", None)
            out.append(dict(decoder=type(p).__name__.lower(), state=p.state, image=img.id if img else None,
                            lines=len(img.rows) if img else 0, mode=(p.mode[0] if isinstance(p, SSTV) and p.mode and img else None)))
        return out

    def close(self):
        for p in self.parts: p.close()
