"""The receiver plugin interface.

A *driver* knows one family of hardware (ESP-SDR boards, RTL-SDR dongles, ...). It finds devices (`discover`),
identifies them, manages their firmware, resets them, and opens them as a *receiver*. A receiver is one opened device:
it tunes, measures a spectrum and captures raw I/Q, and describes what it can do in `Caps`.

The supervisor (rxd.py) calls the driver; the scanner worker (scanner.py) drives an opened receiver. Neither knows which
hardware it is talking to. See docs/plugins.md for how to write one.
"""
from dataclasses import dataclass, field, asdict
import numpy as np


class DeviceGone(Exception):
    """The device is no longer there (unplugged, dropped off USB)."""


class NotAnswering(Exception):
    """The device is present but doesn't respond."""


@dataclass
class Caps:
    """What an opened receiver can do. Frequencies in MHz, rates in Hz."""
    ranges: list                      # [(lo, hi)] where reception was measured to work
    rates: dict                       # {code: Hz} raw I/Q sample rates; code is whatever the driver understands
    bw_max: float                     # widest span one tuning can cover cleanly (analog filter or sample rate), MHz
    bw_min: float = 0.0               # narrowest analog filter setting, MHz (0 = none)
    gain: tuple = (0, 50, 30)         # (min, max, default) in driver units
    spectrum: str = "host"            # "onboard": the device computes the FFT; "host": computed here from raw I/Q
    max_iq: int = 16380               # samples per raw capture
    iq_seconds: float = 0.1           # typical wall time of one raw capture (decides how many the scanner takes)
    xtal: float = 0.0                 # crystal MHz: the receiver's own spurs sit at multiples of it (0 = none known)
    spur_width: float = 0.35          # MHz around each spur to interpolate over
    features: set = field(default_factory=set)   # optional abilities, e.g. {"wifi_survey", "z154_survey", "capsniff", "gapfree", "gapfree4"}
    units: str = "dB (relative, fixed gain)"
    chip: str = ""                    # short hardware name for labels, e.g. "ESP32-C5", "RTL2832U + R820T2"
    rec_rates: dict = field(default_factory=dict)   # {code: Hz} slower rates that only recordings without gaps can have

    def covers(self, lo, hi):
        return any(a <= lo and hi <= b for a, b in self.ranges)

    def to_json(self):
        d = asdict(self); d["features"] = sorted(self.features); d["rates"] = {str(k): v for k, v in self.rates.items()}
        return d


@dataclass
class Candidate:
    """A device a driver found. `key` is a stable hardware identity (MAC address, USB serial); `address` is how to reach it
    right now (a tty, a device index) and can change between plug-ins."""
    driver: str
    key: str
    address: str
    label: str
    state: str = "unidentified"       # ready | needs_firmware | unidentified | busy | error | unsupported
    summary: str = ""
    details: list = field(default_factory=list)   # [[label, value]] shown on the hardware card
    usb: str = ""                     # vid:pid
    profile: str = ""                 # driver-specific model id (e.g. "esp32c5"); decides the receiver's capabilities
    info: dict = field(default_factory=dict)

    @property
    def uid(self):
        return f"{self.driver}:{self.key}"

    def to_json(self):
        return asdict(self)


class Job:
    """Progress of a slow driver operation (identify, flash, reset), shown on the hardware card and the touchscreen."""
    def __init__(self, sink=None):
        self.state, self.pct, self.msg, self.lines = "running", None, "", []
        self._sink = sink

    def update(self, pct=None, msg=None):
        if pct is not None: self.pct = pct
        if msg is not None: self.msg = msg
        if self._sink: self._sink(self)

    def log(self, line):
        self.lines = (self.lines + [line])[-12:]
        if self._sink: self._sink(self)

    def to_json(self):
        return dict(state=self.state, pct=self.pct, msg=self.msg, log=self.lines)


# Settings every receiver has, whatever its driver; the scanner itself acts on them.
COMMON_SETTINGS = [dict(key="unknown_iq", label="Capture unknown signals", type="toggle", default=True,
                        help="When a sweep shows a signal the scanner can't name, pause sweeping for up to 20 s to record and "
                             "decode it. Waits while you listen, follow or record.")]


