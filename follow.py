"""Follow mode: one dongle stays on the picked channels (police and fire, or walkie-talkies) and plays whichever is talking, like a scanner radio.

It listens to a couple of MHz at a time for a few hundredths of a second, sees every picked channel in there at once, moves to the
next group, and stops on a channel that comes on the air: then it streams just that channel until it has been quiet for a while.
On the way it notes the CTCSS ("PL") tone or DCS code, which tells users of the same frequency apart. Digital calls are read by digital/:
P25 is played, DMR and anything encrypted is logged with who is talking and left. Only numpy; times are counted in samples."""
import re, time
import numpy as np
import audio, digital
from digital import SyncDetector  # noqa: F401

FS = audio.FS_AUDIO
CTCSS = (67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
         131.8, 136.5, 141.3, 146.2, 150.0, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8,
         196.6, 199.5, 203.5, 206.5, 210.7, 213.8, 218.1, 221.3, 225.7, 229.1, 233.6, 237.1, 241.8, 245.5, 250.3, 254.1)
# DCS ("digital private line"): 23 bits at 134.4 bit/s sent over and over under the speech, the low 9 of them the code. The usual 83:
DCS = """023 025 026 031 032 043 047 051 054 065 071 072 073 074 114 115 116 125 131 132 134 143 152 155 156 162 165 172 174 205 223 226 243 244
245 251 261 263 265 271 306 311 315 331 343 346 351 364 365 371 411 412 413 423 431 432 445 464 465 466 503 506 516 532 546 565 606 612 624 627
631 632 654 662 664 703 712 723 731 732 734 743 754""".split()
LOOK_N = 65536                               # samples per look: 27 ms at 2.4 MS/s
VOICE_S, PAUSE_S = 4.0, 8.0                   # voice_only: how long to wait for speech, and for more of it once somebody spoke
OPEN_DB, HANG_S, NO_VOICE_S, STUCK_S = 6.0, 2.5, 0.4, 120.0
TONE_WAIT_S, DIGITAL_WAIT_S, DIGITAL_ONLY_WAIT_S = 2.5, 0.45, 1.5
WHO_S = 2.0                                  # how long to stay on a digital call that can't be played, to learn who it is


def tone_value(s):
    """'94.8 PL', 'CTCSS 94.8', 94.8 -> 94.8; anything that isn't a CTCSS tone (DCS codes, P25 NACs) -> None."""
    m = re.search(r"\d{2,3}(?:\.\d)?", str(s or ""))
    v = float(m[0]) if m else 0
    return v if any(abs(v - t) < 0.05 for t in CTCSS) and not re.search(r"NAC|DPL|DCS|CC", str(s), re.I) else None


def dcs_word(code):
    """'023' -> its 23 bits, 0x763813: the code, the fixed bits 100, and the 11 check bits of a Golay code. Bit 0 is sent first."""
    d = 0x800 | int(code, 8); r = 0
    for i in range(12):                              # the check bits: the remainder over x^11+x^9+x^7+x^6+x^5+x+1, bit 0 as the highest power
        fb = (r >> 10 & 1) ^ (d >> i & 1); r = (r << 1 & 0x7FF) ^ (0x2E3 if fb else 0)
    return d | sum((r >> 10 - i & 1) << 12 + i for i in range(11))


