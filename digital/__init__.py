"""Digital voice radio, one file per system. Follow mode and Listen use whatever is in this folder.

A system is a file here with

    NAME, LETTER = "P25", "p"      what calls are labelled, and its letter in the channel list's `modes`
    SYNC = {"any": "5575..."}      48-bit frame syncs in hex, 4800 symbols a second, that tell it apart
    class Decoder:
        feed(disc)                 FM discriminator output at audio.FS_AUDIO (float, any scale) -> int16 sound, maybe empty
        info                       what is known of the call so far; see below
        ended                      the call has ended, though the transmitter may still be on

`info` holds only what was received and passed its checksum: nac or cc (the network or colour code), tg (talkgroup), unit and units
(radio numbers), to (the radio called, in a private call), enc (True, False, or missing while unknown), alg, slot, emergency, system,
site, control (a trunked system's control channel), grants, voice_s (seconds of speech frames) and voice ("no codec" when it is
clear but can't be turned into sound). Encrypted speech is never decoded, only labelled."""
import glob, importlib, os
import numpy as np
from audio import FS_AUDIO as FS

_MODS = []


def modes():
    if not _MODS:
        here = os.path.dirname(os.path.abspath(__file__))
        for f in sorted(glob.glob(os.path.join(here, "*.py"))):
            m = importlib.import_module("digital." + os.path.splitext(os.path.basename(f))[0]) if not f.endswith("__init__.py") else None
            if hasattr(m, "SYNC") and hasattr(m, "Decoder"): _MODS.append(m)
    return _MODS


LETTERS = lambda: {m.LETTER for m in modes()}


class SyncDetector:
    """Which system this is, from its frame syncs in the discriminator output, by normalised correlation."""
    def __init__(self):
        sps = FS / 4800; self.L = int(round(24 * sps)); self.T = []
        for m in modes():
            for w in m.SYNC.values():
                b = bin(int(w, 16))[2:].zfill(48); s = np.array([1.0 if b[i:i + 2] == "01" else -1.0 for i in range(0, 48, 2)])
                t = np.convolve(s[np.minimum((np.arange(self.L) / sps).astype(int), 23)], np.ones(5) / 5, "same")
                t -= t.mean(); self.T.append((m.NAME, t / np.linalg.norm(t)))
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


class Session:
    """Watches a channel's discriminator output. Until a digital system shows up, feed() returns None; from then on its sound,
    starting with what came before it was recognised."""
    BACK_S = 1.5

    def __init__(self): self.reset()

    def reset(self): self.sync = SyncDetector(); self.dec = None; self.kind = None; self.back = []

    @property
    def info(self): return self.dec.info if self.dec else {}

    @property
    def ended(self): return bool(self.dec and self.dec.ended)

    def feed(self, d):
        if self.dec: return self.dec.feed(d)
        self.back.append(np.asarray(d, np.float32))
        while len(self.back) > 1 and sum(map(len, self.back[1:])) >= self.BACK_S * FS: self.back.pop(0)
        self.kind = self.sync.feed(d)
        if not self.kind: return None
        self.dec = next(m for m in modes() if m.NAME == self.kind).Decoder(); back, self.back = np.concatenate(self.back), []
        return self.dec.feed(back)


def describe(kind, i):
    """One line for people: 'P25 · talkgroup 1001 · radio 4021 · NAC 37F'."""
    out = [kind]
    if i.get("enc"): out.append("encrypted" + (f" ({i['alg']})" if i.get("alg") else ""))
    if i.get("emergency"): out.append("EMERGENCY")
    if i.get("control"): out.append("control channel")
    if i.get("system"): out.append(f"system {i['system']}" + (f" site {i['site']}" if i.get("site") else ""))
    if i.get("grants"):
        G = list(i["grants"]); out.append("calls on talkgroup" + ("s " if len(G) > 1 else " ") + ", ".join(map(str, G[-6:])))
    if i.get("tg") is not None: out.append(f"talkgroup {i['tg']}")
    if i.get("to") is not None: out.append(f"to radio {i['to']}")
    if i.get("unit"): out.append(f"radio {i['unit']}")
    if i.get("nac"): out.append(f"NAC {i['nac']}")
    if i.get("cc") is not None: out.append(f"colour code {i['cc']}")
    if i.get("slot"): out.append(f"slot {i['slot']}")
    return " · ".join(out)


class Steady:
    """Speech arrives nine frames at a time; this gives it out evenly, n samples per call, with silence where there is none."""
    def __init__(self, lead_s=0.3): self.q = np.zeros(0, np.int16); self.lead = int(lead_s * FS); self.on = False

    def __call__(self, new, n, flush=False):
        if new is not None and len(new): self.q = np.concatenate([self.q, new])
        if not self.on and len(self.q) and (len(self.q) >= self.lead or flush): self.on = True
        if not self.on: return np.zeros(n, np.int16)
        out, self.q = self.q[:n], self.q[n:]
        if len(out) < n: self.on = False; out = np.concatenate([out, np.zeros(n - len(out), np.int16)])
        return out


class Listener:
    """For someone listening to one FM channel: analog sound passes through, a digital call is swapped for its speech."""
    def __init__(self): self.s = Session(); self.out = Steady(); self.idle = self.talked = self.opened = 0; self.was = False; self.text = None

    def feed(self, disc, pcm, open_):
        n = len(pcm); said = self.s.feed(disc)
        if self.s.kind:
            v = self.s.info.get("voice_s", 0); self.idle = 0 if v > self.talked else self.idle + n; self.talked = v; self.was = True
            self.text = describe(self.s.kind, self.s.info); pcm = self.out(said, n, self.s.ended)
            if self.idle > 2 * FS and not self.s.info.get("control"): self.s.reset(); self.idle = self.talked = self.opened = 0; self.text = None
            return pcm
        self.opened = self.opened + n if open_ else 0
        return np.zeros_like(pcm) if self.was and self.opened < 0.45 * FS else pcm      # it has been digital here: don't buzz while deciding
