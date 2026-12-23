"""Follow mode: one dongle stays on the picked police/fire/EMS channels and plays whichever is talking, like a scanner radio.

It listens to a couple of MHz at a time for a few hundredths of a second, sees every picked channel in there at once, moves to the
next group, and stops on a channel that comes on the air: then it streams just that channel until it has been quiet for a while.
On the way it notes the CTCSS ("PL") tone, which tells agencies on the same frequency apart, and recognises P25 and DMR by
their frame sync, so they're logged and skipped instead of played as a buzz. Only numpy; times are counted in samples."""
import re, time
import numpy as np
import audio

FS = audio.FS_AUDIO
CTCSS = (67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
         131.8, 136.5, 141.3, 146.2, 150.0, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8,
         196.6, 199.5, 203.5, 206.5, 210.7, 213.8, 218.1, 221.3, 225.7, 229.1, 233.6, 237.1, 241.8, 245.5, 250.3, 254.1)
SYNC = {"P25": ("5575F5FF77FF",), "DMR": ("755FD7DF75F7", "DFF57D75DF5D", "7F7D5DD57DFD", "D5D7F77FD757")}      # 48-bit frame syncs, 4800 baud
LOOK_N = 65536                               # samples per look: 27 ms at 2.4 MS/s
OPEN_DB, HANG_S, NO_VOICE_S, STUCK_S = 6.0, 2.5, 0.4, 120.0
TONE_WAIT_S, DIGITAL_WAIT_S = 1.2, 0.45


def tone_value(s):
    """'94.8 PL', 'CTCSS 94.8', 94.8 -> 94.8; anything that isn't a CTCSS tone (DCS codes, P25 NACs) -> None."""
    m = re.search(r"\d{2,3}(?:\.\d)?", str(s or ""))
    v = float(m[0]) if m else 0
    return v if any(abs(v - t) < 0.05 for t in CTCSS) and not re.search(r"NAC|DPL|DCS|CC", str(s), re.I) else None


class ToneDetector:
    """The CTCSS tone under the speech: a line below 260 Hz that stands out and stays put over two looks."""
    D = 50

    def __init__(self):
        self.f = audio.DecimFIR(audio.lowpass(290, FS, 601), self.D); self.fs = FS / self.D
        self.buf = np.zeros(0, np.float32); self.tone = None; self._cand = None; self._next = int(0.6 * self.fs); self.n = 0

    def feed(self, d):
        y = self.f(np.asarray(d, np.float32)); self.n += len(y)
        self.buf = np.concatenate([self.buf, y])[-int(1.2 * self.fs):]
        if self.n < self._next: return self.tone
        self._next = self.n + int(0.2 * self.fs)
        x = self.buf - self.buf.mean(); N = 8192
        S = np.abs(np.fft.rfft(x * np.hanning(len(x)), N)) ** 2; f = np.fft.rfftfreq(N, 1 / self.fs)
        b = (f > 63) & (f < 259); k = int(np.argmax(np.where(b, S, 0))); w = 2.2 * self.fs / len(x)
        line = np.abs(f - f[k]) <= w; ratio = S[b & line].sum() / max(S[b & ~line].sum(), 1e-20)
        t = min(CTCSS, key=lambda c: abs(c - f[k])); amp = float(np.sqrt(2 * np.mean(x ** 2)))
        got = t if ratio > 2.5 and abs(t - f[k]) < 0.8 and amp > 0.03 else None
        if got and got == self._cand: self.tone = got
        self._cand = got
        return self.tone


class SyncDetector:
    """P25 phase 1 and DMR frame syncs in the discriminator output, by normalised correlation."""
    def __init__(self):
        sps = FS / 4800; self.L = int(round(24 * sps)); self.T = []
        for kind, words in SYNC.items():
            for w in words:
                b = bin(int(w, 16))[2:].zfill(48); s = np.array([1.0 if b[i:i + 2] == "01" else -1.0 for i in range(0, 48, 2)])
                t = np.convolve(s[np.minimum((np.arange(self.L) / sps).astype(int), 23)], np.ones(5) / 5, "same")
                t -= t.mean(); self.T.append((kind, t / np.linalg.norm(t)))
        self.tail = np.zeros(0); self.hits = {}; self.kind = None

    def feed(self, d):
        x = np.concatenate([self.tail, np.asarray(d, float)]); self.tail = x[-(self.L + 3):]
        x = np.convolve(x, np.ones(5) / 5, "same")
        if len(x) < self.L + 1: return self.kind
        c1 = np.concatenate([[0], np.cumsum(x)]); c2 = np.concatenate([[0], np.cumsum(x * x)])
        var = (c2[self.L:] - c2[:-self.L]) - (c1[self.L:] - c1[:-self.L]) ** 2 / self.L
        nrm = np.sqrt(np.maximum(var, 1e-9))
        for kind, t in self.T:
            r = np.correlate(x, t, "valid") / nrm
            if r.max() > 0.85:
                self.hits[kind] = self.hits.get(kind, 0) + 1
                if self.hits[kind] >= 2 or r.max() > 0.92: self.kind = kind
        return self.kind


def groups(freqs, fs):
    """Frequencies (MHz) -> [(tuning MHz, [frequencies])], each group inside the usable part of one tuning and off its centre."""
    use = 0.76 * fs / 1e6; out, cur = [], []
    for f in sorted(set(freqs)) + [None]:
        if cur and (f is None or f - cur[0] > use - 0.08):
            mid = (cur[0] + cur[-1]) / 2; slack = (0.86 * fs / 1e6 - (cur[-1] - cur[0])) / 2
            cand = [mid + s * k * 0.0125 for k in range(0, 60) for s in (1, -1) if k * 0.0125 <= slack]
            out.append((max(cand, key=lambda c: (min(0.04, min(abs(c - x) for x in cur)), -abs(c - mid))), cur)); cur = []
        if f is not None: cur.append(f)
    return out