class Driver:
    """One family of hardware. Subclasses override what applies; the defaults say "not supported"."""
    name = "base"                     # short id, used in device uids and plugin settings
    title = "Receiver"                # shown in the hardware panel
    id_prefix = "rx"                  # receivers get ids like rx0, rx1 unless legacy_id() says otherwise

    # -- finding and identifying --
    def discover(self, owned=()):
        """Devices present now, as Candidates. `owned`: addresses a running worker holds; don't open those."""
        return []

    def identify(self, cand, job):
        """Talk to the device to find out exactly what it is (may take seconds). Returns the updated Candidate."""
        return cand

    def find(self, key):
        """The device with this hardware key, without disturbing any other device (a worker reconnecting uses this)."""
        for c in self.discover(owned={key}):
            if c.key == key: return c
        return None

    def caps_hint(self, cand):
        """Capabilities before the device is opened (for the band table), or None. The running worker reports exact ones."""
        return None

    def legacy_id(self, cand):
        """A fixed receiver id for this device, if it has one (keeps history from before plugins). None = assign one."""
        return None

    # -- firmware --
    def firmware(self, cand):
        """{"managed": bool, "installed": str|None, "available": str|None, "update": bool}."""
        return dict(managed=False, installed=None, available=None, update=False)

    def flash(self, cand, job):
        raise NotImplementedError(f"{self.title} has no firmware to install")

    # -- control --
    def open(self, cand, settings):
        """Open the device for receiving. Returns a Receiver."""
        raise NotImplementedError

    def reset(self, cand, job, hard=False):
        """Reset the device (soft: its own reset line or command; hard: a USB-level reset). Returns a short message."""
        raise NotImplementedError(f"{self.title} can't be reset from here")

    def actions(self, cand, running):
        """Extra hardware-card buttons: [dict(id, label, confirm=None)]. `running`: a worker has it open."""
        return []

    def action(self, cand, act, job, args):
        raise ValueError(f"unknown action {act}")

    def settings(self, cand):
        """Settings form for this device: [dict(key, label, type="number"|"toggle", min, max, default, help)]."""
        return []


class Receiver:
    """One opened device. Frequencies in MHz."""
    caps: Caps = None
    info: str = ""                    # firmware / driver version line for the hardware card

    def __init__(self):
        self.settings = {}

    # -- basic control --
    def configure(self, settings):
        """Apply settings from the hardware panel (gain etc.). Returns notes for the log."""
        self.settings.update(settings)
        return []

    def tune(self, mhz):
        raise NotImplementedError

    def set_gain(self, gain):
        raise NotImplementedError

    def set_bandwidth(self, mhz):
        """Analog filter width; devices without one ignore it."""

    # -- measurement --
    def spectrum(self, fc, ms, bw=None, rate=None, bins=None, dc_khz=None, res=None):
        """Average and peak-hold spectrum around `fc` for `ms` milliseconds. `bw`: keep only this span (MHz) around fc;
        `rate`/`bins`: sample-rate code and FFT size (None = the receiver's default); `res`: wanted bin width in MHz, a hint
        for receivers that choose their own FFT size; `dc_khz`: notch this much around the LO.
        Returns (freq_axis_mhz, mean_db, max_db, n_ffts). The LO's DC spike is already interpolated over."""
        raise NotImplementedError

    def capture_iq(self, fc, rate, n=None, bw=None):
        """One raw capture at sample-rate code `rate`. Returns (complex64 samples, fs_hz, raw_int16_or_None).
        raw_int16 (shape n×2) is the wire values, used for clipping checks; None if not available."""
        raise NotImplementedError

    def record(self, rate, seconds, squelch_db=6, keep_going=None, max_samples=16_000_000, bits=8, burst_us=0, on_frame=None, hop=None):
        """Only with the feature "gapfree": listen without a break for `seconds` at rate code `rate`, where it's tuned, and keep what
        is squelch_db over the noise. bits=4, only with the feature "gapfree4": coarser samples, so that a busy signal lasts longer. burst_us, same feature: only the start of each burst (0 dB keeps everything, as long as the receiver's memory lasts). keep_going() is asked now and
        then; False ends it. With on_frame, each stretch goes to on_frame(first sample number, samples, samples lost before it) as it arrives,
        isn't collected and max_samples doesn't count. Returns (stretches, info): a stretch is (first sample number, int8 array n x 2 of I and Q), info has
        fs, ts (unix time of sample 0), samples (recorded, silence included), lost (of those), ended ("" or why it ended early) and
        full_from (the sample from which much was lost, because there was more signal than the receiver can pass on; else None).
        hop=(MHz, period, packet, longest, settle in us), only with the feature "gapfree_hop": follow packets that come on the tuned frequency and this one
        in turn; on_frame then gets a fourth value, 1 for the second frequency."""
        raise NotImplementedError

    def stream(self, fc, rate, seconds, chunk=65536):
        """Continuous I/Q for `seconds` (for listeners such as rtl_433): yields (complex64 samples, raw or None): raw is the
        centred int16 values (n x 2), or the receiver's own unsigned bytes (uint8, cu8) where that's what it sends.
        The default strings captures together, with small gaps between them; receivers that can stream override it."""
        import time
        if fc is not None: self.tune(fc)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            x, fs, raw = self.capture_iq(None, rate, chunk)
            if x is not None: yield x, raw

    # -- planning (defaults suit most receivers; override to hand-tune) --
    def plan(self, band_key, band):
        """How to sweep a band: dict(los=[MHz], bw=MHz, join="nearest"|"split", split=MHz, spurs=bool, cover=(lo, hi))."""
        return generic_plan(self.caps, band)

    def iq_plan(self, lo, hi):
        """LO, rate code, sample rate and filter for a "Capture I/Q" selection: (fc, code, fs, bw)."""
        rates = sorted(self.caps.rates.items(), key=lambda kv: kv[1])
        span = hi - lo; c = (lo + hi) / 2
        fc = c - span / 2 - span * 0.15 if span < self.caps.bw_max * 0.3 else c    # narrow: LO beside it, away from DC
        need = 2 * max(abs(hi - fc), abs(lo - fc)) * 1e6 * 1.15
        code, fs = next(((k, v) for k, v in rates if v >= need), rates[-1])
        return fc, code, fs, min(self.caps.bw_max, fs / 1e6)

    def slow_plan(self, lo, hi, msps, slower=None):
        """The same at about msps million samples a second: where a capture is limited by memory, a slower rate makes it longer.
        The centre is tuned, on a whole MHz, and never slower than the range needs. The filter is at its narrowest, and signals
        between half the rate and the filter's edge fold in. slower: more rates {code: samples a second} that a recording can have,
        halved from the lowest one by a filter in the receiver, which keeps the middle 64% clean."""
        fc = float(round((lo + hi) / 2)); need = max(2.1e6 * max(hi - fc, fc - lo), msps * 1e6 * 0.99); rates = sorted(self.caps.rates.items(), key=lambda kv: kv[1])
        code, fs = next(((k, v) for k, v in sorted((slower or {}).items(), key=lambda kv: kv[1]) if v >= max(msps * 0.99e6, 2e6 * max(hi - fc, fc - lo) / 0.64)), None) \
            or next(((k, v) for k, v in rates if v >= need), rates[-1])
        return fc, code, fs, max(getattr(self.caps, "bw_min", None) or 0, min(self.caps.bw_max, fs / 1e6))

    def focus_plan(self, lo, hi):
        """Fine-resolution sweep of a chosen range: dict(lo, hi, rate, bins, bw, los, step, freq)."""
        rates = sorted(self.caps.rates.items(), key=lambda kv: kv[1])
        code, fs = rates[-1]
        span_per = min(self.caps.bw_max, fs / 1e6 * 0.8)
        n = max(1, int(np.ceil((hi - lo) / span_per)))
        los = [lo + span_per * (k + 0.5) for k in range(n)] if n > 1 else [(lo + hi) / 2]
        bins = 1024
        df = fs / 1e6 / bins
        return dict(lo=lo, hi=hi, rate=code, bins=bins, bw=span_per, los=los, step=df, freq=np.arange(lo, hi + df / 2, df))

    # -- extras --
    def jobs(self):
        """On-device extras run between sweeps (e.g. the ESP32-C5's own Wi-Fi survey). Returns [callable(ctx) -> str|None]."""
        return []

    def tasks(self, bands):
        """Those of its extras that can be given a share of the receiver's time (timeshare.py): [dict(id, title, about, run=fn(ctx),
        turn_s=how long one takes, every_s=how often jobs() runs it, ready=fn(ctx) -> bool)]. When ctx.scheduled is set they
        are called one by one, and jobs() must leave them out. jobs() names the one it ran by its id in what it returns."""
        return []

    def status(self):
        """Extra [label, value] rows for the hardware card."""
        return []

    def close(self):
        pass


