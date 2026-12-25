"""A simulated receiver, for developing and testing without hardware. Off unless AIRSCAN_SIM is set (to the number of
simulated devices, e.g. AIRSCAN_SIM=1).

It synthesises I/Q from a small scene: a 20 MHz Wi-Fi-like channel at 2437 MHz, a busy 5 GHz channel, a bursty 433.92 MHz
sensor, a LoRa-ish chirp at 915 MHz, a steady carrier at 1090 MHz, and noise. The spectrum is computed from that I/Q on the
host, exactly as for an I/Q-only receiver such as an RTL-SDR.
"""
import os, sys, time
import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path: sys.path.insert(0, HERE)

from receivers.base import Driver, Receiver, Caps, Candidate, fft_bins
from receivers import hostdsp

AUDIO_SCENE = [(98.5, "wfm"), (121.5, "am"), (162.55, "nfm")]
CALL_MHZ, CALL_TONE = 155.1, 94.8            # a dispatcher: talks 4 s in every 10, with a CTCSS tone (for follow mode)
# (centre MHz, width MHz, level dB over the floor, duty cycle 0-1)
SCENE = [(2437.0, 18.0, 25, 0.35), (2412.0, 18.0, 12, 0.1), (5180.0, 18.0, 22, 0.5), (433.92, 0.05, 30, 0.2),
         (915.0, 0.125, 20, 0.15), (1090.0, 0.02, 15, 1.0), (2480.0, 1.0, 18, 0.05)]


def call_signal(fc, fs, n, t0):
    """The dispatcher's FM signal in n samples from time t0, or None when he's quiet or out of range."""
    if t0 % 10 >= 4 or abs(CALL_MHZ - fc) * 1e6 > fs / 2: return None
    t = np.arange(n) / fs + t0 % 1000
    ph = 2 * np.pi * (CALL_MHZ - fc) * 1e6 * t + 2.5 * (1 - np.cos(2 * np.pi * 1000 * t)) + 600 / CALL_TONE * (1 - np.cos(2 * np.pi * CALL_TONE * t))
    return np.exp(1j * ph)


class SimDriver(Driver):
    name = "sim"
    title = "Simulated receiver"
    id_prefix = "sim"

    def discover(self, owned=()):
        n = int(os.environ.get("AIRSCAN_SIM", "0") or 0)
        out = []
        for i in range(n):
            a = f"sim:{i}"
            out.append(Candidate(driver=self.name, key=f"sim{i}", address=a, label=f"Simulated receiver {i}", state="ready",
                                 summary="receiving (simulated)" if (a in owned or f"sim{i}" in owned) else "ready (simulated)", profile="sim",
                                 details=[["What", "synthetic I/Q: Wi-Fi, 433 MHz sensor, LoRa chirp, carriers, noise"]]))
        return out

    def open(self, cand, settings):
        return SimReceiver(cand, settings)

    def caps_hint(self, cand):
        return Caps(ranges=[(24, 6000)], rates={0: 20e6, 1: 2.4e6, 250000: 250e3}, bw_max=18.0, spectrum="host", chip="simulated")

    def reset(self, cand, job, hard=False):
        job.update(msg="simulated reset"); return "simulated reset"

    def actions(self, cand, running):
        return [dict(id="reset", label="Reset (simulated)")]

    def settings(self, cand):
        return [dict(key="gain", label="Gain (dB)", type="number", default=30, min=0, max=50),
                dict(key="dwell_ms", label="Dwell per tuning (ms)", type="number", default=20, min=5, max=500),
                dict(key="raw_every", label="Raw I/Q captures per sweep", type="number", default=1, min=0, max=10),
                dict(key="lightning_s", label="Lightning listen time (s)", type="number", default=0, min=0, max=60,
                     help="With the Lightning band assigned: how long the dongle stays at 53 MHz to listen for flashes. 0 turns it off."),
                dict(key="lightning_every_s", label="Listen for lightning every (s)", type="number", default=120, min=20, max=3600,
                     help="It's every 20 s for 20 minutes after a flash. Listening longer and more often catches more flashes; sweeps get slower."),
                dict(key="radio_s", label="Radio station listen time (s)", type="number", default=0, min=0, max=60,
                     help="When the FM band is assigned here, sweeping pauses to record 2 MHz of it for this long, and every station in it is read: "
                          "name, call sign, song (RDS, and HD Radio if nrsc5 is installed). Under 12 s counts as 12. 0 turns it off."),
                dict(key="radio_every_s", label="Read radio stations every (s)", type="number", default=90, min=15, max=3600,
                     help="One 2 MHz part of the FM band per turn, 10 parts in all; parts without stations come up less often."),
                dict(key="listen_s", label="rtl_433 listen time (s)", type="number", default=0, min=0, max=60),
                dict(key="listen_every_s", label="rtl_433 listen every (s)", type="number", default=60, min=10, max=3600)]


