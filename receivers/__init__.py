"""Receiver plugins: the drivers that manage hardware, and the extension points for bands, classifiers and decoders.

Plugins come from three places, loaded in this order:
  1. built in: receivers/esp_sdr.py, receivers/rtlsdr.py, receivers/sim.py (the simulator is idle unless AIRSCAN_SIM is set)
  2. drop-in files: plugins/*.py next to the app (or AIRSCAN_PLUGIN_DIR), each with a register(api) function
  3. installed packages that declare an "airscan.plugins" entry point pointing at a register(api) function

A plugin module either lists DRIVERS = [DriverClass, ...] or defines register(api) and calls:
  api.add_driver(DriverClass)                      a new kind of hardware
  api.add_band(key, label=..., f_lo=..., f_hi=..., step=..., regions=...)     a new band to sweep
  api.add_classifier(band, fn)                     fn(mean_db, max_db, freq, ts) -> [detections] for a band
  api.add_decoder(kind, fn)                        fn(x, fs, fc, raw8) -> dict, for raw captures of that kind
  api.add_raw_jobs(band, fn)                       fn(state) -> (kind, target, fc_mhz, min_rate_hz) for raw captures in a band
  api.add_listener(band, name, fn)                 fn(rx, band, seconds) -> [decodes]: listen continuously for a few seconds
                                                   (rtl_433 for the ISM bands is one: receivers/rtl433.py; radio.py: stations; adsb.py, uat978.py: aircraft)
AIRSCAN_DRIVERS=esp_sdr,rtlsdr limits which drivers run. See docs/plugins.md.
"""
import os, sys, glob, logging, importlib, importlib.util

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path: sys.path.insert(0, HERE)

log = logging.getLogger("airscan.plugins")
BUILTIN = ["receivers.esp_sdr", "receivers.rtlsdr", "receivers.sim", "receivers.rtl433", "receivers.datarx", "receivers.radio", "receivers.adsb", "receivers.uat978", "receivers.lightning"]

DRIVERS = {}          # name -> Driver instance
CLASSIFIERS = {}      # band -> [fn]
DECODERS = {}         # kind -> [fn]
RAW_JOBS = {}         # band -> fn
LISTENERS = {}        # band -> [(name, fn)]
LOADED = []           # (source, module name, error or None)
_done = False


class PluginAPI:
    def __init__(self, source):
        self.source = source

    def add_driver(self, cls):
        d = cls() if isinstance(cls, type) else cls
        allow = [x for x in os.environ.get("AIRSCAN_DRIVERS", "").split(",") if x]
        if allow and d.name not in allow: return
        DRIVERS[d.name] = d

    def add_band(self, key, **kw):
        import bands
        bands.add_band(key, **kw)

    def add_classifier(self, band, fn):
        CLASSIFIERS.setdefault(band, []).append(fn)

    def add_decoder(self, kind, fn):
        DECODERS.setdefault(kind, []).append(fn)

    def add_raw_jobs(self, band, fn):
        RAW_JOBS[band] = fn

    def add_listener(self, band, name, fn):
        L = LISTENERS.setdefault(band, [])
        if name not in [n for n, _ in L]: L.append((name, fn))


def _use(mod, source):
    api = PluginAPI(source)
    if hasattr(mod, "register"): mod.register(api)
    for cls in getattr(mod, "DRIVERS", []): api.add_driver(cls)


def load(force=False):
    """Load every plugin once. Returns DRIVERS."""
    global _done
    if _done and not force: return DRIVERS
    _done = True
    for name in BUILTIN:
        try: _use(importlib.import_module(name), "builtin"); LOADED.append(("builtin", name, None))
        except Exception as e: LOADED.append(("builtin", name, str(e))); log.warning("plugin %s failed to load: %s", name, e)
    pdir = os.environ.get("AIRSCAN_PLUGIN_DIR", os.path.join(HERE, "plugins"))
    for f in sorted(glob.glob(os.path.join(pdir, "*.py"))):
        name = "airscan_plugin_" + os.path.splitext(os.path.basename(f))[0]
        try:
            spec = importlib.util.spec_from_file_location(name, f); mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod); _use(mod, f); LOADED.append(("file", f, None))
        except Exception as e:
            LOADED.append(("file", f, str(e))); log.warning("plugin %s failed to load: %s", f, e)
    try:
        from importlib.metadata import entry_points
        eps = entry_points()
        eps = eps.select(group="airscan.plugins") if hasattr(eps, "select") else eps.get("airscan.plugins", [])
        for ep in eps:
            try:
                fn = ep.load(); fn(PluginAPI(f"package:{ep.name}")); LOADED.append(("package", ep.name, None))
            except Exception as e:
                LOADED.append(("package", ep.name, str(e))); log.warning("plugin %s failed to load: %s", ep.name, e)
    except Exception:
        pass
    return DRIVERS


def driver(name):
    load()
    return DRIVERS.get(name)
