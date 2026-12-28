"""RTL-SDR dongles (RTL2832U + R820T/R820T2/R828D, E4000, FC0012/13, FC2580): Nooelec NESDR, RTL-SDR Blog V3/V4 and the
rest. Receive-only by design: the chip has no transmitter.

Talks to librtlsdr directly through ctypes (sudo apt install librtlsdr0), so there is no Python dependency. The spectrum
is computed on the Pi from raw I/Q (the dongle has no on-chip FFT): up to 2.4 MS/s, so each tuning covers about 2 MHz
and a 26 MHz band needs about 15 tunings.

The kernel's DVB-T TV driver grabs these dongles first; scripts/install.sh blacklists it (system/modprobe.d). The driver
shows that as the reason when it happens.
"""
import os, sys, time, ctypes, ctypes.util, logging
import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path: sys.path.insert(0, HERE)

from receivers.base import Driver, Receiver, Caps, Candidate, DeviceGone, NotAnswering, fft_bins
from receivers import hostdsp, usbutil

log = logging.getLogger("airscan.rtlsdr")

# USB ids librtlsdr knows (the common ones; the full list is in librtlsdr's known_devices table)
USB_IDS = {"0bda:2838": "Generic RTL2832U OEM", "0bda:2832": "Generic RTL2832U", "0ccd:00a9": "Terratec Cinergy T Stick Black",
           "0ccd:00b3": "Terratec NOXON DAB/DAB+", "0ccd:00d3": "Terratec Cinergy T Stick RC", "185b:0620": "Compro Videomate U620F",
           "185b:0650": "Compro Videomate U650F", "1f4d:b803": "GTek T803", "1f4d:c803": "Lifeview LV5TDeluxe", "1b80:d393": "GIGABYTE GT-U7300",
           "1b80:d394": "DIKOM USB-DVBT HD", "1b80:d395": "Peak 102569AGPK", "1b80:d39d": "SVEON STV20", "1d19:1101": "Dexatek DK DVB-T Dongle",
           "1d19:1102": "Dexatek DK DVB-T Dongle", "1d19:1103": "Dexatek Technology Ltd. DK 5217 DVB-T Dongle", "0458:707f": "Genius TVGo DVB-T03"}
TUNERS = {0: "unknown", 1: "E4000", 2: "FC0012", 3: "FC0013", 4: "FC2580", 5: "R820T/R820T2", 6: "R828D"}
# Tuning ranges by tuner (MHz). R820T2 dongles usually lock to about 1766 MHz; E4000 has a gap around 1100-1250 MHz.
TUNER_RANGES = {1: [(52, 1100), (1250, 2200)], 2: [(22, 948)], 3: [(22, 1100)], 4: [(146, 308), (438, 924)],
                5: [(24, 1766)], 6: [(24, 1766)], 0: [(24, 1766)]}
# Sample rates (Hz). Above 2.4 MS/s most dongles drop samples over USB; 225-300 kHz and 0.9-3.2 MHz are the legal ranges.
RATES = {2400000: 2.4e6, 2048000: 2.048e6, 1024000: 1.024e6, 250000: 250e3}
DEFAULT_RATE = 2400000
# uint16 (I in the low byte, Q in the high byte, as the dongle sends them) -> complex64, centred on 128
_v = np.arange(65536)
_LUT = ((_v & 0xFF) - 128).astype(np.float32) + 1j * ((_v >> 8) - 128).astype(np.float32)
_LUT = _LUT.astype(np.complex64); del _v


_ASYNC_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p)
USB_BYTES, USB_BUFFERS = 65536, 32      # a stream's transfers: 2 MB waiting at any time, 0.4 s at 2.4 MS/s (Linux allows 16 MB)
STALL_S = 5.0                           # no samples for this long: the dongle is gone