class ToneDetector:
    """The code under the speech, which radios use to stay silent for others: `tone`, a CTCSS tone (a line below 260 Hz that stands
    out and is as strong between the words as under them, which a voice's own pitch isn't), or `dcs`, a DCS code (a pattern of 23 bits
    that keeps coming back). A deep voice drowns either for a while, so it looks at up to KEEP_S at once, loud moments turned down."""
    D = 50; PH = 92; KEEP_S = 8.0                    # PH: points per 23-bit DCS word
    _dcs = None

    def _dcs_look(self, x):
        """The DCS code in x: all the words in it laid over each other, compared with every code at every shift."""
        if ToneDetector._dcs is None:
            w = np.array([[1.0 if dcs_word(c) >> i & 1 else -1.0 for i in range(23)] for c in DCS]).repeat(self.PH // 23, axis=1)
            W = np.fft.rfft(w - w.mean(1, keepdims=True)); f = np.arange(W.shape[1]) * 134.4 / 23      # as the filter here lets it through
            h = audio.lowpass(290, FS, 601); W *= np.abs(np.exp(-2j * np.pi * np.outer(f, np.arange(601)) / FS) @ h)
            ToneDetector._dcs = np.conj(W / np.linalg.norm(np.fft.irfft(W, self.PH), axis=1)[:, None])
        T = 23 / 134.4 * self.fs; k = int(len(x) / T)
        if k < 3: return None
        y = np.interp(np.arange(k * self.PH) * T / self.PH, np.arange(len(x)), x).reshape(k, self.PH); m = y.mean(0); m = m - m.mean(); p = float(np.linalg.norm(m))
        if p / np.sqrt(self.PH) < 0.02: return None
        r = np.fft.irfft(np.fft.rfft(m) * ToneDetector._dcs, self.PH).max(1) / p; b = int(np.argmax(r))
        return DCS[b] if r[b] > 0.8 else None

    def __init__(self):
        self.f = audio.DecimFIR(audio.lowpass(290, FS, 601), self.D); self.fs = FS / self.D
        self.buf = np.zeros(0, np.float32); self.tone = self.dcs = None; self._cand = None; self._cdcs = None; self._next = int(0.6 * self.fs); self.n = 0

    def _steady(self, x, f):
        """Is the tone there all the time? Its strength in pieces of 0.15 s; the weakest ones tell."""
        k = int(0.15 * self.fs); m = len(x) // k; t = np.arange(m * k) / self.fs
        a = np.abs(((x[:m * k] - x.mean()) * np.exp(-2j * np.pi * f * t)).reshape(m, k) @ np.hanning(k)); return bool(np.percentile(a, 15) > 0.5 * np.median(a))

    def gap(self):
        """The button was let go: what comes next has its own timing."""
        self.buf = self.buf[:0]; self._cand = self._cdcs = None; self._next = self.n + int(0.6 * self.fs)

    def feed(self, d):
        y = self.f(np.asarray(d, np.float32)); self.n += len(y)
        self.buf = np.concatenate([self.buf, y])[-int(self.KEEP_S * self.fs):]
        if self.n < self._next: return self.tone
        self._next = self.n + int(0.2 * self.fs)
        x = self.buf - self.buf.mean(); N = 8192
        w = np.ones(int(0.05 * self.fs)) / int(0.05 * self.fs); rms = np.sqrt(np.convolve(x ** 2, w, "same")); low = np.percentile(rms, 20); v = x * low / np.maximum(rms, low + 1e-6); d = self._dcs_look(v)
        if d and d == self._cdcs: self.dcs, self.tone = d, None
        self._cdcs = d
        if d or self.dcs or self.tone: self._cand = None; return self.tone
        S = np.abs(np.fft.rfft(v * np.hanning(len(x)), N)) ** 2; f = np.fft.rfftfreq(N, 1 / self.fs)
        b = (f > 63) & (f < 259); k = int(np.argmax(np.where(b, S, 0))); w = 2.2 * self.fs / len(x)
        line = np.abs(f - f[k]) <= w; ratio = S[b & line].sum() / max(S[b & ~line].sum(), 1e-20)
        t = min(CTCSS, key=lambda c: abs(c - f[k])); amp = float(np.sqrt(2 * np.mean(v ** 2)))
        got = t if ratio > (0.6 if len(x) > 1.3 * self.fs else 2.5) and abs(t - f[k]) < 0.8 and amp > 0.03 and self._steady(self.buf, t) else None
        if got and got == self._cand: self.tone = got
        self._cand = got
        return self.tone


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


def look(x, fs, fc, freqs, n=2048, ghost_db=None):
    """How far each channel stands over the noise (dB) in one short capture, or None where a neighbour is spilling over.
    ghost_db: also None that far below a signal within 250 kHz: a radio next to the antenna shows up there as faint copies of itself."""
    k = len(x) // n; w = np.hanning(n).astype(np.float32)
    S = np.fft.fftshift((np.abs(np.fft.fft(np.asarray(x[:k * n], np.complex64).reshape(k, n) * w, axis=1)) ** 2).mean(0)); f = fc + (np.arange(n) - n // 2) * fs / n / 1e6
    out = {}; m = 2 * int(0.005e6 * n / fs) + 1; peaks = np.convolve(np.where(np.abs(f - fc) > 0.005, S, 0), np.ones(m) / m, "same")      # as wide as a channel; not the dongle's own line in the middle
    for c in freqs:
        off = f - c; mean = lambda a, b: float(S[(off >= a) & (off <= b)].mean())
        lv = mean(-0.005, 0.005); floor = float(np.median(S[np.abs(off) < 0.3]))
        out[c] = None if max(mean(-0.0175, -0.0075), mean(0.0075, 0.0175)) > lv else 10 * np.log10(max(lv, 1e-20) / max(floor, 1e-20))
        if ghost_db and peaks[np.abs(off) < 0.25].max() > lv * 10 ** (ghost_db / 10): out[c] = None
    return out


def varies(levels):
    """Does this sound rise and fall as speech does? levels: its loudness every few hundredths of a second (1: full deviation). A bare
    carrier's hiss, a tone or data keeps one level. The first and last ones are the click of the button."""
    if len(levels) < 12: return False
    lo, hi = np.percentile(levels[2:-1], (20, 90)); return bool(hi > 0.01 and hi > 1.6 * lo)


REST = {"digital": 5, "other tone": 5, "encrypted": 15, "data": 30, "control": 900}          # seconds to leave a channel alone after such a call


def public(i):
    """What to show and store of a digital call."""
    out = {k: i[k] for k in ("nac", "cc", "slot", "tg", "to", "unit", "units", "enc", "alg", "emergency", "control", "system", "site", "voice") if i.get(k) is not None}
    if i.get("grants"): out["grants"] = [dict(g, tg=tg) for tg, g in i["grants"].items()]          # calls a control channel announced
    return out


class Follower:
    """run() until stop() is true. chans() -> [{mhz, name, modes, tones: set or None (CTCSS tones as numbers, DCS codes as '023')}] may change while it runs; on_audio gets int16 PCM,
    on_call a finished call, on_drop when a stop at a channel wasn't one (too short, nobody speaking), on_state what it's doing. skip() returns a value that changes when someone presses Skip.
    stuck_s: leave a channel that stays on this long. voice_only: leave one where nobody speaks within VOICE_S (interference, a stuck radio); the first
    times it is taken back as soon as it has gone quiet, since a button held in silence looks the same. ghost_db: see look()."""
    def __init__(self, rx, chans, on_audio, on_call=None, on_state=None, stop=lambda: False, skip=lambda: None, stuck_s=STUCK_S, voice_only=False, on_drop=lambda: None, ghost_db=None):
        self.stuck_s, self.voice_only, self.on_drop, self.ghost_db = stuck_s, voice_only, on_drop, ghost_db; self.until_quiet = {}
        self.rx, self.chans, self.on_audio, self.stop, self.skip = rx, chans, on_audio, stop, skip
        self.on_call = on_call or (lambda c: None); self.on_state = on_state or (lambda **k: None)
        r = sorted(((k, v) for k, v in rx.caps.rates.items() if v > 5e5), key=lambda kv: (kv[1] > 2.5e6, -kv[1] if kv[1] <= 2.5e6 else kv[1]))
        if not r: raise RuntimeError("this receiver has no rate wide enough to follow channels")
        self.rate, self.fs = r[0]
        self.away = {}; self.strikes = {}; self.looks = 0

    def rest(self, f, s): self.away[f] = time.monotonic() + s; self.until_quiet.pop(f, None)

    def run(self):
        while not self.stop():
            ch = {c["mhz"]: c for c in self.chans()}; G = groups(ch, self.fs)
            if not G: self.on_state(state="scanning", channels=0); time.sleep(0.5); continue
            t0 = time.monotonic()
            for fc, fs_ in G:
                if self.stop(): return
                x = self.rx.capture_iq(fc, self.rate, LOOK_N)[0]
                if x is None: continue
                now = time.monotonic(); seen = look(x, self.fs, fc, fs_, ghost_db=self.ghost_db)
                for f in [f for f in self.until_quiet if f in seen]:
                    self.until_quiet[f] = 0 if (seen[f] or 0) >= OPEN_DB else self.until_quiet[f] + 1
                    if self.until_quiet[f] >= 3: del self.until_quiet[f]; self.away.pop(f, None)
                lv = {f: v for f, v in seen.items() if v is not None and v >= OPEN_DB and self.away.get(f, 0) <= now}
                if lv: self.hold(ch[max(lv, key=lv.get)], max(lv.values()))
            self.looks += 1
            self.on_state(state="scanning", mhz=None, name=None, tone=None, dcs=None, channels=len(ch), groups=len(G),
                          resting=sum(1 for f in ch if self.away.get(f, 0) > time.monotonic()), round_s=round(time.monotonic() - t0, 2))

    def hold(self, c, up):
        """Stream one channel until it goes quiet. Its audio waits a moment when a tone or a digital check has to decide first."""
        f = c["mhz"]; dem = audio.Demodulator("nfm"); dem.open = False; tone, dig = ToneDetector(), digital.Session()
        want = c.get("tones"); md = set(c.get("modes") or "")
        wait_dig = 0 if not md - {"a"} else DIGITAL_WAIT_S if "a" in md else DIGITAL_ONLY_WAIT_S
        n = opened = quiet = 0; ever = False; ok = False; held = []; why = "end"; kind = None; t_start = time.time(); s0 = self.skip()
        loud = []; spoke = False; heard = 0
        gen = self.rx.stream(f - dem.offset / 1e6, audio.RATE_CODE, 24 * 3600, chunk=8192)
        try:
            for x, _ in gen:
                pcm = dem.process(x); n += len(pcm); said = dig.feed(dem.disc)
                if dig.kind:
                    if kind is None: kind, held, idle, talked, t_dig, even = dig.kind, [], 0, 0, n, digital.Steady()
                    i = dig.info; v = i.get("voice_s", 0); idle = 0 if v > talked else idle + len(pcm); talked = v
                    ok = ok or len(said) > 0
                    if ok: self.on_audio(even(said, len(pcm), dig.ended))
                    self.on_state(state="playing", mhz=f, name=c.get("name"), tone=None, talking=idle < 0.4 * FS, level_db=dem.level_db, kind=kind, info=public(i),
                                  text=digital.describe(kind, i))
                    why = self.digital_done(i, idle, n - t_dig, talked) or why
                    if self.stop(): why = "stopped"
                    elif self.skip() != s0: why = "skipped"
                    elif talked > self.stuck_s: why = "stuck"
                    if why != "end" or idle > HANG_S * FS: break
                    continue
                if dem.open:
                    if quiet > 0.1 * FS and ever: tone.gap()
                    ever = True; opened += len(pcm); quiet = 0; tone.feed(dem.disc); loud.append(dem.loud)
                else:
                    quiet += len(pcm)
                    if not ever and n > NO_VOICE_S * FS: why = "no voice"; break
                    if ever and quiet > HANG_S * FS: break
                if self.stop(): why = "stopped"; break
                if self.skip() != s0: why = "skipped"; break
                if opened > self.stuck_s * FS: why = "stuck"; break
                if self.voice_only and dem.open:
                    v = varies(loud[-int(20 * FS / len(pcm)):]); spoke = spoke or v
                    if v: heard = opened
                    if opened - heard > (PAUSE_S if spoke else VOICE_S) * FS: why = "stuck" if spoke else "carrier"; break
                if not ever: continue
                if not ok:
                    if want: ok = tone.tone in want or tone.dcs in want
                    else: ok = opened > wait_dig * FS or quiet > 0.2 * FS
                    if not ok and want and (tone.tone or tone.dcs or opened > TONE_WAIT_S * FS or quiet > 0.3 * FS): why = "other tone"; break
                    held.append(pcm)
                    if not ok: continue
                    pcm = np.concatenate(held); held = []
                self.on_audio(pcm)
                self.on_state(state="playing", mhz=f, name=c.get("name"), tone=tone.tone, dcs=tone.dcs, talking=dem.open, level_db=dem.level_db, kind="analog", info=None, text=None)
        finally:
            gen.close()
        if why == "carrier":                             # nobody is speaking there: the same, and longer
            self.strikes[f] = k = min(self.strikes.get(f, 0) + 1, 6); self.rest(f, 15 * 2 ** k); self.on_drop()
            if k < 3: self.until_quiet[f] = 0
            return
        if why == "no voice":                            # noise, data or a digital mode it doesn't know: come back to it less and less
            self.strikes[f] = k = min(self.strikes.get(f, 0) + 1, 5); self.rest(f, 3 * 2 ** k); return
        self.strikes.pop(f, None)
        if why in REST: self.rest(f, REST[why])
        elif why in ("skipped", "stuck"):
            self.rest(f, 60)
            if why == "stuck" and self.voice_only: self.until_quiet[f] = 0
        if opened > 0.25 * FS or kind:
            i = public(dig.info) if kind else None
            if i and ok: i["enc"] = False                # what was heard was clear, whatever came last
            self.on_call(dict(mhz=f, start=t_start, secs=round(talked if kind else opened / FS, 1), tone=None if kind else tone.tone, dcs=None if kind else tone.dcs,
                              voice=bool(kind and ok) or spoke or varies(loud), kind=kind or "analog",
                              up=round(up, 1), played=ok, why=why, info=i))
        else: self.on_drop()

    @staticmethod
    def digital_done(i, idle, n, talked):
        """Why to leave a digital channel now, or None to stay: nothing more to hear or to learn."""
        known = i.get("unit") and (i.get("tg") is not None or i.get("to") is not None)
        if i.get("control") and not talked: return "control" if i.get("system") and n > FS or n > 3 * FS else None
        if i.get("enc"): return "encrypted" if known or n > WHO_S * FS else None
        if i.get("voice") and talked: return "digital" if known or n > WHO_S * FS else None
        return "data" if not talked and idle > WHO_S * FS else None
