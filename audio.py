"""Turn a receiver's I/Q into sound: AM, wideband FM (broadcast), narrowband FM (voice), USB and LSB. numpy only.

Everything runs from 250 kS/s I/Q, the RTL-SDR's lowest rate (cheap enough for a Pi 3) and wide enough for a 200 kHz FM
broadcast channel. Audio comes out at 31.25 kHz, 16-bit mono.

  narrow modes (AM, NFM, USB, LSB): the receiver tunes 60 kHz below the station so the dongle's DC spike stays out of
  the channel; a channel filter, decimate by 8, then the demodulator and an audio filter.
  WFM: tuned on the station (the channel fills the band); FM discriminator at 250 kS/s, then one audio filter that is
  also the 75 us de-emphasis (North America; 50 us elsewhere), decimate by 8.

Filtering is overlap-save FFT convolution: a Python loop per sample would be far too slow on a Pi, and there's no scipy.
"""
import numpy as np

FS_IN = 250e3                  # I/Q sample rate
RATE_CODE = 250000             # the receiver's rate code for it (RTL-SDR)
DEC = 8
FS_AUDIO = FS_IN / DEC         # 31250 Hz
NARROW_OFFSET = 60e3           # narrow modes: LO this far below the station

MODES = {
    "wfm": dict(label="FM broadcast", chan=(-100e3, 100e3), audio=15e3, deemph=75e-6, offset=0.0),
    "nfm": dict(label="FM voice", chan=(-6.5e3, 6.5e3), audio=3.4e3, deemph=None, offset=NARROW_OFFSET, squelch=True,
                hp=270.0, max_gain=6.0),      # hp: the CTCSS tone under the speech; max_gain: don't blow up a silent carrier
    "am": dict(label="AM", chan=(-5e3, 5e3), audio=4.5e3, deemph=None, offset=NARROW_OFFSET),
    "usb": dict(label="SSB upper", chan=(-3.2e3, 3.2e3), audio=None, side=(300.0, 2800.0), offset=NARROW_OFFSET),
    "lsb": dict(label="SSB lower", chan=(-3.2e3, 3.2e3), audio=None, side=(-2800.0, -300.0), offset=NARROW_OFFSET),
}


def auto_mode(mhz):
    """The usual mode for a frequency (US allocations)."""
    f = float(mhz)
    if 87.5 <= f <= 108: return "wfm"
    if 0.15 <= f <= 1.8 or 118 <= f <= 137 or 26.96 <= f <= 27.41 or 225 <= f <= 400: return "am"
    if f < 10: return "lsb"
    if f < 30: return "usb"
    return "nfm"


def lowpass(cut, fs, n=129):
    """Windowed-sinc low-pass taps (Blackman), unity gain at DC."""
    t = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cut / fs * t) * np.blackman(n)
    return (h / h.sum()).astype(np.float32)