class _Lib:
    """Lazy ctypes binding. AIRSCAN_LIBRTLSDR points at another library (the tests use a fake one)."""
    _lib = None
    _error = None

    @classmethod
    def get(cls):
        if cls._lib is not None or cls._error is not None: return cls._lib
        path = os.environ.get("AIRSCAN_LIBRTLSDR") or ctypes.util.find_library("rtlsdr")
        try:
            if not path: raise OSError("librtlsdr not found")
            L = ctypes.CDLL(path)
        except OSError as e:
            cls._error = str(e); return None
        vp, u32, i32, cp = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_char_p
        sig = {"rtlsdr_get_device_count": (u32, []), "rtlsdr_get_device_name": (cp, [u32]),
               "rtlsdr_get_device_usb_strings": (i32, [u32, cp, cp, cp]), "rtlsdr_get_index_by_serial": (i32, [cp]),
               "rtlsdr_open": (i32, [ctypes.POINTER(vp), u32]), "rtlsdr_close": (i32, [vp]),
               "rtlsdr_set_center_freq": (i32, [vp, u32]), "rtlsdr_get_center_freq": (u32, [vp]),
               "rtlsdr_set_sample_rate": (i32, [vp, u32]), "rtlsdr_get_tuner_type": (i32, [vp]),
               "rtlsdr_get_tuner_gains": (i32, [vp, ctypes.POINTER(i32)]), "rtlsdr_set_tuner_gain_mode": (i32, [vp, i32]),
               "rtlsdr_set_tuner_gain": (i32, [vp, i32]), "rtlsdr_set_agc_mode": (i32, [vp, i32]),
               "rtlsdr_set_freq_correction": (i32, [vp, i32]), "rtlsdr_reset_buffer": (i32, [vp]),
               "rtlsdr_read_sync": (i32, [vp, vp, i32, ctypes.POINTER(i32)]), "rtlsdr_set_direct_sampling": (i32, [vp, i32])}
        for name, (res, args) in sig.items():
            f = getattr(L, name); f.restype = res; f.argtypes = args
        for name, args in (("rtlsdr_set_bias_tee", [vp, i32]), ("rtlsdr_set_tuner_bandwidth", [vp, u32])):   # newer versions only
            if hasattr(L, name):
                f = getattr(L, name); f.restype = i32; f.argtypes = args
        if hasattr(L, "rtlsdr_read_async") and hasattr(L, "rtlsdr_cancel_async"):
            L.rtlsdr_read_async.restype = i32; L.rtlsdr_read_async.argtypes = [vp, _ASYNC_CB, vp, u32, u32]
            L.rtlsdr_cancel_async.restype = i32; L.rtlsdr_cancel_async.argtypes = [vp]
        cls._lib = L
        return L


def _usb_strings(L, i):
    m, p, s = (ctypes.create_string_buffer(256) for _ in range(3))
    if L.rtlsdr_get_device_usb_strings(i, m, p, s) != 0: return None, None, None
    return m.value.decode(errors="replace"), p.value.decode(errors="replace"), s.value.decode(errors="replace")


def _kernel_driver(d):
    """Name of the kernel driver bound to the dongle's interface (dvb_usb_rtl28xxu means the TV driver has it)."""
    for itf in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        link = os.path.join(d, itf, "driver")
        if ":" in itf and os.path.islink(link): return os.path.basename(os.readlink(link))
    return None