class SimReceiver(Receiver):
    def __init__(self, cand, settings):
        super().__init__()
        self.cand = cand; self.fc = 2437.0; self.gain = 30; self.rng = np.random.default_rng(int(cand.key[3:] or 0))
        self.caps = Caps(ranges=[(24, 6000)], rates={0: 20e6, 1: 2.4e6, 250000: 250e3}, bw_max=18.0, gain=(0, 50, 30), spectrum="host",
                         max_iq=65536, iq_seconds=0.01, features={"gapfree", "gapfree4"}, chip="simulated")
        self.info = "simulated receiver"
        self.configure(settings)

    def configure(self, settings):
        self.settings.update(settings)
        if "gain" in settings: self.gain = float(settings["gain"])
        return []

    def tune(self, mhz):
        self.fc = float(mhz); return self.fc

    def set_gain(self, g):
        self.gain = float(g)

    def _synth(self, fs, n):
        r = self.rng
        x = (r.standard_normal(n) + 1j * r.standard_normal(n)).astype(np.complex64) * 0.05
        t = np.arange(n) / fs
        for f, w, lvl, duty in SCENE:
            off = (f - self.fc) * 1e6
            if abs(off) > fs / 2 + w * 5e5: continue
            if r.random() > duty: continue
            a = 0.05 * 10 ** (lvl / 20)
            if w <= 0.06:
                s = a * np.exp(2j * np.pi * off * t)
            else:                                    # band-limited noise of width w
                X = np.fft.fft(r.standard_normal(n) + 1j * r.standard_normal(n))
                fr = np.fft.fftfreq(n, 1 / fs)
                X[np.abs(fr - off) > w * 5e5] = 0
                s = a * np.fft.ifft(X) / np.sqrt(max(1, (np.abs(fr - off) <= w * 5e5).mean()))
            g = np.ones(n)
            if duty < 1:                             # bursts: switch on and off within the capture
                k0 = r.integers(0, n // 2); g[:k0] = 0; g[k0 + r.integers(n // 8, n // 2):] = 0
            x += (s * g).astype(np.complex64)
        s = call_signal(self.fc, fs, n, time.time())
        if s is not None: x += 0.5 * s.astype(np.complex64)
        return x * 127 * 10 ** ((self.gain - 30) / 20)          # in 8-bit sample units, like an RTL-SDR or ESP32

    def spectrum(self, fc, ms, bw=None, rate=None, bins=None, dc_khz=None, res=None):
        self.tune(fc); fs = self.caps.rates[rate or 0]; bins = bins or fft_bins(fs, res) or 256
        chunks = [self._synth(fs, bins * 16) for _ in range(max(1, int(ms // 5)))]
        ax, m, x, n = hostdsp.spectrum_from_iq(chunks, fs, fc, bins, dc_khz)
        if bw and bw < fs / 1e6:
            keep = np.abs(ax - fc) <= bw / 2; ax, m, x = ax[keep], m[keep], x[keep]
        return ax, m, x, n

    def capture_iq(self, fc, rate, n=None, bw=None):
        if fc is not None: self.tune(fc)
        fs = self.caps.rates[rate]; n = min(n or 16384, self.caps.max_iq)
        x = self._synth(fs, n)
        raw = np.clip(np.round(np.stack([x.real, x.imag], 1)), -128, 127).astype(np.int16)
        return x, fs, raw

    def record(self, rate, seconds, squelch_db=6, keep_going=None, max_samples=16_000_000, bits=8, burst_us=0, on_frame=None):
        """A link that sends 100 us every 4.5 ms on the tuned frequency + 0.6 MHz, and an answer 460 us later."""
        fs = self.caps.rates[rate]; r = self.rng; out = []; total = int(fs * (min(seconds, 0.46) if on_frame else seconds)); pad = int(16e-6 * fs)
        noise = lambda n: 2 * (r.standard_normal(n) + 1j * r.standard_normal(n))
        pairs = lambda x: np.clip(np.round(np.stack([x.real, x.imag], 1)), -127, 127).astype(np.int8)
        if not squelch_db: out = [(0, pairs(noise(min(total, 4_000_000))))]
        else:
            n = int(100e-6 * fs); t = np.arange(n) / fs
            for at in np.arange(int(1e-3 * fs), total - int(2e-3 * fs), int(4.5e-3 * fs)):
                for lag, a in ((0, 60), (460e-6, 20)):
                    x = noise(n + 2 * pad); x[pad:pad + n] += a * np.exp(2j * np.pi * 0.6e6 * t); out.append((int(at + lag * fs) - pad, pairs(x)))
        if on_frame:
            end = time.monotonic() + seconds; k = 0
            while time.monotonic() < end and not (keep_going and not keep_going()):
                for at, x in out[:200]: on_frame(at + k, x, 0)
                k += int(fs * 0.45); time.sleep(0.45)
            out = []
        return out, dict(fs=fs, ts=time.time() - seconds, samples=total, lost=0, squelch_db=squelch_db, bits=bits, ended="")

    def stream(self, fc, rate, seconds, chunk=65536):
        """Gap-free I/Q with three test stations carrying a 1 kHz tone: FM broadcast at 98.5 MHz, AM voice at 121.5 MHz
        and FM voice at 162.55 MHz (for the audio demodulators)."""
        if fc is not None: self.tune(fc)
        fs = self.caps.rates[rate]; n0 = 0; t0 = time.time(); end = time.monotonic() + seconds
        while time.monotonic() < end:
            t = (n0 + np.arange(chunk)) / fs; n0 += chunk; tone = np.sin(2 * np.pi * 1000 * t)
            x = (np.random.normal(size=chunk) + 1j * np.random.normal(size=chunk)).astype(np.complex64) * 0.02
            for f_mhz, kind in AUDIO_SCENE:
                off = (f_mhz - self.fc) * 1e6
                if abs(off) > fs / 2: continue
                if kind == "am": x += (1 + 0.6 * tone) * np.exp(2j * np.pi * off * t) * 0.5
                else:
                    dev = 37.5e3 if kind == "wfm" else 3e3
                    x += 0.5 * np.exp(2j * np.pi * off * t + 1j * dev / 1000 * (1 - np.cos(2 * np.pi * 1000 * t)))
            s = call_signal(self.fc, fs, chunk, t0 + (n0 - chunk) / fs)
            if s is not None: x += 0.5 * s
            time.sleep(chunk / fs * 0.9)                    # about real time
            yield x.astype(np.complex64), None

    def status(self):
        return [["Gain", f"{self.gain:g} dB"], ["Receives", "24–6000 MHz (simulated)"]]


DRIVERS = [SimDriver]