def look(x, fs, fc, freqs, n=2048):
    """How far each channel stands over the noise (dB) in one short capture, or None where a neighbour is spilling over."""
    k = len(x) // n; w = np.hanning(n).astype(np.float32)
    S = np.fft.fftshift((np.abs(np.fft.fft(np.asarray(x[:k * n], np.complex64).reshape(k, n) * w, axis=1)) ** 2).mean(0)); f = fc + (np.arange(n) - n // 2) * fs / n / 1e6
    out = {}
    for c in freqs:
        off = f - c; mean = lambda a, b: float(S[(off >= a) & (off <= b)].mean())
        lv = mean(-0.005, 0.005); floor = float(np.median(S[np.abs(off) < 0.3]))
        out[c] = None if max(mean(-0.0175, -0.0075), mean(0.0075, 0.0175)) > lv else 10 * np.log10(max(lv, 1e-20) / max(floor, 1e-20))
    return out


class Follower:
    """run() until stop() is true. chans() -> [{mhz, name, modes, tones: set or None}] may change while it runs; on_audio gets int16 PCM,
    on_call a finished call, on_state what it's doing. skip() returns a value that changes when someone presses Skip."""
    def __init__(self, rx, chans, on_audio, on_call=None, on_state=None, stop=lambda: False, skip=lambda: None):
        self.rx, self.chans, self.on_audio, self.stop, self.skip = rx, chans, on_audio, stop, skip
        self.on_call = on_call or (lambda c: None); self.on_state = on_state or (lambda **k: None)
        r = sorted(((k, v) for k, v in rx.caps.rates.items() if v > 5e5), key=lambda kv: (kv[1] > 2.5e6, -kv[1] if kv[1] <= 2.5e6 else kv[1]))
        if not r: raise RuntimeError("this receiver has no rate wide enough to follow channels")
        self.rate, self.fs = r[0]
        self.away = {}; self.strikes = {}; self.looks = 0

    def rest(self, f, s): self.away[f] = time.monotonic() + s

    def run(self):
        while not self.stop():
            ch = {c["mhz"]: c for c in self.chans()}; G = groups(ch, self.fs)
            if not G: self.on_state(state="scanning", channels=0); time.sleep(0.5); continue
            t0 = time.monotonic()
            for fc, fs_ in G:
                if self.stop(): return
                x = self.rx.capture_iq(fc, self.rate, LOOK_N)[0]
                if x is None: continue
                now = time.monotonic(); lv = {f: v for f, v in look(x, self.fs, fc, fs_).items() if v is not None and v >= OPEN_DB and self.away.get(f, 0) <= now}
                if lv: self.hold(ch[max(lv, key=lv.get)], max(lv.values()))
            self.looks += 1
            self.on_state(state="scanning", mhz=None, name=None, tone=None, channels=len(ch), groups=len(G),
                          resting=sum(1 for f in ch if self.away.get(f, 0) > time.monotonic()), round_s=round(time.monotonic() - t0, 2))

    def hold(self, c, up):
        """Stream one channel until it goes quiet. Its audio waits a moment when a tone or a digital check has to decide first."""
        f = c["mhz"]; dem = audio.Demodulator("nfm"); dem.open = False; tone, sync = ToneDetector(), SyncDetector()
        want = c.get("tones"); wait_dig = bool(set(c.get("modes") or "") - {"a"})
        n = opened = quiet = 0; ever = False; ok = False; held = []; why = "end"; kind = None; t_start = time.time(); s0 = self.skip()
        gen = self.rx.stream(f - dem.offset / 1e6, audio.RATE_CODE, 24 * 3600, chunk=8192)
        try:
            for x, _ in gen:
                pcm = dem.process(x); n += len(pcm)
                if dem.open:
                    ever = True; opened += len(pcm); quiet = 0; tone.feed(dem.disc); kind = sync.feed(dem.disc)
                    if kind: why = "digital"; break
                else:
                    quiet += len(pcm)
                    if not ever and n > NO_VOICE_S * FS: why = "no voice"; break
                    if ever and quiet > HANG_S * FS: break
                if self.stop(): why = "stopped"; break
                if self.skip() != s0: why = "skipped"; break
                if opened > STUCK_S * FS: why = "stuck"; break
                if not ever: continue
                if not ok:
                    if want: ok = tone.tone in want
                    else: ok = not wait_dig or opened > DIGITAL_WAIT_S * FS or quiet > 0.2 * FS
                    if not ok and want and (tone.tone or opened > TONE_WAIT_S * FS or quiet > 0.3 * FS): why = "other tone"; break
                    held.append(pcm)
                    if not ok: continue
                    pcm = np.concatenate(held); held = []
                self.on_audio(pcm)
                self.on_state(state="playing", mhz=f, name=c.get("name"), tone=tone.tone, talking=dem.open, level_db=dem.level_db)
        finally:
            gen.close()
        if why == "no voice":                            # noise, data or a digital mode it doesn't know: come back to it less and less
            self.strikes[f] = k = min(self.strikes.get(f, 0) + 1, 5); self.rest(f, 3 * 2 ** k); return
        self.strikes.pop(f, None)
        if why in ("digital", "other tone"): self.rest(f, 5)
        elif why in ("skipped", "stuck"): self.rest(f, 60)
        if opened > 0.25 * FS or kind:
            self.on_call(dict(mhz=f, start=t_start, secs=round(opened / FS, 1), tone=tone.tone, kind=kind or "analog", up=round(up, 1), played=ok, why=why))