class RtlSdrDriver(Driver):
    name = "rtlsdr"
    title = "RTL-SDR dongle"
    id_prefix = "rtl"

    def discover(self, owned=()):
        devs = usbutil.usb_devices(USB_IDS)
        L = _Lib.get()
        if not devs and not L: return []
        out = []
        lib_list = []
        if L:
            for i in range(L.rtlsdr_get_device_count()):
                m, p, s = _usb_strings(L, i)
                lib_list.append(dict(index=i, maker=m, product=p, serial=s, name=(L.rtlsdr_get_device_name(i) or b"").decode()))
        serials = [x["serial"] for x in lib_list]
        if not devs and lib_list:                       # no sysfs (tests, other OSes): trust librtlsdr's list
            devs = [(None, dict(vid="", pid="", serial=x["serial"], product=x["product"], maker=x["maker"], path=f"idx{x['index']}"))
                    for x in lib_list]
        for n, (d, I) in enumerate(devs):
            serial = I.get("serial") or ""
            unique = serial and serials.count(serial) <= 1 and sum(1 for _, J in devs if J.get("serial") == serial) <= 1
            key = ("sn" + serial) if unique else f"{serial or 'nosn'}@{I['path']}"
            index = next((x["index"] for x in lib_list if unique and x["serial"] == serial), n if n < len(lib_list) else None)
            usb = f"{I['vid']}:{I['pid']}" if I.get("vid") else ""
            c = Candidate(driver=self.name, key=key, address=f"rtl:{key}", label="RTL-SDR", usb=usb, profile="rtlsdr",
                          info=dict(index=index, serial=serial, product=I.get("product"), maker=I.get("maker"),
                                    model=USB_IDS.get(usb, ""), busnum=I.get("busnum"), devnum=I.get("devnum")))
            kd = _kernel_driver(d) if d else None
            if c.address in owned or key in owned:
                c.state, c.summary = "ready", "receiving"
            elif not L:
                c.state, c.summary = "unsupported", "librtlsdr not installed: sudo apt install librtlsdr0"
            elif kd and kd.startswith("dvb"):
                c.state, c.summary = "error", f"the kernel TV driver ({kd}) has it; blacklist it (scripts/install.sh does) and replug"
            elif index is None:
                c.state, c.summary = "error", "librtlsdr can't see it (permissions? see docs/hardware.md)"
            else:
                c.state, c.summary = "ready", "ready"
            c.details = [["USB", f"{usb} · {c.info['model'] or 'RTL2832U'}" if usb else "–"],
                         ["Product", " · ".join(x for x in (I.get("maker"), I.get("product")) if x) or "–"],
                         ["Serial", serial or "–"], ["Firmware", "none (driver only)"]]
            if kd: c.details.append(["Kernel driver", kd])
            out.append(c)
        return out

    def legacy_id(self, cand):
        return None

    def caps_hint(self, cand):
        return Caps(ranges=TUNER_RANGES[5], rates=RATES, bw_max=round(RATES[DEFAULT_RATE] / 1e6 * 0.8, 2), gain=(0, 49.6, 30),
                    spectrum="host", max_iq=262144, iq_seconds=0.15, xtal=28.8, spur_width=0.004, chip="RTL2832U")

    def firmware(self, cand):
        return dict(managed=False, installed=None, available=None, update=False, note="no firmware: librtlsdr drives the chip directly")

    def open(self, cand, settings):
        return RtlSdrReceiver(cand, settings)

    def reset(self, cand, job, hard=False):
        """A USB reset re-enumerates the dongle (it has no reset line of its own)."""
        I = cand.info
        if not (I.get("busnum") and I.get("devnum")): raise ValueError("USB address unknown")
        msg = usbutil.usb_reset(I["busnum"], I["devnum"]); job.update(msg=msg); return msg

    def actions(self, cand, running):
        return [dict(id="reset", label="USB reset")] if cand.info.get("busnum") else []

    def settings(self, cand):
        return [dict(key="gain", label="Tuner gain (dB)", type="number", default=30, min=0, max=50, step=0.1,
                     help="Manual tuner gain; the nearest gain the tuner supports is used. Higher shows weaker signals; strong nearby transmitters overload it."),
                dict(key="dwell_ms", label="Dwell per tuning (ms)", type="number", default=120, min=20, max=2000,
                     help="Samples averaged per 2 MHz tuning. A 26 MHz band (915 ISM) takes about 15 tunings."),
                dict(key="ppm", label="Frequency correction (ppm)", type="number", default=0, min=-100, max=100,
                     help="TCXO dongles (Nooelec NESDR Smart, RTL-SDR Blog) need 0-1 ppm; cheap ones up to ±60."),
                dict(key="bias_tee", label="Bias tee (5 V on the antenna)", type="toggle", default=False,
                     help="Powers an LNA or active antenna through the coax. Only dongles with a switchable one (RTL-SDR Blog V3/V4); "
                          "Nooelec's SMArTee has one that's always on, the plain SMArt has none. Never with a DC-shorted antenna."),
                dict(key="hf_direct", label="HF by direct sampling", type="select", default="auto",
                     options=[dict(value="auto", label="Automatic (on for dongles built for it)"), dict(value="on", label="On"), dict(value="off", label="Off")],
                     help="Below 24 MHz the tuner is bypassed and the RTL chip samples the antenna directly (its Q input): "
                          "0.1-28.8 MHz with no extra hardware. On by default for dongles built for it (Nooelec NESDR SMArt v5, "
                          "RTL-SDR Blog V3). Weaker than an upconverter or a V4: no gain control and no filtering, so strong "
                          "stations above 14.4 MHz also show mirrored below it. Use a long wire or HF antenna."),
                dict(key="upconverter_mhz", label="Upconverter offset (MHz)", type="number", default=0, min=0, max=200,
                     help="With an HF upconverter (e.g. Nooelec Ham It Up: 125) between antenna and dongle: the dongle then covers "
                          "HF (0.1-65 MHz) instead of VHF/UHF. 0 = none. An RTL-SDR Blog V4 has HF built in and needs none."),
                dict(key="raw_every", label="Raw I/Q captures per sweep", type="number", default=2, min=0, max=10,
                     help="Captures for burst analysis and decoders in each assigned band. 0 turns them off."),
                dict(key="lightning_s", label="Lightning listen time (s)", type="number", default=10, min=0, max=60,
                     help="With the Lightning band assigned: how long the dongle stays at 53 MHz to listen for flashes. 0 turns it off."),
                dict(key="lightning_every_s", label="Listen for lightning every (s)", type="number", default=120, min=20, max=3600,
                     help="It's every 20 s for 20 minutes after a flash. Listening longer and more often catches more flashes; sweeps get slower."),
                dict(key="radio_s", label="Radio station listen time (s)", type="number", default=12, min=0, max=60,
                     help="When the FM band is assigned here, sweeping pauses to record 2 MHz of it for this long, and every station in it is read: "
                          "name, call sign, song (RDS, and HD Radio if nrsc5 is installed). Under 12 s counts as 12. 0 turns it off."),
                dict(key="radio_every_s", label="Read radio stations every (s)", type="number", default=90, min=15, max=3600,
                     help="One 2 MHz part of the FM band per turn, 10 parts in all; parts without stations come up less often."),
                dict(key="listen_s", label="rtl_433 listen time (s)", type="number", default=10, min=0, max=60,
                     help="Sweeping pauses while the dongle listens continuously on 433.92 / 868.3 / 915 MHz and rtl_433 decodes sensors, remotes and meters (needs rtl_433: sudo apt install rtl-433). 0 turns it off."),
                dict(key="listen_gain", label="rtl_433 listen gain (dB)", type="number", default=49.6, min=0, max=50, step=0.1,
                     help="Gain while rtl_433 listens. Its pulse detector needs signals well above the 8-bit converter's "
                          "steps: at the sweep gain (30 dB) a weak sensor sits within a few counts of zero and is never seen. "
                          "Lower it if strong nearby transmitters overload it."),
                dict(key="listen_every_s", label="rtl_433 listen every (s)", type="number", default=60, min=10, max=3600,
                     help="One assigned ISM band per turn. Most sensors transmit every 30-60 s, so longer listens catch more."),
                dict(key="air_s", label="Aircraft listen time (s)", type="number", default=4, min=0, max=60,
                     help="While the 1090 MHz band is assigned: sweeping pauses while the dongle receives aircraft (callsign, position, altitude, speed). 0 turns it off."),
                dict(key="air_every_s", label="Aircraft listen every (s)", type="number", default=30, min=5, max=3600,
                     help="Apart from the sensor bands' turns. More often gives smoother tracks and slower sweeps."),
                dict(key="uat_s", label="978 MHz aircraft listen time (s)", type="number", default=3, min=0, max=60,
                     help="US only, while the 1090 MHz band is assigned: small aircraft that use 978 MHz, and weather for pilots from ground stations. 0 turns it off."),
                dict(key="uat_every_s", label="978 MHz aircraft listen every (s)", type="number", default=120, min=5, max=3600),
                dict(key="acars_s", label="ACARS listen time (s)", type="number", default=8, min=0, max=60,
                     help="While the Airband range is assigned: airliners' text messages near 131 MHz. They're short and rare, so longer and more often catches more. 0 turns it off."),
                dict(key="acars_every_s", label="ACARS listen every (s)", type="number", default=120, min=10, max=3600)]