def highpass(cut, fs, n=511):
    """Linear-phase high-pass taps: an impulse minus the low-pass."""
    h = -lowpass(cut, fs, n); h[n // 2] += 1
    return h


def bandpass_complex(lo, hi, fs, n=129):
    """Complex taps passing lo..hi Hz (negative = below the carrier), for one sideband."""
    h = lowpass((hi - lo) / 2, fs, n)
    t = np.arange(n) - (n - 1) / 2
    return (h * np.exp(2j * np.pi * (lo + hi) / 2 / fs * t)).astype(np.complex64)


def audio_taps(cut, fs, deemph=None, n=255):
    """Real audio low-pass, with FM de-emphasis (a single pole at 1/(2 pi tau)) folded into its response."""
    N = 4096; f = np.fft.rfftfreq(N, 1 / fs)
    H = (f <= cut).astype(float)
    edge = (f > cut) & (f < cut * 1.15); H[edge] = 0.5 * (1 + np.cos(np.pi * (f[edge] - cut) / (cut * 0.15)))
    if deemph: H = H / np.sqrt(1 + (2 * np.pi * f * deemph) ** 2)
    h = np.fft.irfft(H, N); h = np.roll(h, n // 2)[:n] * np.blackman(n)
    return (h / h.sum()).astype(np.float32)


class FIR:
    """Streaming overlap-save FFT filter: call with consecutive chunks, get the same-length filtered chunks back."""
    def __init__(self, taps):
        self.h = np.asarray(taps); self.L = len(self.h)
        self.hist = None; self.H = {}

    def __call__(self, x):
        if self.hist is None: self.hist = np.zeros(self.L - 1, np.result_type(x.dtype, self.h.dtype))
        y = np.concatenate([self.hist, x]); self.hist = y[len(y) - (self.L - 1):]
        n = len(y); N = 1 << (n + self.L - 2).bit_length()
        if N not in self.H: self.H[N] = np.fft.fft(self.h, N)
        out = np.fft.ifft(np.fft.fft(y, N) * self.H[N])[self.L - 1:n]
        return out if np.iscomplexobj(self.h) or np.iscomplexobj(x) else out.real


class DecimFIR:
    """Streaming FIR filter that keeps one output in every D and computes only those: each output is a dot product of
    the taps with a window of input (a strided view, no copy of the input). An eighth of the work of filtering every
    sample, and a Pi 3 needs that for broadcast FM."""
    def __init__(self, taps, D):
        self.h = np.asarray(taps)[::-1].copy(); self.L = len(self.h); self.D = D
        self.hist = None; self.phase = 0                 # index in the next chunk of the first sample to output

    def __call__(self, x):
        if self.hist is None: self.hist = np.zeros(self.L - 1, np.result_type(x.dtype, self.h.dtype))
        y = np.concatenate([self.hist, x])
        start = self.phase                               # window starting at y[i] ends at x[i]: output for sample i
        W = np.lib.stride_tricks.sliding_window_view(y, self.L)[start::self.D]
        out = W @ self.h if len(W) else np.zeros(0, y.dtype)
        last = start + self.D * len(W)                   # first sample index not yet output
        self.phase = last - len(x)
        self.hist = y[len(y) - (self.L - 1):]
        return out


class Demodulator:
    """I/Q (complex64 at FS_IN, the receiver tuned to the station minus `offset`) -> int16 audio at FS_AUDIO."""
    def __init__(self, mode="wfm", squelch=None, deemph=None, volume=1.0):
        if mode not in MODES: raise ValueError(f"mode must be one of {', '.join(MODES)}")
        self.mode = mode; M = MODES[mode]; self.M = M
        self.offset = M["offset"]
        self.n = 0                                           # NCO phase counter (samples)
        self.dec_phase = 0                                   # keeps the 1-in-8 pick aligned across chunks
        lo, hi = M["chan"]
        # broadcast FM: at 250 kS/s the dongle's own filter already limits it to the channel, so no channel filter;
        # narrow modes: channel filter and decimate by 8 in one step
        self.chan = None if mode == "wfm" else DecimFIR(lowpass(hi, FS_IN, 201), DEC)
        if mode in ("usb", "lsb"): self.side = FIR(bandpass_complex(*M["side"], FS_AUDIO, 257))
        aud_fs = FS_IN if mode == "wfm" else FS_AUDIO
        if M.get("audio"):
            taps = audio_taps(M["audio"], aud_fs, deemph if deemph is not None else M.get("deemph"), 255 if mode == "wfm" else 129)
            self.aud = DecimFIR(taps, DEC) if mode == "wfm" else FIR(taps)     # WFM: audio filter + decimate by 8
        self.hp = FIR(highpass(M["hp"], FS_AUDIO)) if M.get("hp") else None
        self.disc = None                                     # FM voice: the last chunk's discriminator output (tone and sync detectors)
        self.prev = np.complex64(1)                          # last sample, for the FM discriminator across chunks
        self.gain = None; self.dc = 0.0; self.volume = volume
        self.squelch = bool(M.get("squelch")) if squelch is None else bool(squelch)
        self.open = True
        self.level_db = None
        self.loud = 0.0                                      # FM voice: the sound's level in the last chunk, before the gain control

    def _mix(self, x):
        if not self.offset: return x
        ph = (-2 * np.pi * self.offset / FS_IN) * (np.arange(len(x), dtype=np.float64) + self.n)
        self.n = (self.n + len(x)) % 1_000_000_000
        return x * (np.cos(ph) + 1j * np.sin(ph)).astype(np.complex64)

    def _decimate(self, y):
        out = y[self.dec_phase::DEC]
        self.dec_phase = (self.dec_phase - len(y)) % DEC
        return out

    def _fm(self, z, fs, dev):
        zz = np.concatenate([[self.prev], z]); self.prev = z[-1] if len(z) else self.prev
        return np.angle(zz[1:] * np.conj(zz[:-1])) * fs / (2 * np.pi * dev)

    def process(self, x):
        """One chunk of I/Q -> int16 audio. Chunks may be any length."""
        if not len(x): return np.zeros(0, np.int16)
        x = np.asarray(x, np.complex64)
        x = x - x.mean()                                     # the dongle's DC offset
        if self.mode == "wfm":
            z = x
            self.level_db = round(10 * np.log10(float(np.mean(np.abs(z[::16]) ** 2)) + 1e-12), 1)
            a = self.aud(self._fm(z, FS_IN, 75e3).astype(np.float32))
        else:
            z = self.chan(self._mix(x))                      # filtered and already decimated to FS_AUDIO
            self.level_db = round(10 * np.log10(float(np.mean(np.abs(z) ** 2)) + 1e-12), 1)
            if self.mode == "nfm":
                d = self._fm(z, FS_AUDIO, 5e3)
                # noise squelch, as FM radios do: with no carrier the discriminator outputs hiss (sample-to-sample
                # jumps ~0.8 here, whatever the level); a carrier quiets it (~0.1 even at 0 dB SNR). Hysteresis 0.35/0.45.
                hiss = float(np.mean(np.abs(np.diff(d)))) if len(d) > 1 else 1.0
                if self.squelch: self.open = hiss < (0.45 if self.open else 0.35)
                self.disc = d
                a = self.aud(d.astype(np.float32))
                if self.hp: a = self.hp(a)
                self.loud = float(np.sqrt(np.mean(a ** 2))) if len(a) else 0.0
            elif self.mode == "am":
                e = np.abs(z).astype(np.float32)
                self.dc = 0.95 * self.dc + 0.05 * float(e.mean()) if self.gain is not None else float(e.mean())
                a = self.aud(e - self.dc)
            else: a = self.side(z).real.astype(np.float32) * 2
        if self.squelch and not self.open: a = np.zeros_like(a)
        # AGC to about -6 dBFS peaks, smoothed so speech doesn't pump
        pk = float(np.percentile(np.abs(a), 99.5)) if len(a) else 0.0
        if pk > 1e-9:
            want = min(0.5 / pk, self.M.get("max_gain", 1e9))
            self.gain = want if self.gain is None else (min(self.gain, want) if want < self.gain else 0.9 * self.gain + 0.1 * want)
        g = (self.gain or 1.0) * self.volume
        return np.clip(np.round(a * g * 32767), -32767, 32767).astype(np.int16)