def fft_bins(fs, res, lo=64, hi=8192):
    """FFT size whose bin width is about `res` MHz at sample rate `fs` Hz (a power of two)."""
    if not res: return None
    return int(min(hi, max(lo, 2 ** int(np.ceil(np.log2(fs / 1e6 / res))))))


def generic_plan(caps, band):
    """LOs every usable-span MHz across the part of the band this receiver hears. The LO's own DC spike is notched out
    of every spectrum, so the tunings are slid (using the slack at the band edges, or one extra tuning) to keep LOs off
    the signals the band expects (band["known"]) and the middle of its regions."""
    use = caps.bw_max * 0.85
    if use >= 10: use = int(use) // 5 * 5
    lo = max(band["f_lo"], min(a for a, b in caps.ranges if b > band["f_lo"]))
    hi = min(band["f_hi"], max(b for a, b in caps.ranges if a < band["f_hi"]))
    span = hi - lo
    avoid = [(k[0] + k[1]) / 2 for k in band.get("known") or []] + [(r[1] + r[2]) / 2 for r in (band.get("regions") or {}).values()]
    guard = max(0.03, 3 * band.get("step", 0.01), use * 0.02)
    best = None
    for n in (max(1, int(np.ceil(span / use - 1e-9))), max(1, int(np.ceil(span / use - 1e-9))) + 1):
        slack = n * use - span
        for frac in (0, 0.25, -0.25, 0.5, -0.5, 0.125, -0.125, 0.375, -0.375):
            start = lo + (span - n * use) / 2 + use / 2 + frac * slack
            los = [round(start + k * use, 3) for k in range(n)]
            if not avoid or min(abs(l - a) for l in los for a in avoid) >= guard:
                best = los; break
        if best: break
    if best is None:
        n = max(1, int(np.ceil(span / use - 1e-9))); start = lo + (span - n * use) / 2 + use / 2
        best = [round(start + k * use, 3) for k in range(n)]
    return dict(los=best, bw=caps.bw_max, join="nearest", spurs=bool(caps.xtal), cover=(lo, hi))