class RtlSdrReceiver(Receiver):
    def __init__(self, cand, settings):
        super().__init__()
        L = self.L = _Lib.get()
        if not L: raise NotAnswering(_Lib._error or "librtlsdr not available")
        self.cand = cand
        idx = cand.info.get("index")
        if cand.info.get("serial") and cand.key.startswith("sn"):
            j = L.rtlsdr_get_index_by_serial(cand.info["serial"].encode())
            if j >= 0: idx = j
        if idx is None: raise DeviceGone("not found")
        self.dev = ctypes.c_void_p()
        r = L.rtlsdr_open(ctypes.byref(self.dev), int(idx))
        if r < 0: raise NotAnswering(f"rtlsdr_open failed ({r}): in use by another program, or no permission")
        self.tuner = L.rtlsdr_get_tuner_type(self.dev)
        n = L.rtlsdr_get_tuner_gains(self.dev, None)
        g = (ctypes.c_int * max(n, 1))()
        L.rtlsdr_get_tuner_gains(self.dev, g)
        self.gains = sorted(g[i] / 10 for i in range(max(n, 0))) or [0.0]
        L.rtlsdr_set_tuner_gain_mode(self.dev, 1); L.rtlsdr_set_agc_mode(self.dev, 0)
        self.rate = None; self._set_rate(DEFAULT_RATE)
        self._fc = None; self.gain = None; self.ppm = 0; self.bias = False; self.upconv = 0.0
        maker, product, _ = _usb_strings(L, int(idx))
        self.model = " ".join(x for x in (maker, product) if x)
        # RTL-SDR Blog V4 (R828D): its own upconverter covers HF from 500 kHz. Older librtlsdr builds don't switch it in,
        # so check that HF really tunes before claiming it.
        self.v4 = self.tuner == 6 and "v4" in (product or "").lower()
        self.hf = False
        if self.v4:
            self.hf = L.rtlsdr_set_center_freq(self.dev, 10_000_000) == 0 and L.rtlsdr_get_center_freq(self.dev) in range(9_990_000, 10_010_001)
            self._fc = None
        # Direct sampling (Q branch): HF without a tuner, on dongles wired for it (NESDR SMArt v5, RTL-SDR Blog V3).
        # A V4 does HF its own (better) way and ignores it.
        p = (product or "").lower()
        self.ds_capable = (not self.v4) and self.tuner in (5, 6) and hasattr(L, "rtlsdr_set_direct_sampling")
        self.ds_default = self.ds_capable and ("smart v5" in p or "blog v3" in p or "rtlsdrblog" in (maker or "").lower())
        self.ds = False; self.ds_mode = 0
        feats = {"bias_tee"} if hasattr(L, "rtlsdr_set_bias_tee") else set()
        self.caps = Caps(ranges=self._ranges(), rates=RATES, bw_max=round(RATES[DEFAULT_RATE] / 1e6 * 0.8, 2), gain=(self.gains[0], self.gains[-1], 30),
                         spectrum="host", max_iq=262144, iq_seconds=0.15, xtal=28.8, spur_width=0.004, features=feats,
                         chip=f"RTL2832U + {TUNERS.get(self.tuner, '?')}" + (" (RTL-SDR Blog V4)" if self.v4 else ""))
        self.configure(dict(settings))
        self.info = f"librtlsdr · tuner {TUNERS.get(self.tuner, '?')} · {len(self.gains)} gain steps" + \
                    (" · V4 HF " + ("on" if self.hf else "not supported by this librtlsdr (install the RTL-SDR Blog build)") if self.v4 else "")

    def _ranges(self):
        """What the dongle covers now: an upconverter moves it to HF; a V4 or direct sampling adds HF below the tuner's range."""
        if self.upconv: return [(0.1, 65.0)]
        r = TUNER_RANGES.get(self.tuner, TUNER_RANGES[0])
        if self.v4 and self.hf: return [(0.5, r[-1][1])]
        if getattr(self, "ds", False): return [(0.1, r[-1][1])]           # 0.1-28.8 direct, the tuner from 24 up
        return r

    def _ok(self, r, what):
        if r < 0:
            raise DeviceGone(f"{what} failed ({r})") if r in (-1, -4) else RuntimeError(f"{what} failed ({r})")

    def _set(self, what, *a):
        """Change a setting of the dongle. One in thousands of these small USB messages fails (-7 no answer in time, -9 refused),
        mostly right after a stream; the next try goes through."""
        for left in (3, 2, 1, 0):
            r = getattr(self.L, "rtlsdr_" + what)(self.dev, *a)
            if r not in (-7, -9) or not left: return self._ok(r, what)
            log.info("%s failed (%d), trying again", what, r); time.sleep(0.05)

    def _set_rate(self, code):
        if code != self.rate:
            self._set("set_sample_rate", int(code)); self.rate = code

    def tune(self, mhz):
        """Tune to `mhz` (the frequency on the air: an upconverter's offset is added here) and return it."""
        hz = int(round((mhz + self.upconv) * 1e6))
        if hz != self._fc:
            want = 2 if (self.ds and not self.upconv and mhz < 24.0) else 0       # Q branch below the tuner's range
            if want != self.ds_mode:
                self._set("set_direct_sampling", want); self.ds_mode = want
                if not want and self.gain is not None: g, self.gain = self.gain, None; self.set_gain(g)
            self._set("set_center_freq", hz); self._fc = hz
            self._read(16384, raw=False)                    # the PLL settles in a few ms: drop what came in meanwhile
        return hz / 1e6 - self.upconv

    def set_gain(self, g):
        g = min(self.gains, key=lambda x: abs(x - float(g)))
        if g != self.gain:
            self._set("set_tuner_gain", int(round(g * 10))); self.gain = g

    def configure(self, settings):
        self.settings.update(settings); notes = []
        if "gain" in settings:
            old = self.gain; self.set_gain(settings["gain"])
            if old is not None and old != self.gain: notes.append(f"RTL-SDR gain {old:g} → {self.gain:g} dB (its levels shift)")
        if "ppm" in settings and int(settings["ppm"]) != self.ppm:
            r = self.L.rtlsdr_set_freq_correction(self.dev, int(settings["ppm"]))
            if r == 0 or r == -2: self.ppm = int(settings["ppm"])
        if "bias_tee" in settings and hasattr(self.L, "rtlsdr_set_bias_tee"):
            on = bool(settings["bias_tee"]) and settings["bias_tee"] not in ("0", "false", "False")
            if on != self.bias: self.L.rtlsdr_set_bias_tee(self.dev, int(on)); self.bias = on
        if "upconverter_mhz" in settings and float(settings["upconverter_mhz"] or 0) != self.upconv:
            self.upconv = float(settings["upconverter_mhz"] or 0); self._fc = None
            if getattr(self, "caps", None): self.caps.ranges = self._ranges()
            notes.append(f"RTL-SDR upconverter offset {self.upconv:g} MHz: now covers " + ", ".join(f"{a:g}–{b:g}" for a, b in self._ranges()) + " MHz")
        if "hf_direct" in settings or not hasattr(self, "_ds_set"):
            first = not hasattr(self, "_ds_set"); self._ds_set = True
            v = str(settings.get("hf_direct", "auto")).lower()
            on = self.ds_default if v in ("auto", "", "none") else v in ("on", "1", "true")
            on = on and self.ds_capable
            if on != self.ds:
                self.ds = on; self._fc = None
                if not on and self.ds_mode:
                    self.L.rtlsdr_set_direct_sampling(self.dev, 0); self.ds_mode = 0
                if getattr(self, "caps", None):
                    self.caps.ranges = self._ranges()
                    if not first: notes.append("RTL-SDR HF by direct sampling " + ("on: now covers 0.1–28.8 MHz too" if on else "off"))
        if self.gain is None: self.set_gain(30)
        return notes

    def _read(self, n, reset=True, raw=True):
        """n complex samples (n rounded up to a multiple of 256). reset=False continues the stream with no gap.
        raw: True -> also the centred int16 values, "u8" -> the raw unsigned bytes (cu8), False -> None."""
        nbytes = ((2 * n + 511) // 512) * 512
        buf = (ctypes.c_ubyte * nbytes)(); got = ctypes.c_int(0)
        if reset: self.L.rtlsdr_reset_buffer(self.dev)
        r = self.L.rtlsdr_read_sync(self.dev, buf, nbytes, ctypes.byref(got))
        if r < 0: raise DeviceGone(f"read_sync failed ({r})")
        if got.value < 2: raise DeviceGone("read_sync returned no samples")      # what an unplugged dongle does
        a = np.frombuffer(buf, dtype=np.uint8, count=got.value & ~1)
        x = _LUT[a.view("<u2")][:n]                      # one table lookup per sample, straight to complex64
        if raw == "u8": return x, a.reshape(-1, 2)[:n]   # the dongle's own bytes (cu8), for rtl_433 and recordings
        if not raw: return x, None
        return x, (a.reshape(-1, 2).astype(np.int16) - 128)[:n]

    def spectrum(self, fc, ms, bw=None, rate=None, bins=None, dc_khz=None, res=None):
        self._set_rate(rate or DEFAULT_RATE)
        lo = self.tune(fc)
        fs = RATES[self.rate]; bins = bins or fft_bins(fs, res) or 512
        n = max(bins * 4, int(fs * ms / 1000))
        chunks = []
        while n > 0:                                     # ~0.25 s per read keeps memory small on a Pi 3
            k = min(n, 600000); chunks.append(self._read(k, raw=False)[0]); n -= k
        ax, m, x, nff = hostdsp.spectrum_from_iq(chunks, fs, lo, bins, dc_khz or 15)
        if bw and bw < fs / 1e6:                         # outside the usable span the anti-alias filter rolls off
            keep = np.abs(ax - lo) <= bw / 2
            ax, m, x = ax[keep], m[keep], x[keep]
        return ax, m, x, nff

    def capture_iq(self, fc, rate, n=None, bw=None):
        self._set_rate(rate)
        if fc is not None: self.tune(fc)
        x, raw = self._read(min(n or 65536, self.caps.max_iq))
        return x, RATES[self.rate], raw

    def stream(self, fc, rate, seconds, chunk=131072):
        """Gap-free I/Q straight from the dongle's USB stream, in blocks of `chunk` samples. librtlsdr keeps many transfers
        waiting (read_async), on a thread of their own, so samples have somewhere to go while Python is busy. With read_sync
        nothing waits between two calls: now and then a few samples were lost at a block's edge, too few to notice in a
        level or a sensor's message but enough to break what follows a signal's phase for seconds, such as weak RDS."""
        import threading, queue
        self._set_rate(rate)
        if fc is not None: self.tune(fc)
        fs = RATES[self.rate]; size = max(512, 2 * chunk // 512 * 512); usb = min(size, USB_BYTES); want = 2 * int(seconds * fs)
        q = queue.Queue(maxsize=max(8, int(4 * 2 * fs / usb)))              # ~4 s of slack
        stop = threading.Event(); state = dict(got=0, lost=0, r=0)

        def on_data(buf, n, _ctx):
            if stop.is_set(): return
            try: q.put_nowait(ctypes.string_at(buf, n)); state["got"] += n
            except queue.Full: state["lost"] += n                           # the consumer stalled: drop rather than block USB
            if state["got"] >= want: stop.set(); self.L.rtlsdr_cancel_async(self.dev)

        def reader():
            try:
                if hasattr(self.L, "rtlsdr_read_async"): state["r"] = self.L.rtlsdr_read_async(self.dev, cb, None, USB_BUFFERS, usb)
                else:
                    buf = (ctypes.c_ubyte * usb)(); got = ctypes.c_int(0)
                    while not stop.is_set() and state["r"] >= 0 and (state["got"] == 0 or got.value):
                        state["r"] = self.L.rtlsdr_read_sync(self.dev, buf, usb, ctypes.byref(got))
                        if state["r"] >= 0 and got.value: on_data(ctypes.addressof(buf), got.value, None)
            finally: state["over"] = True

        def block(b):
            a = np.frombuffer(b, np.uint8); return _LUT[a.view("<u2")], a.reshape(-1, 2)

        cb = _ASYNC_CB(on_data); self.L.rtlsdr_reset_buffer(self.dev); have = bytearray(); quiet = 0.0
        t = threading.Thread(target=reader, daemon=True); t.start()
        try:
            while True:
                try: have += q.get(timeout=0.25); quiet = 0.0
                except queue.Empty:
                    quiet += 0.25
                    if state.get("over") and q.empty():
                        if stop.is_set(): break
                        raise DeviceGone(f"the stream ended by itself ({state['r']})")       # what an unplugged dongle does
                    if quiet >= STALL_S: raise DeviceGone("the stream stopped")
                    continue
                while len(have) >= size: b = bytes(have[:size]); del have[:size]; yield block(b)
            if len(have) >= 512: yield block(bytes(have[:len(have) // 512 * 512]))
        finally:
            stop.set()
            if t.is_alive() and hasattr(self.L, "rtlsdr_cancel_async"): self.L.rtlsdr_cancel_async(self.dev)
            t.join(timeout=5)                                               # (cb has to live until the reader is done)
            if t.is_alive(): raise DeviceGone("the stream doesn't stop")
            if state["lost"]: log.warning("the scanner was too busy: %.0f ms of samples left out", state["lost"] / 2 / fs * 1000)

    def iq_plan(self, lo, hi):
        span = hi - lo; c = (lo + hi) / 2
        fs = 2.4e6 if span > 0.8 else 1.024e6 if span > 0.2 else 250e3
        code = next(k for k, v in RATES.items() if v == fs)
        fc = c - span / 2 - 0.1 * fs / 1e6 if span < fs / 1e6 * 0.3 else c     # narrow: keep it off the DC spike
        return fc, code, fs, fs / 1e6 * 0.8

    def focus_plan(self, lo, hi):
        span = hi - lo
        code = 1024000 if span <= 0.7 else DEFAULT_RATE
        fs = RATES[code]; use = fs / 1e6 * 0.75
        n = max(1, int(np.ceil(span / use)))
        los = [lo + use * (k + 0.5) for k in range(n)] if n > 1 else [(lo + hi) / 2]
        bins = 2048 if span <= 3 else 1024
        df = fs / 1e6 / bins
        return dict(lo=lo, hi=hi, rate=code, bins=bins, bw=use, los=los, step=df, freq=np.arange(lo, hi + df / 2, df))

    def status(self):
        return [["Tuner", TUNERS.get(self.tuner, "?")], ["Gain", f"{self.gain:g} dB (manual; {self.gains[0]:g}–{self.gains[-1]:g})"],
                ["Receives", ", ".join(f"{a}–{b}" for a, b in self.caps.ranges) + " MHz"],
                ["Sample rate", f"{RATES[self.rate] / 1e6:g} MS/s"], ["Correction", f"{self.ppm} ppm"]] + \
               ([["Model", self.model]] if getattr(self, "model", "") else []) + \
               ([["HF", "built in (V4), 0.5–28.8 MHz" if self.hf else "V4 detected, but this librtlsdr can't switch HF in"]] if getattr(self, "v4", False) else []) + \
               ([["Upconverter", f"+{self.upconv:g} MHz (covers 0.1–65 MHz)"]] if getattr(self, "upconv", 0) else []) + \
               ([["HF", "direct sampling (Q branch), 0.1–28.8 MHz" + (" · in use now" if self.ds_mode else "")]] if getattr(self, "ds", False) and not self.upconv else []) + \
               ([["Bias tee", "on"]] if self.bias else [])

    def close(self):
        dev, self.dev = getattr(self, "dev", None), None      # closing twice would free the handle twice (a crash)
        if not dev: return
        try:
            if self.bias: self.L.rtlsdr_set_bias_tee(dev, 0)
            self.L.rtlsdr_close(dev)
        except Exception:
            pass


DRIVERS = [RtlSdrDriver]
