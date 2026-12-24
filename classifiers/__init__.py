"""Signal classifiers, one file each. classify.classify() runs them after its own 2.4 GHz, 5 GHz, DECT and n41 logic.

A classifier is a file in this folder (or a plugin calling api.add_classifier) with

    ORDER = 50                     lower runs first; a finding claims its frequencies, so later files leave them alone
    def applies(c): ...            is this classifier any use for this band? c is a Ctx
    def find(c): ...               returns detections made with c.det(...)

Everything they need is on the Ctx: the sweeps, the frequency axis, and `c.stats`, which measures every bin against
its own surroundings. Nothing here knows which receiver made the sweeps, only the crystals it should distrust.
"""
import glob, importlib, logging, os
import numpy as np

log = logging.getLogger("airscan.classifiers")
_MODS = []


def modules():
    """The classifier files in this folder, in running order."""
    if not _MODS:
        here = os.path.dirname(os.path.abspath(__file__)); found = []       # filled in one go: web requests ask at the same time
        for f in glob.glob(os.path.join(here, "*.py")):
            name = os.path.splitext(os.path.basename(f))[0]
            if name.startswith("_") or name == "bandplan": continue
            found.append(importlib.import_module("classifiers." + name))
        _MODS[:] = sorted(found, key=lambda m: (getattr(m, "ORDER", 50), m.__name__))
    return _MODS


def rolling(a, w, q=50.0):
    """Percentile of `a` over a sliding window of about w bins. Long windows are measured on a thinned grid and joined
    up, which is as good for a floor and keeps a 2000-bin band quick on a Pi."""
    n = len(a); w = int(min(max(3, w), n))
    if w >= n: return np.full(n, np.percentile(a, q))
    pad = np.pad(a, w // 2, mode="reflect")
    pos = np.unique(np.r_[np.arange(0, n, max(1, w // 8)), n - 1])
    idx = pos[:, None] + np.arange(2 * (w // 2) + 1)[None, :]
    return np.interp(np.arange(n), pos, np.percentile(pad[np.minimum(idx, len(pad) - 1)], q, axis=1))


def runs(idx, gap=2):
    """Split sorted bin numbers into runs with no hole wider than `gap`."""
    idx = np.asarray(idx)
    return np.split(idx, np.where(np.diff(idx) > gap)[0] + 1) if len(idx) else []


class Stats:
    """Each bin against its surroundings, for the two things a signal can do.

    level   how far the average spectrum stands over the local floor: finds what is always there, however weak
    hits    sweeps x bins, how far each peak-hold reading stands over what noise does in that bin: finds bursts
    A single floor for the whole band can't do either. An antenna's response, a strong neighbour's skirts or the
    receiver's own noise tilt it by 10 dB or more, and peak-hold noise sits 8-14 dB above the average."""

    def __init__(self, M, X, step, chan):
        n = M.shape[1]
        w = max(41, int(round((chan * 10 if chan else n * step / 6) / step)))
        self.med = np.median(M, 0)
        self.floor = rolling(self.med, w, 30)
        self.level = self.med - self.floor
        low = self.level[self.level <= np.percentile(self.level, 60)]
        self.sigma = float(max(0.1, 1.48 * np.median(np.abs(low - np.median(low)))))
        self.level_thr = max(1.5, 6 * self.sigma)
        self.quiet = np.percentile(M, 5, 0) - self.floor           # still up in the quietest sweeps: always on
        xm = np.median(X, 0)
        self.xfloor = rolling(xm, w, 30)
        E = X - self.xfloor
        E = E - np.median(E, 1, keepdims=True)                     # a sweep that is louder everywhere isn't a burst everywhere
        self.hits = E
        J = X - xm; self.jump = J - np.median(J, 1, keepdims=True)  # the same against the bin's own usual level: bursts on top of a steady line
        spread = np.percentile(E, 50, 0) - np.percentile(E, 16, 0)
        self.xsigma = float(max(0.5, np.median(spread)))
        self.hit_thr = max(5.0, 6 * self.xsigma)


class Ctx:
    def __init__(self, g, M, X, ts, band, dets, claim, is_claimed, make, region=None, xtals=(), names=(), learned=()):
        import bands as BD
        from . import bandplan
        self.g, self.f, self.step, self.M, self.X, self.ts, self.band = g, g.f, g.step, M, X, ts, band
        self.n = M.shape[0]; self.dets = dets; self.region = region
        self.xtals = tuple(x for x in xtals if x)                  # this receiver's crystal first, then its neighbours'
        self.B = BD.BANDS.get(band) or {}
        self.chan = self.B.get("chan") or 0.0
        self.learned = learned                                     # unknowns.rules(): classifiers added while running
        self.claim, self.is_claimed, self.det = claim, is_claimed, make
        self.expected = bandplan.expected(band, float(g.f[0]), float(g.f[-1]), region, names)
        self.lines = np.zeros(len(g.f), bool)                      # bins of steady lines already explained; bursts there still count
        self._stats = None

    @property
    def stats(self):
        if self._stats is None: self._stats = Stats(self.M, self.X, self.step, self.chan)
        return self._stats

    def inside(self, lo, hi):
        """Does the band overlap lo..hi?"""
        return self.f[-1] > lo and self.f[0] < hi


def run(c):
    for m in modules():
        try:
            if not m.applies(c): continue
            for d in m.find(c) or []:
                c.dets.append(d)
                if d.pop("claims", True): c.claim(d["lo"], d["hi"])
        except Exception as e:                                     # one broken classifier must not hide the others' findings
            log.exception("classifier %s failed", m.__name__)
            c.dets.append(c.det("error", f"Classifier {m.__name__.split('.')[-1]} failed", c.f[0], c.f[-1], "possible", str(e)))
    return c.dets


def region_of(lat, lon):
    """"US" or "EU" from a position, or None. Coarse boxes: only used to choose between frequency plans."""
    if lat is None or lon is None: return None
    if (24 <= lat <= 49.5 and -125 <= lon <= -66.5) or (51 <= lat <= 72 and -170 <= lon <= -130) or (18 <= lat <= 23 and -161 <= lon <= -154): return "US"
    if 34 <= lat <= 72 and -25 <= lon <= 40: return "EU"
    return None
