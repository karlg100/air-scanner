#!/usr/bin/env python3
"""air-scanner touchscreen UI for the Adafruit PiTFT Plus 3.5" (480x320, resistive touch).

Draws with pygame into an offscreen surface and copies it to the PiTFT framebuffer (no X/Wayland).
Reads touches from the STMPE610 via evdev. Data comes from the local web API (web.py on :8080).

Views: Split (spectrum + waterfall), Spectrum, Waterfall, Floor (noise-floor trend).
Touch: bottom buttons; ZOOM mode lets you drag across the plot to select a range, then
Zoom (view only) or Scan only (focus mode: the scanner sweeps just that range at finer resolution).
"""
import os, json, time, math, base64, threading, urllib.request, urllib.error, urllib.parse, select
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_NO_SIGNAL_HANDLERS", "1")   # SDL would otherwise swallow SIGTERM and systemd can't stop us
import numpy as np
import pygame
import screenctl

API = os.environ.get("AIRSCAN_API", "http://127.0.0.1:8080")
W, H = 480, 320
DATA_DIR = os.environ.get("AIRSCAN_DATA", os.path.expanduser("~/air-scanner/data"))
STATE_FILE = os.path.join(DATA_DIR, "tft_state.json")
CALIB_FILE = os.path.join(DATA_DIR, "touch_calib.json")
TOUCH_AWAKE_S = 10                                   # keep redrawing this long after a touch, whatever else asks for quiet
OUT = os.environ.get("AIRSCAN_TFT_OUT", "")          # "png:/path/prefix" for testing without hardware

# ---------------- colours ----------------
BG, PANEL, LINE, GRID = (12, 14, 18), (24, 27, 33), (48, 53, 62), (34, 38, 46)
INK, MUTED, ACCENT = (232, 235, 240), (150, 158, 170), (92, 152, 255)
EV_C = (159, 122, 234)            # user event tags (violet, as on the web page)
MEAN_C, MAX_C, PI_C, FOCUS_C, WARN_C = (106, 162, 255), (255, 107, 125), (240, 240, 240), (255, 166, 43), (214, 57, 57)
PAL = {1: "#14b8a6", 2: "#e11d48", 3: "#f59e0b", 4: "#6366f1", 5: "#84cc16", 6: "#ec4899", 7: "#0ea5e9",
       8: "#f97316", 9: "#8b5cf6", 10: "#22c55e", 11: "#ca8a04", 12: "#64748b", 13: "#b45309",
       101: "#7c3aed", 102: "#c026d3", 141: "#0369a1", 900: "#ffa62b"}
def hexc(h): return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
C5 = [*range(36, 65, 4), *range(100, 145, 4), *range(149, 178, 4)]                                                          # 5 GHz channels; their metrics codes are 1000 + channel
PAL.update({1000 + c: ("#0d9488", "#e11d48", "#2563eb", "#d97706", "#7c3aed", "#65a30d", "#db2777")[i % 7] for i, c in enumerate(C5)})
def ccol(k): return hexc(PAL.get(int(k), "#9aa3ae"))
def ink_on(c): return (17, 17, 17) if 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] > 150 else (255, 255, 255)
LABEL = {101: "EU DECT", 102: "US DECT", 141: "n41", 900: "Focus", **{1000 + c: f"5G {c}" for c in C5}}

# waterfall colour ramp, as on the web page
STOPS = [(0, (12, 16, 40)), (.25, (38, 70, 140)), (.5, (32, 150, 140)), (.72, (170, 200, 60)), (.88, (250, 190, 40)), (1, (255, 250, 220))]
def _lut():
    xs = np.linspace(0, 1, 256); out = np.zeros((256, 3), np.uint8)
    for i, x in enumerate(xs):
        for k in range(1, len(STOPS)):
            if x <= STOPS[k][0]:
                a, ca = STOPS[k - 1]; b, cb = STOPS[k]; t = (x - a) / (b - a)
                out[i] = [round(ca[j] + (cb[j] - ca[j]) * t) for j in range(3)]; break
    return out
LUT = _lut()

CH_FC = lambda ch: 2407 + 5 * ch
BANDS_ORDER = ["wifi", "wifi5", "dect", "n41", "focus"]
BAND_NAME = {"wifi": "Wi-Fi 2.4", "wifi5": "Wi-Fi 5", "dect": "DECT", "n41": "Cell n41", "focus": "Focus"}
VIEWS = ["split", "spec", "wf", "floor", "info"]
VIEW_NAME = {"split": "Split", "spec": "Spectrum", "wf": "Waterfall", "floor": "Floor", "info": "Info"}
RANGES = [900, 3600, 21600, 86400]
RANGE_NAME = {900: "15 min", 3600: "1 h", 21600: "6 h", 86400: "24 h"}

# ---------------- API ----------------
def api(path, method="GET", timeout=6):
    req = urllib.request.Request(API + path, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

def dec(b64):
    return np.frombuffer(base64.b64decode(b64), np.uint8).astype(np.float32) / 2

class Data:
    """Background fetcher: live data every ~1.5 s, history every ~10 s, for the band on screen."""
    def __init__(self, app):
        self.app = app; self.lock = threading.Lock()
        self.meta = None; self.latest = {}; self.wf = {}; self.metrics = None; self.pilink = None; self.events = []
        self.hw = None; self.t_hw = 0; self.hw_busy = False
        self.quiet = []; self.err = None; self.t_hist = 0; self.hist_key = None; self.wake = threading.Event()
        self.cls = {}; self.raw = None; self.ble = None
        threading.Thread(target=self.run, daemon=True).start()
    def run(self):
        while True:
            try:
                if time.time() - self.t_hw > (1 if self.hw_busy else 5):
                    try:
                        hw = api("/api/hw" + ("?force=1" if self.hw_busy else ""), timeout=10)
                        with self.lock: self.hw = hw
                        self.hw_busy = any((d.get("job") or {}).get("state") in ("identify", "flash") for d in hw.get("devices", []))
                    except Exception:
                        pass
                    self.t_hw = time.time()
                band = self.app.band
                meta = api("/api/meta")
                lat = api("/api/latest?band=" + band) if band in (meta.get("bands") or {}) else {}
                pl = api("/api/pilink?seconds=" + str(self.app.range_s))
                if self.app.quiet_left() > 0 or self.t_hist == 0:
                    qu = api(f"/api/quiet?seconds={self.app.range_s}").get("periods", [])
                    with self.lock: self.quiet = qu
                with self.lock:
                    self.meta, self.latest[band], self.pilink, self.err = meta, lat, pl, None
                key = (band, self.app.range_s, self.app.kind, self.app.plot_rows())
                if time.time() - self.t_hist > 10 or key != self.hist_key:
                    wf = api(f"/api/waterfall?band={band}&seconds={self.app.range_s}&rows={key[3]}&kind={self.app.kind}") if band in meta.get("bands", {}) else None
                    mt = api(f"/api/metrics?seconds={self.app.range_s}&buckets=240")
                    qu = api(f"/api/quiet?seconds={self.app.range_s}").get("periods", [])
                    try: ev = api(f"/api/events?seconds={self.app.range_s}").get("events", [])
                    except Exception: ev = self.events
                    cl = api(f"/api/classify?band={band}&seconds={120 if band in ('wifi', 'focus') else 300}") if band in meta.get("bands", {}) else None
                    raw = ble = None
                    if self.app.view == "info":
                        raw = api("/api/rawcap?seconds=900"); ble = api("/api/ble?seconds=300")
                    with self.lock:
                        self.wf[band], self.metrics, self.quiet, self.events = wf, mt, qu, ev
                        if cl is not None: self.cls[band] = cl
                        if raw is not None: self.raw = raw
                        if ble is not None: self.ble = ble
                    self.t_hist, self.hist_key = time.time(), key
                self.app.dirty = True
            except Exception as e:
                with self.lock:
                    self.err = str(e)[:60]
                self.app.dirty = True
            self.wake.wait(1.5); self.wake.clear()
    def kick(self):
        self.t_hist = 0; self.wake.set()

# ---------------- output: PiTFT framebuffer (or PNG for testing) ----------------
class Output:
    def __init__(self):
        self.fb = None; self.png = None; self.n = 0
        if OUT.startswith("png:"):
            self.png = OUT[4:]; return
        for d in sorted(os.listdir("/sys/class/graphics")):
            if not d.startswith("fb"): continue
            try:
                name = open(f"/sys/class/graphics/{d}/name").read().strip().lower()
            except OSError:
                continue
            if any(k in name for k in screenctl.FB_NAMES) or os.environ.get("AIRSCAN_FB") == d:
                self.dev = f"/dev/{d}"
                self.bpp = int(open(f"/sys/class/graphics/{d}/bits_per_pixel").read())
                vw, vh = map(int, open(f"/sys/class/graphics/{d}/virtual_size").read().split(","))
                self.stride = int(open(f"/sys/class/graphics/{d}/stride").read()) if os.path.exists(f"/sys/class/graphics/{d}/stride") else vw * self.bpp // 8
                self.fb = os.open(self.dev, os.O_RDWR); self.size = (vw, vh)
                print(f"tft: using {self.dev} ({name}) {vw}x{vh} {self.bpp}bpp", flush=True)
                break
        if self.fb is None:
            raise SystemExit("tft: no PiTFT framebuffer found (is dtoverlay=pitft35-resistive loaded?)")
    def show(self, surf):
        if self.png:
            pygame.image.save(surf, f"{self.png}{self.n:03d}.png"); self.n += 1; return
        a = pygame.surfarray.array3d(surf).transpose(1, 0, 2)          # (H, W, 3)
        if self.size != (W, H) and self.size == (H, W):
            a = np.rot90(a, 1)
        if self.bpp == 16:
            px = ((a[..., 0].astype(np.uint16) >> 3) << 11) | ((a[..., 1].astype(np.uint16) >> 2) << 5) | (a[..., 2].astype(np.uint16) >> 3)
            buf = px.astype("<u2")
        else:
            buf = np.dstack([a[..., 2], a[..., 1], a[..., 0], np.full(a.shape[:2], 255, np.uint8)])
        rowbytes = buf.shape[1] * buf.itemsize * (1 if buf.ndim == 2 else buf.shape[2])
        raw = np.ascontiguousarray(buf).tobytes(); t = time.time()
        if self.stride == rowbytes:
            os.pwrite(self.fb, raw, 0)
        else:
            for y in range(buf.shape[0]):
                os.pwrite(self.fb, raw[y * rowbytes:(y + 1) * rowbytes], y * self.stride)
        screenctl.redrawn(t)

# ---------------- touch: STMPE610 via evdev, affine calibration ----------------
class Touch:
    def __init__(self):
        self.dev = None; self.raw = None; self.down = False; self.cal = None
        try:
            import evdev
            for p in evdev.list_devices():
                d = evdev.InputDevice(p)
                if "stmpe" in d.name.lower() or "touch" in d.name.lower():
                    self.dev = d; break
            if self.dev:
                print(f"tft: touch device {self.dev.path} {self.dev.name}", flush=True)
                self.ecodes = evdev.ecodes; self.x = self.y = 0
        except Exception as e:
            print("tft: no touch:", e, flush=True)
        try:
            self.cal = json.load(open(CALIB_FILE))["m"]
        except Exception:
            self.cal = None
    def events(self):
        """Yield ('down'|'move'|'up', raw_x, raw_y) from pending evdev input."""
        if not self.dev: return
        e = self.ecodes
        while True:
            r, _, _ = select.select([self.dev.fd], [], [], 0)
            if not r: return
            try:
                evs = list(self.dev.read())
            except BlockingIOError:
                return
            for ev in evs:
                if ev.type == e.EV_ABS:
                    if ev.code == e.ABS_X: self.x = ev.value
                    elif ev.code == e.ABS_Y: self.y = ev.value
                    elif ev.code == e.ABS_PRESSURE and ev.value == 0 and self.down:
                        self.down = False; yield ("up", self.x, self.y)
                elif ev.type == e.EV_KEY and ev.code == e.BTN_TOUCH:
                    if ev.value and not self.down: self.down = True; self.pending = True
                    elif not ev.value and self.down: self.down = False; yield ("up", self.x, self.y)
                elif ev.type == e.EV_SYN and self.down:
                    if getattr(self, "pending", False):
                        self.pending = False; yield ("down", self.x, self.y)
                    else:
                        yield ("move", self.x, self.y)
    def map(self, rx, ry):
        if not self.cal: return rx * W / 4096, ry * H / 4096
        m = self.cal
        return m[0] * rx + m[1] * ry + m[2], m[3] * rx + m[4] * ry + m[5]
    def save_cal(self, raw_pts, scr_pts):
        A = np.array([[x, y, 1] for x, y in raw_pts], float)
        sx, _, _, _ = np.linalg.lstsq(A, np.array([p[0] for p in scr_pts], float), rcond=None)
        sy, _, _, _ = np.linalg.lstsq(A, np.array([p[1] for p in scr_pts], float), rcond=None)
        self.cal = [*map(float, sx), *map(float, sy)]
        os.makedirs(DATA_DIR, exist_ok=True)
        json.dump({"m": self.cal, "ts": time.time()}, open(CALIB_FILE, "w"))

# ---------------- the app ----------------
PLOT = pygame.Rect(36, 26, W - 40, 256 - 26)     # main plot area
BAR_Y = 258
BTN_W = W // 6

class App:
    def __init__(self, out, touch):
        pygame.display.init(); pygame.font.init()
        self.out, self.touch = out, touch
        self.s = pygame.Surface((W, H))
        self.f_s = pygame.font.Font(None, 16); self.f_m = pygame.font.Font(None, 20); self.f_l = pygame.font.Font(None, 26)
        self.view, self.band, self.kind, self.range_s = "split", "wifi", "max", 3600
        self.enabled, self.width = {1, 6, 11}, "20"
        self.zoom = {}                    # band -> (lo, hi) MHz shown
        self.zoom_mode = False; self.sel = None; self.sel_done = False
        self.panel = None                 # None | "chans" | "more" | "confirm:<what>"
        self.confirm = None; self.toast = None; self.toast_t = 0
        self.screen_off = False; self.dirty = True
        self.t_touch = -1e9; self.t_quiet = -1e9; self.quiet = False
        self.press = None                 # (x, y, t) of current touch-down
        self.cal_pts = None               # calibration in progress
        self.sdr_dismissed = None         # outage key the user dismissed
        self.esp_id = None; self.esp_confirm = False; self.esp_dismissed = set()
        self.sdr_busy = False
        self.load_state()
        self.data = Data(self)
        if touch.dev and not touch.cal:
            self.start_calibration()

    # ---- persistence ----
    def load_state(self):
        try:
            st = json.load(open(STATE_FILE))
            self.view = st.get("view", self.view); self.band = st.get("band", self.band)
            self.kind = st.get("kind", self.kind); self.range_s = st.get("range_s", self.range_s)
            self.enabled = set(st.get("enabled", list(self.enabled))); self.width = st.get("width", self.width)
            self.zoom = {k: tuple(v) for k, v in st.get("zoom", {}).items()}
        except Exception:
            pass
    def save_state(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            json.dump(dict(view=self.view, band=self.band, kind=self.kind, range_s=self.range_s,
                           enabled=sorted(self.enabled), width=self.width, zoom=self.zoom), open(STATE_FILE, "w"))
        except Exception:
            pass

    def plot_rows(self):
        return 140 if self.view == "split" else 220

    def quiet_left(self):
        """Seconds until the Pi radio comes back, or 0 if it isn't quieted."""
        now = time.time()
        return max([b - now for a, b in self.data.quiet if a <= now < b] + [0])

    def say(self, msg, secs=3):
        self.toast, self.toast_t = msg, time.time() + secs; self.dirty = True

    # ---- band geometry ----
    def band_meta(self):
        m = self.data.meta
        return (m or {}).get("bands", {}).get(self.band)
    def window(self, B):
        full = (B["f_lo"], B["f_lo"] + B["step"] * (B["n"] - 1))
        z = self.zoom.get(self.band)
        if z and full[0] <= z[0] < z[1] <= full[1]: return z
        return full
    def marks(self, B):
        if self.band == "wifi":
            out = []
            for ch in sorted(self.enabled):
                fc = CH_FC(ch)
                lo, hi, lab, ok = (fc - 10, fc + 30, f"{ch}+", ch + 4 <= 13) if self.width == "40+" else \
                                  (fc - 30, fc + 10, f"{ch}-", ch - 4 >= 1) if self.width == "40-" else (fc - 10, fc + 10, str(ch), True)
                out.append(dict(key=ch, lo=lo, hi=hi, label=lab, dashed=not ok))
            return out
        if self.band == "wifi5":            # your APs' channel blocks (from their beacons), else the UNII sub-bands
            blocks = ((self.data.meta or {}).get("my_ap5") or [[36, 48], [52, 64], [100, 144], [149, 165]])[:6]
            return [dict(key=1000 + a, lo=5000 + 5 * a - 10, hi=5000 + 5 * b + 10, label=f"{a}-{b}" if a != b else str(a), dashed=False)
                    for a, b in blocks]
        regs = (B or {}).get("regions") or {}
        pad = 1 if self.band == "dect" else 0
        return [dict(key=int(k), lo=r[1] - pad, hi=r[2] + pad, label=LABEL.get(int(k), r[0]), dashed=False) for k, r in regs.items()]
    def trend_keys(self):
        if self.band == "wifi": return [str(c) for c in sorted(self.enabled)]
        ap5 = [str(1000 + b[0]) for b in ((self.data.meta or {}).get("my_ap5") or [])][:4] or ["1036", "1100", "1149"]
        fixed = {"dect": ["102", "101"], "n41": ["141"], "focus": ["900"], "wifi5": ap5}
        if self.band in fixed: return fixed[self.band]
        return list((((self.data.meta or {}).get("bands") or {}).get(self.band) or {}).get("regions") or {})   # plugin bands

    # ---- drawing helpers ----
    def band_name(self, b):
        return BAND_NAME.get(b) or ((((self.data.meta or {}).get("bands") or {}).get(b) or {}).get("short")) or b

    def text(self, t, pos, font=None, col=INK, anchor="tl"):
        f = font or self.f_m; img = f.render(str(t), True, col); r = img.get_rect()
        setattr(r, {"tl": "topleft", "tr": "topright", "c": "center", "ml": "midleft", "mr": "midright", "mt": "midtop", "mb": "midbottom"}[anchor], pos)
        self.s.blit(img, r); return r
    def pill_rect(self, t, font=None):
        return (font or self.f_s).render(t, True, INK).get_rect().inflate(10, 4)
    def pill(self, t, center, bg, fg=None, font=None):
        f = font or self.f_s; img = f.render(t, True, fg or ink_on(bg)); r = img.get_rect(center=center).inflate(10, 4)
        pygame.draw.rect(self.s, bg, r, border_radius=r.h // 2); self.s.blit(img, img.get_rect(center=r.center)); return r
    def fx(self, f, win, rect): return rect.x + (f - win[0]) / (win[1] - win[0]) * rect.w
    def xf(self, x, win, rect): return win[0] + (x - rect.x) / rect.w * (win[1] - win[0])

    def resample(self, arr, B, win, width):
        """Values of a band-grid array at `width` evenly spaced frequencies across the window (max-preserving)."""
        f0, df = B["f_lo"], B["step"]
        edges = (np.linspace(win[0], win[1], width + 1) - f0) / df
        i0 = np.clip(np.floor(edges[:-1]).astype(int), 0, len(arr) - 1)
        i1 = np.clip(np.ceil(edges[1:]).astype(int), 0, len(arr) - 1)
        if (i1 - i0).max() <= 1:
            return np.interp((edges[:-1] + edges[1:]) / 2, np.arange(len(arr)), arr)
        cs = np.maximum.reduceat(arr, i0) if np.all(np.diff(i0) >= 0) else arr[i0]
        return cs

    def draw_freq_axis(self, B, win, rect):
        span = win[1] - win[0]
        tick = next(t for t in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000) if span / t <= 7)
        f = math.ceil(win[0] / tick) * tick
        while f <= win[1] + 1e-9:
            x = self.fx(f, win, rect)
            lab = f"{f:.0f}" if tick >= 1 else f"{f:.1f}" if tick >= 0.1 else f"{f:.2f}"
            self.text(lab, (x, rect.bottom + 1), self.f_s, MUTED, "mt"); f += tick

    def draw_marks(self, B, win, rect, shade, label_rows=True):
        rows_end = []
        clip = self.s.get_clip(); self.s.set_clip(rect)
        for m in self.marks(B):
            xa, xb = self.fx(m["lo"], win, rect), self.fx(m["hi"], win, rect)
            if xb < rect.x or xa > rect.right: continue
            c = ccol(m["key"])
            if shade:
                tint = pygame.Surface((max(1, int(xb - xa)), rect.h), pygame.SRCALPHA); tint.fill((*c, 26)); self.s.blit(tint, (xa, rect.y))
            row = next((i for i, e in enumerate(rows_end) if e < xa - 2), None)
            if row is None: row = len(rows_end); rows_end.append(0)
            rows_end[row] = xb
            y = rect.y + 5 + row * 13
            if m["dashed"]:
                for xx in range(int(xa), int(xb), 6): pygame.draw.line(self.s, c, (xx, y), (min(xx + 3, xb), y), 2)
            else:
                pygame.draw.line(self.s, c, (xa, y), (xb, y), 2)
            pygame.draw.line(self.s, c, (xa, y), (xa, y + 4), 2); pygame.draw.line(self.s, c, (xb - 1, y), (xb - 1, y + 4), 2)
            if label_rows: self.pill(m["label"], ((max(xa, rect.x) + min(xb, rect.right)) / 2, y), c)
        self.s.set_clip(clip)

    def draw_spectrum(self, rect):
        B = self.band_meta(); L = self.data.latest.get(self.band)
        pygame.draw.rect(self.s, PANEL, rect)
        if not B or not L or not L.get("mean_avg"):
            self.text("waiting for data…" if B else f"{self.band_name(self.band)} not being scanned", rect.center, self.f_m, MUTED, "c"); return
        win = self.window(B)
        mean = self.resample(dec(L["mean_avg"]), B, win, rect.w); mx = self.resample(dec(L["max_hold"]), B, win, rect.w)
        lo = math.floor(mean.min() / 5) * 5 - 3; hi = math.ceil(mx.max() / 5) * 5 + 2
        Y = lambda v: rect.bottom - (v - lo) / (hi - lo) * rect.h
        self.draw_marks(B, win, rect, True)
        for v in range(int(math.ceil(lo / 10) * 10), int(hi) + 1, 10):
            pygame.draw.line(self.s, GRID, (rect.x, Y(v)), (rect.right, Y(v)))
            self.text(v, (rect.x - 3, Y(v)), self.f_s, MUTED, "mr")
        for arr, col, wdt in ((mx, MAX_C, 1), (mean, MEAN_C, 2)):
            pts = [(float(rect.x + i), float(Y(v))) for i, v in enumerate(arr) if np.isfinite(v)]
            if len(pts) > 1: pygame.draw.lines(self.s, col, False, pts, wdt)
        last_x = -99
        for d in (self.data.cls.get(self.band) or {}).get("detections", []):
            tag = {"ble_adv": "BLE", "zigbee": "ZB?", "cw": "CW", "dect": "DECT", "unknown_burst": "?"}.get(d["kind"])
            if not tag or d["hi"] - d["lo"] > 3 or not (win[0] <= d["center"] <= win[1]): continue
            x = self.fx(d["center"], win, rect)
            if x - last_x < 26: continue
            last_x = x; self.pill(tag, (x, rect.bottom - 26), hexc(d["color"]), (255, 255, 255))
        pl = (self.data.pilink or {}).get("now")
        if self.band == "wifi" and pl and pl.get("state") == "connected" and pl.get("freq") and win[0] <= pl["freq"] <= win[1]:
            self.pill(f"Pi ch{pl['channel']}", (self.fx(pl["freq"], win, rect), rect.bottom - 10), PI_C)
        self.draw_freq_axis(B, win, rect)
        self.draw_selection(rect, win)

    def draw_waterfall(self, rect):
        B = self.band_meta(); WF = self.data.wf.get(self.band)
        pygame.draw.rect(self.s, GRID, rect)
        if not B or not WF or not WF.get("rows"):
            self.text("no waterfall data yet", rect.center, self.f_m, MUTED, "c"); return
        win = self.window(B)
        rows = [(r[0], r[1], dec(r[2])) for r in WF["rows"]]
        allv = np.concatenate([r[2] for r in rows]); lo, hi = np.percentile(allv, 2), np.percentile(allv, 99.8)
        t0, t1 = WF["t0"], WF["t1"]
        T = lambda t: rect.y + (t1 - t) / (t1 - t0) * rect.h
        starts = [r[0] for r in rows]; d = sorted(b - a for a, b in zip(starts, starts[1:]))
        max_gap = max((d[len(d) // 2] if d else 0) * 3, (t1 - t0) / 150)
        img = np.zeros((rect.h, rect.w, 3), np.uint8); img[:] = GRID
        for k, (a, b, v) in enumerate(rows):
            nxt = rows[k + 1][0] if k + 1 < len(rows) else t1
            te = nxt if nxt - b <= max_gap else b
            ya, yb = int(T(te)) - rect.y, int(math.ceil(T(a))) - rect.y
            ya, yb = max(0, ya), min(rect.h, max(yb, ya + 1))
            line = self.resample(v, B, win, rect.w)
            img[ya:yb] = LUT[np.clip(((line - lo) / max(hi - lo, 1e-6) * 255).astype(int), 0, 255)]
        # dim outside selected marks
        marks = self.marks(B)
        if marks:
            keep = np.zeros(rect.w, bool); xs = np.arange(rect.w)
            for m in marks:
                keep |= (xs >= self.fx(m["lo"], win, rect) - rect.x) & (xs <= self.fx(m["hi"], win, rect) - rect.x)
            img[:, ~keep] = (img[:, ~keep] * 0.28 + np.array(BG) * 0.72).astype(np.uint8)
        self.s.blit(pygame.surfarray.make_surface(img.transpose(1, 0, 2)), rect.topleft)
        self.draw_marks(B, win, rect, False)
        # quiet periods + Pi link events
        for a, b in self.data.quiet:
            for t in (a, b):
                if t0 < t < t1: pygame.draw.line(self.s, ACCENT, (rect.x, T(t)), (rect.right, T(t)), 1)
        if self.band == "wifi":
            last = -99
            for e in (self.data.pilink or {}).get("events", []):
                if not (t0 < e["ts"] < t1): continue
                y = T(e["ts"])
                for xx in range(rect.x, rect.right, 5): pygame.draw.line(self.s, PI_C, (xx, y), (xx + 2, y))
                if y - last > 14:
                    lab = f"Pi > ch{e['channel']} {e.get('ap') or ''}".strip() if e["state"] == "connected" else f"Pi {e['state']}"
                    r = self.pill_rect(lab); r.midright = (rect.right - 2, y); self.pill(lab, r.center, PI_C); last = y
        last = -99
        for e in sorted(self.data.events, key=lambda e: -e["ts"]):      # user event tags, newest first
            if not (t0 < e["ts"] < t1): continue
            y = T(e["ts"]); pygame.draw.line(self.s, EV_C, (rect.x, y), (rect.right, y), 2)
            if y - last > 14:
                lab = e["text"] if len(e["text"]) <= 26 else e["text"][:25] + "…"
                r = self.pill_rect(lab); r.midleft = (rect.x + 2, y); self.pill(lab, r.center, EV_C, (255, 255, 255)); last = y
        for k in range(0, 5):
            t = t1 - k * (t1 - t0) / 4
            lab = "now" if k == 0 else time.strftime("%H:%M", time.localtime(t))
            self.text(lab, (rect.x - 3, T(t) + (6 if k == 0 else 0)), self.f_s, MUTED, "mr")
        if self.view == "wf": self.draw_freq_axis(B, win, rect)
        self.draw_selection(rect, win)

    def draw_floor(self, rect):
        pygame.draw.rect(self.s, PANEL, rect)
        M = self.data.metrics; keys = self.trend_keys()
        S = (M or {}).get("series", {}); have = [k for k in keys if S.get(k)]
        if not have:
            self.text("no noise-floor data for this selection", rect.center, self.f_m, MUTED, "c"); return
        vals = [p[1] for k in have for p in S[k]]
        lo, hi = math.floor(min(vals) / 5) * 5 - 2, math.ceil(max(vals) / 5) * 5 + 2
        t0, t1 = M["t0"], M["t1"]
        X = lambda t: rect.x + (t - t0) / (t1 - t0) * rect.w; Y = lambda v: rect.bottom - (v - lo) / (hi - lo) * rect.h
        for v in range(int(math.ceil(lo / 5) * 5), int(hi) + 1, 5):
            pygame.draw.line(self.s, GRID, (rect.x, Y(v)), (rect.right, Y(v))); self.text(v, (rect.x - 3, Y(v)), self.f_s, MUTED, "mr")
        for a, b in self.data.quiet:
            if b > t0 and a < t1:
                xa, xb = X(max(a, t0)), X(min(b, t1)); q = pygame.Surface((max(2, int(xb - xa)), rect.h), pygame.SRCALPHA); q.fill((*ACCENT, 40)); self.s.blit(q, (xa, rect.y))
        for e in (self.data.pilink or {}).get("events", []):
            if t0 < e["ts"] < t1:
                x = X(e["ts"])
                for yy in range(rect.y, rect.bottom, 5): pygame.draw.line(self.s, PI_C, (x, yy), (x, yy + 2))
        for e in self.data.events:
            if t0 < e["ts"] < t1: pygame.draw.line(self.s, EV_C, (X(e["ts"]), rect.y), (X(e["ts"]), rect.bottom), 2)
        for k in have:
            pts = [(float(X(p[0])), float(Y(p[1]))) for p in S[k]]
            if len(pts) > 1: pygame.draw.lines(self.s, ccol(k), False, pts, 2)
        for k in range(0, 5):
            t = t0 + k * (t1 - t0) / 4
            self.text(time.strftime("%H:%M", time.localtime(t)), (min(max(X(t), rect.x + 16), rect.right - 16), rect.bottom + 1), self.f_s, MUTED, "mt")
        x = rect.x + 4
        for k in have:   # legend with latest value
            cur = S[k][-1][1]; lab = f"{LABEL.get(int(k), 'ch' + k)} {cur:.0f}"
            r = self.pill_rect(lab); r.topleft = (x, rect.y + 3); self.pill(lab, r.center, ccol(k)); x = r.right + 4

    def draw_info(self, rect):
        pygame.draw.rect(self.s, PANEL, rect)
        C = self.data.cls.get(self.band) or {}
        dets = C.get("detections", [])
        lx, y = rect.x + 6, rect.y + 6
        self.text(f"IDENTIFIED · {self.band_name(self.band)}", (lx, y), self.f_s, MUTED); y += 16
        if not dets: self.text("nothing yet…", (lx, y), self.f_m, MUTED)
        for d in dets[:9]:
            c = hexc(d["color"]); pygame.draw.rect(self.s, c, (lx, y + 3, 9, 9), border_radius=2)
            lab = d["label"].replace(" (Classic or BLE connections)", "").replace(" (Wi-Fi / Bluetooth)", "")
            if len(lab) > 30: lab = lab[:29] + "…"
            self.text(lab, (lx + 14, y), self.f_m, INK)
            cc = {"high": (47, 179, 68), "likely": (229, 160, 13)}.get(d["confidence"], MUTED)
            self.text(d["confidence"][0].upper(), (rect.x + 262, y), self.f_s, cc, "tr")
            y += 20
        # right column: confirmations + Bluetooth
        rx = rect.x + 272; y = rect.y + 6
        pygame.draw.line(self.s, LINE, (rx - 6, rect.y + 4), (rx - 6, rect.bottom - 4))
        self.text("CONFIRMED (15 min)", (rx, y), self.f_s, MUTED); y += 16
        R = self.data.raw or {}
        ok = [o for o in (R.get("ofdm") or {}).values() if str(o.get("verdict", "")).startswith("OFDM confirmed")]
        if ok:
            t = "Wi-Fi OFDM ch " + ", ".join(str(o["channel"]) + ("ax" if o.get("ax") else "") for o in sorted(ok, key=lambda o: o["channel"]))
            self.text(t[:34], (rx, y), self.f_m, (47, 179, 68)); y += 18
        D = R.get("decoded") or {}
        W = D.get("wifi") or {}
        if W.get("packets"):
            n = W["packets"]; f = W.get("formats") or {}
            mix = " ".join(f"{k.split()[0].replace('802.', '')} {round(100 * v / n)}%" for k, v in sorted(f.items(), key=lambda x: -x[1])[:3])
            self.text(f"{n} Wi-Fi hdrs: {mix}"[:36], (rx, y), self.f_s, INK); y += 14
            aps = [m["label"].replace(" (your AP)", "") for m in W.get("macs", []) if m.get("label") and m["label"].endswith("(your AP)")]
            if aps: self.text(("APs heard: " + ", ".join(dict.fromkeys(aps)))[:36], (rx, y), self.f_s, (47, 179, 68)); y += 14
        if self.band == "dect" and D.get("dect"):
            dd = D["dect"]; t = f"DECT: {len(dd.get('rfpis', []))} base(s) decoded" if dd.get("packets") else f"DECT: none in {dd.get('captures', 0)} caps"
            self.text(t, (rx, y), self.f_s, INK); y += 14
        if self.band == "n41" and D.get("cell"):
            cc = D["cell"]; t = "5G NR confirmed" if cc.get("nr") else "LTE confirmed" if cc.get("lte") else f"n41: no LTE/NR in {cc.get('captures', 0)} caps"
            self.text(t, (rx, y), self.f_s, INK); y += 14
        Z = D.get("ieee154") or {}
        if Z.get("pans"): self.text(("Thread/Zigbee PAN " + ", ".join(p["pan"] for p in Z["pans"][:3]))[:36], (rx, y), self.f_s, INK); y += 14
        bl = R.get("ble") or {}
        if bl:
            self.text("BLE pkts " + "  ".join(f"{k}:{v['packets']}" for k, v in sorted(bl.items())), (rx, y), self.f_m, INK); y += 18
        for p in (R.get("packets") or [])[:3]:
            lab = (p.get("name") or p.get("kind") or p.get("vendor") or p.get("pdu") or "")[:24]
            self.text(f"{time.strftime('%H:%M', time.localtime(p['ts']))} {lab}", (rx, y), self.f_s, MUTED); y += 14
        y += 6
        B = self.data.ble or {}
        self.text("BLUETOOTH (5 min)", (rx, y), self.f_s, MUTED); y += 16
        if B:
            self.text(f"{B.get('total', 0)} addr · {B.get('reports_per_min', 0):,}/min", (rx, y), self.f_m, INK); y += 18
            for g in (B.get("groups") or [])[:5]:
                if y > rect.bottom - 14: break
                self.text(f"{g['n']:>3} {g['kind'][:22]}", (rx, y), self.f_s, INK); y += 14
        elif not self.data.raw:
            self.text("loading…", (rx, y), self.f_m, MUTED)

    def draw_selection(self, rect, win):
        if not self.sel: return
        a, b = sorted(self.sel)
        xa, xb = self.fx(a, win, rect), self.fx(b, win, rect)
        ov = pygame.Surface((max(2, int(xb - xa)), rect.h), pygame.SRCALPHA); ov.fill((*FOCUS_C, 60)); self.s.blit(ov, (xa, rect.y))
        pygame.draw.line(self.s, FOCUS_C, (xa, rect.y), (xa, rect.bottom), 2); pygame.draw.line(self.s, FOCUS_C, (xb, rect.y), (xb, rect.bottom), 2)
        self.pill(f"{a:.2f}–{b:.2f} MHz" if b - a < 10 else f"{a:.1f}–{b:.1f} MHz", ((xa + xb) / 2, rect.y + 12), FOCUS_C)

    def draw_top(self):
        pygame.draw.rect(self.s, PANEL, (0, 0, W, 24))
        m = self.data.meta; age = (m["now"] - m["last_ts"]) if m and m.get("last_ts") else 1e9
        col = (47, 179, 68) if age < 20 else (229, 160, 13) if age < 120 else WARN_C
        pygame.draw.circle(self.s, col, (9, 12), 5)
        scan = (m or {}).get("scan", {})
        x = self.text(self.band_name(self.band), (18, 12), self.f_m, INK, "ml").right + 6
        if scan.get("mode") == "focus":
            lab = f"FOCUS {scan['lo']:g}-{scan['hi']:g}"; r = self.pill_rect(lab); r.midleft = (x, 12); self.pill(lab, r.center, FOCUS_C); x = r.right + 6
        if self.sdr_bad():
            lab = "ESP32 OFFLINE" if (m.get("sdr") or {}).get("state") != "stalled" else "SCANNER STALLED"
            r = self.pill_rect(lab); r.midleft = (x, 12); self.pill(lab, r.center, WARN_C, (255, 255, 255)); x = r.right + 6
        ql = self.quiet_left()
        if ql > 0:
            lab = f"RADIO OFF {int(ql // 60)}:{int(ql % 60):02d}"; r = self.pill_rect(lab); r.midleft = (x, 12); self.pill(lab, r.center, ACCENT); x = r.right + 6
        z = self.zoom.get(self.band)
        if z: x = self.text(f"zoom {z[0]:.1f}-{z[1]:.1f}", (x, 12), self.f_s, FOCUS_C, "ml").right + 6
        pl = (self.data.pilink or {}).get("now")
        if pl:
            t = f"Pi ch{pl['channel']} {pl.get('ap') or ''} {pl['signal']:.0f}dBm" if pl.get("state") == "connected" else f"Pi {pl.get('state')}"
            self.text(t, (W - 46, 12), self.f_s, MUTED, "mr")
        self.text(time.strftime("%H:%M"), (W - 4, 12), self.f_m, INK, "mr")
        if self.data.err: self.text("offline: " + self.data.err[:40], (W / 2, 12), self.f_s, WARN_C, "c")

    BUTTONS = ["view", "band", "chans", "zoom", "kind", "more"]
    def button_labels(self):
        return {"view": ("VIEW", VIEW_NAME[self.view]), "band": ("BAND", self.band_name(self.band)),
                "chans": ("CHANNELS" if self.band == "wifi" else "RANGE", (f"{len(self.enabled)} · {self.width}" if self.band == "wifi" else RANGE_NAME[self.range_s])),
                "zoom": ("ZOOM", "select…" if self.zoom_mode else ("on" if self.zoom.get(self.band) else "off")),
                "kind": ("DETECT", "Peak" if self.kind == "max" else "Avg"), "more": ("MORE", "…")}
    def draw_bottom(self):
        pygame.draw.rect(self.s, PANEL, (0, BAR_Y, W, H - BAR_Y))
        if self.sel_done:
            for i, (lab, col) in enumerate((("Zoom", ACCENT), ("Scan only", FOCUS_C), ("Cancel", LINE))):
                r = pygame.Rect(i * (W // 3) + 4, BAR_Y + 6, W // 3 - 8, H - BAR_Y - 12)
                pygame.draw.rect(self.s, col, r, border_radius=10); self.text(lab, r.center, self.f_l, ink_on(col), "c")
            return
        for i, k in enumerate(self.BUTTONS):
            r = pygame.Rect(i * BTN_W + 3, BAR_Y + 4, BTN_W - 6, H - BAR_Y - 8)
            active = (k == "zoom" and self.zoom_mode) or (k == self.panel)
            pygame.draw.rect(self.s, ACCENT if active else (38, 43, 52), r, border_radius=9)
            a, b = self.button_labels()[k]
            self.text(a, (r.centerx, r.y + 15), self.f_s, (230, 238, 255) if active else MUTED, "c")
            self.text(b, (r.centerx, r.y + 36), self.f_m, (255, 255, 255) if active else INK, "c")

    # ---- panels ----
    def panel_buttons(self):
        """List of (rect, label, action, state) for the open panel."""
        out = []
        if self.panel == "chans":
            for i, ch in enumerate(range(1, 14)):
                r = pygame.Rect(16 + (i % 7) * 64, 40 + (i // 7) * 52, 58, 44)
                out.append((r, str(ch), ("ch", ch), ch in self.enabled))
            for i, (lab, p) in enumerate((("US 1/6/11", [1, 6, 11]), ("EU 1/5/9/13", [1, 5, 9, 13]), ("All", list(range(1, 14))), ("None", []))):
                out.append((pygame.Rect(16 + i * 112, 148, 104, 40), lab, ("preset", p), False))
            for i, w in enumerate(("20", "40+", "40-")):
                out.append((pygame.Rect(16 + i * 112, 198, 104, 40), f"{w} MHz", ("width", w), self.width == w))
            out.append((pygame.Rect(16 + 3 * 112, 198, 104, 40), "Done", ("close",), False))
        elif self.panel == "range":
            for i, rs in enumerate(RANGES):
                out.append((pygame.Rect(16 + i * 112, 60, 104, 48), RANGE_NAME[rs], ("range", rs), self.range_s == rs))
            out.append((pygame.Rect(16 + 3 * 112, 198, 104, 40), "Done", ("close",), False))
        elif self.panel == "more":
            focus = ((self.data.meta or {}).get("scan") or {}).get("mode") == "focus"
            quiet = self.quiet_left() > 0
            q_items = [("Radio ON now", ("radio_on",)), ("(radio is off)", ("noop",))] if quiet else [("Quiet radio 15m", ("quiet", 15)), ("Quiet radio 1h", ("quiet", 60))]
            items = [("Range: " + RANGE_NAME[self.range_s], ("panel", "range")), *q_items,
                     ("Full scan" if focus else "(full scan)", ("full",)), ("Screen off", ("screen_off",)), ("Calibrate touch", ("calibrate",)),
                     ("Reset zoom", ("unzoom",)), ("Mark event", ("mark",))]
            rx = [(d["id"], d["name"], d.get("enabled")) for d in ((self.data.hw or {}).get("devices") or []) if d.get("enabled") is not None]
            for i, (lab, act) in enumerate(items):
                out.append((pygame.Rect(16 + (i % 4) * 112, 48 + (i // 4) * 62, 104, 54), lab, act, False))
            for i, (dv, name, on) in enumerate(rx[:3]):    # receiver on/off pills (lit = on)
                out.append((pygame.Rect(16 + i * 112, 172, 104, 54), f"{name.replace(' SDR', '')}: {'ON' if on else 'OFF'}", ("rxpow", dv, not on), bool(on)))
            out.append((pygame.Rect(16 + 3 * 112, 172, 104, 54), "Done", ("close",), False))
        elif self.panel == "esp":
            d = self.esp_dev() or {}; job = d.get("job") or {}
            acts = {a["id"] for a in d.get("actions", [])}
            chip = "Chip" in [k for k, v in d.get("details", [])]
            L, R = pygame.Rect(24, 254, 200, 50), pygame.Rect(240, 254, 216, 50)
            if job.get("state") in ("identify", "flash"): out.append((L, "Hide", ("esp_hide",), False))
            elif self.esp_confirm:
                out.append((L, "Cancel", ("esp_noconfirm",), False)); out.append((R, "Erase & flash", ("esp_flash",), True))
            elif "flash" in acts and "running" not in d.get("summary", ""):
                out.append((L, "Not now", ("esp_hide",), False)); out.append((R, "Flash ESP-SDR", ("esp_askflash",), True))
            elif "identify" in acts and not chip:
                out.append((L, "Not now", ("esp_hide",), False)); out.append((R, "Identify", ("esp_identify",), True))
            else:
                out.append((R, "OK", ("esp_hide",), True))
        elif self.panel == "sdr":
            out.append((pygame.Rect(24, 240, 200, 50), "Dismiss", ("sdr_dismiss",), False))
            out.append((pygame.Rect(240, 240, 216, 50), "Working…" if self.sdr_busy else "Power-cycle USB", ("sdr_recover",), True))
        elif self.panel and self.panel.startswith("confirm"):
            out.append((pygame.Rect(40, 150, 180, 56), "Yes", ("yes",), False))
            out.append((pygame.Rect(260, 150, 180, 56), "Cancel", ("close",), False))
        return out
    # ---- ESP32 disconnected dialog ----
    def sdr(self): return ((self.data.meta or {}).get("sdr") or {})
    def sdr_bad(self): return self.sdr().get("state") in ("disconnected", "error", "stalled")
    def sdr_key(self): s = self.sdr(); return f"{s.get('state')}:{round(s.get('since') or 0)}"
    # ---- newly plugged-in ESP32: identify / flash ESP-SDR ----
    def esp_dev(self):
        for d in ((self.data.hw or {}).get("devices") or []):
            if d["id"] == self.esp_id: return d
        return None
    def check_esp(self):
        if self.cal_pts is not None or self.screen_off: return
        if self.panel == "esp" and not self.esp_dev(): self.panel = None; self.say("ESP32 unplugged")
        if self.panel is None:
            for d in ((self.data.hw or {}).get("devices") or []):
                if (d.get("candidate") or d["id"].startswith("esp:")) and d.get("prompt") and d["id"] not in self.esp_dismissed:
                    self.esp_id = d["id"]; self.esp_confirm = False; self.panel = "esp"; break
    def esp_act(self, action, confirm=False):
        q = f"/api/hw/action?device={urllib.parse.quote(self.esp_id)}&action={action}" + ("&confirm=1" if confirm else "")
        def run():
            try: api(q, "POST", timeout=20)
            except urllib.error.HTTPError as e:
                try: msg = json.loads(e.read()).get("error") or str(e)
                except Exception: msg = str(e)
                self.say(msg[:48], 5)
            except Exception as e: self.say("Failed: " + str(e)[:40])
            self.data.hw_busy = True; self.data.t_hw = 0; self.data.kick(); self.dirty = True
        threading.Thread(target=run, daemon=True).start()

    def check_sdr(self):
        if self.cal_pts is not None: return
        if self.sdr_bad():
            if self.panel is None and self.sdr_dismissed != self.sdr_key(): self.panel = "sdr"
        elif self.panel == "sdr":
            self.panel = None; self.say("ESP32 reconnected", 5)
    def sdr_lines(self):
        s = self.sdr(); now = (self.data.meta or {}).get("now", time.time()); since = s.get("since") or now
        ago = now - since; ago_t = f"{int(ago)} s" if ago < 90 else f"{int(ago // 60)} min" if ago < 5400 else f"{ago / 3600:.1f} h"
        at = time.strftime("%H:%M:%S", time.localtime(since))
        st = s.get("state")
        if st == "disconnected":
            L = [f"Dropped off USB at {at} ({ago_t} ago).", "The Pi no longer sees it, so no new sweeps.", "Reseat the USB cable at both ends, or try", "another cable or socket."]
        elif st == "error":
            L = [f"Plugged in but not answering since {at}.", "Retrying. A USB power-cycle usually fixes it."]
        else:
            L = [f"No new sweeps since {at} ({ago_t} ago).", "The capture service may have stopped."]
        p = s.get("power") or {}
        if p.get("undervolt_now"): L.append("! Pi undervoltage now - use a 5 V 2.5 A supply.")
        elif p.get("undervolt_since_boot"): L.append("! Pi has seen undervoltage since boot.")
        rec = s.get("recover") or {}
        if rec.get("ts"): L.append(f"Last USB power-cycle {time.strftime('%H:%M', time.localtime(rec['ts']))}" + (" (auto)" if rec.get("auto") else "") + ("" if rec.get("ok") else " - failed"))
        return L
    def sdr_recover(self):
        if self.sdr_busy: return
        self.sdr_busy = True; self.say("Power-cycling USB…", 8)
        def run():
            try:
                r = api("/api/sdr/recover", "POST", timeout=45)
                self.say("ESP32 is back - reconnecting" if r.get("port_present") else "ESP32 did not reappear - check the cable", 6)
            except Exception as e:
                self.say("Failed: " + str(e)[:40])
            self.sdr_busy = False; self.dirty = True; self.data.kick()
        threading.Thread(target=run, daemon=True).start()

    def draw_panel(self):
        ov = pygame.Surface((W, H), pygame.SRCALPHA); ov.fill((0, 0, 0, 170)); self.s.blit(ov, (0, 0))
        pygame.draw.rect(self.s, PANEL, (8, 8, W - 16, H - 16), border_radius=12)
        title = {"chans": "Wi-Fi channels & width", "more": "More", "range": "Time range"}.get(self.panel, "Confirm")
        if self.panel == "esp":
            d = self.esp_dev() or {}; job = d.get("job") or {}
            pygame.draw.rect(self.s, ACCENT, (8, 8, W - 16, 6), border_top_left_radius=12, border_top_right_radius=12)
            nm = d.get("name", "")
            self.text(f"{nm} detected" if nm.startswith("ESP32") else "New ESP32 detected", (20, 26), self.f_l, INK)
            det = dict((k, v) for k, v in d.get("details", []))
            lines = [f"{det.get('Port', '')}  ·  {det.get('USB', '')}"[:54]]
            if det.get("Chip"): lines.append(f"Chip: {det['Chip']}"[:54])
            if det.get("ESP-SDR"): lines.append(f"ESP-SDR: {det['ESP-SDR']}"[:54])
            if self.esp_confirm: lines += ["", "Erase this board and install ESP-SDR?", "(whatever is on it now will be lost)"]
            elif job.get("msg"): lines.append(job["msg"][:54])
            else: lines.append(d.get("summary", "")[:54])
            y = 62
            for ln in lines:
                self.text(ln, (20, y), self.f_m, WARN_C if ln.startswith("(") or job.get("state") == "error" and ln == job.get("msg", "")[:54] else INK); y += 24
            if job.get("state") in ("identify", "flash"):
                bar = pygame.Rect(20, 228, W - 40, 12); pygame.draw.rect(self.s, GRID, bar, border_radius=6)
                pct = job.get("pct")
                if pct is None:
                    w = bar.w // 3; x = bar.x + int((time.time() * 120) % (bar.w - w)); pygame.draw.rect(self.s, ACCENT, (x, bar.y, w, bar.h), border_radius=6)
                else:
                    pygame.draw.rect(self.s, ACCENT, (bar.x, bar.y, int(bar.w * pct / 100), bar.h), border_radius=6)
                    self.text(f"{pct}%", (W - 20, 214), self.f_s, MUTED, "mr")
                self.dirty = True
        elif self.panel == "sdr":
            pygame.draw.rect(self.s, WARN_C, (8, 8, W - 16, 6), border_top_left_radius=12, border_top_right_radius=12)
            st = self.sdr().get("state")
            self.text({"disconnected": "Scanner radio disconnected", "error": "Scanner radio not responding"}.get(st, "Scanner stopped recording"), (20, 26), self.f_l, INK)
            y = 62
            for ln in self.sdr_lines():
                self.text(ln, (20, y), self.f_m, WARN_C if ln.startswith("!") else INK); y += 24
        else:
            self.text(title, (20, 18), self.f_m, MUTED)
        if self.panel.startswith("confirm"):
            self.text(self.confirm["msg"], (W / 2, 100), self.f_m, INK, "c")
        for r, lab, act, on in self.panel_buttons():
            col = ccol(act[1]) if act[0] == "ch" and on else ACCENT if on else (44, 50, 60)
            if act[0] == "full" and lab == "Full scan": col = FOCUS_C
            if act[0] == "radio_on": col = (47, 179, 68)
            if act[0] == "sdr_recover": col = WARN_C
            if act[0] in ("esp_flash", "esp_askflash", "esp_identify"): col = ACCENT
            pygame.draw.rect(self.s, col, r, border_radius=8)
            if act[0] == "ch" and act[1] >= 12: pygame.draw.rect(self.s, MUTED, r, 1, border_radius=8)
            self.text(lab, r.center, self.f_m, ink_on(col) if on or act[0] in ("full", "radio_on", "sdr_recover", "esp_flash", "esp_askflash", "esp_identify") else INK, "c")

    def draw_calibration(self):
        self.s.fill(BG)
        i = len(self.cal_raw); x, y = self.cal_pts[i]
        pygame.draw.circle(self.s, FOCUS_C, (x, y), 14, 2); pygame.draw.line(self.s, FOCUS_C, (x - 20, y), (x + 20, y), 2); pygame.draw.line(self.s, FOCUS_C, (x, y - 20), (x, y + 20), 2)
        self.text(f"Touch calibration {i + 1}/{len(self.cal_pts)}", (W / 2, H / 2 - 14), self.f_l, INK, "c")
        self.text("Tap the centre of the target with a fingernail or stylus", (W / 2, H / 2 + 12), self.f_m, MUTED, "c")

    def render(self):
        if self.screen_off:
            self.s.fill((0, 0, 0)); self.out.show(self.s); return
        if self.cal_pts is not None:
            self.draw_calibration(); self.out.show(self.s); return
        with self.data.lock:
            self.check_sdr(); self.check_esp()
            self.s.fill(BG); self.draw_top()
            if self.view == "split":
                self.draw_spectrum(pygame.Rect(PLOT.x, PLOT.y, PLOT.w, 88))
                self.draw_waterfall(pygame.Rect(PLOT.x, PLOT.y + 104, PLOT.w, PLOT.h - 104))
            elif self.view == "spec": self.draw_spectrum(pygame.Rect(PLOT.x, PLOT.y, PLOT.w, PLOT.h - 14))
            elif self.view == "wf": self.draw_waterfall(pygame.Rect(PLOT.x, PLOT.y, PLOT.w, PLOT.h - 14))
            elif self.view == "info": self.draw_info(pygame.Rect(4, PLOT.y, W - 8, PLOT.h))
            else: self.draw_floor(pygame.Rect(PLOT.x, PLOT.y, PLOT.w, PLOT.h - 14))
            if self.zoom_mode and not self.sel:
                self.pill("Drag across the plot to select a range · tap to zoom 4x", (W / 2, PLOT.bottom - 6), FOCUS_C)
            self.draw_bottom()
            if self.panel: self.draw_panel()
            if self.toast and time.time() < self.toast_t:
                t = self.toast
                while self.f_m.size(t)[0] > W - 24 and len(t) > 4: t = t[:-2]
                if t != self.toast: t = t.rstrip() + "…"
                self.pill(t, (W / 2, BAR_Y - 16), INK, BG, self.f_m)
        self.out.show(self.s)

    # ---- input ----
    def plot_rect_for_touch(self):
        if self.view == "split": return pygame.Rect(PLOT.x, PLOT.y, PLOT.w, PLOT.h)
        if self.view in ("floor", "info"): return None
        return pygame.Rect(PLOT.x, PLOT.y, PLOT.w, PLOT.h - 14)
    def on_down(self, x, y):
        self.press = (x, y, time.time())
        if self.screen_off or self.cal_pts is not None or self.panel: return
        pr = self.plot_rect_for_touch(); B = self.band_meta()
        if self.zoom_mode and pr and B and pr.collidepoint(x, y):
            f = self.xf(x, self.window(B), pr); self.sel = [f, f]; self.sel_done = False; self.dirty = True
    def on_move(self, x, y):
        if self.zoom_mode and self.sel and not self.sel_done and not self.panel:
            pr = self.plot_rect_for_touch(); B = self.band_meta()
            if pr and B:
                xx = min(max(x, pr.x), pr.right); self.sel[1] = self.xf(xx, self.window(B), pr); self.dirty = True
    def on_up(self, x, y):
        px, py, pt = self.press or (x, y, time.time()); self.press = None
        long_press = time.time() - pt > 2.5; tap = abs(x - px) < 14 and abs(y - py) < 14
        if self.screen_off or screenctl.screen_on() is False:     # off here, or from the web page: a touch wakes it
            self.screen_off = False; self.backlight(True); self.dirty = True; return
        if self.cal_pts is not None:
            self.cal_raw.append(self.last_raw)
            if len(self.cal_raw) == len(self.cal_pts):
                self.touch.save_cal(self.cal_raw, self.cal_pts); self.cal_pts = None; self.say("Touch calibrated")
            self.dirty = True; return
        if long_press and py < 26:
            self.start_calibration(); return
        if tap and py < 26 and not self.panel and self.sdr_bad():
            self.sdr_dismissed = None; self.panel = "sdr"; self.dirty = True; return
        if self.panel:
            for r, lab, act, on in self.panel_buttons():
                if r.collidepoint(x, y): self.do(act); break
            self.dirty = True; return
        if y >= BAR_Y:
            if self.sel_done:
                self.do(("sel", ("zoom", "scan", "cancel")[min(2, int(x // (W // 3)))])); return
            self.do(("btn", self.BUTTONS[min(5, int(x // BTN_W))])); return
        pr = self.plot_rect_for_touch(); B0 = self.band_meta()
        if not self.zoom_mode and tap and pr and B0 and pr.collidepoint(x, y) and self.view in ("split", "spec", "wf"):
            f = self.xf(x, self.window(B0), pr)
            hits = [d for d in (self.data.cls.get(self.band) or {}).get("detections", []) if d["lo"] - 0.5 <= f <= d["hi"] + 0.5 and d["kind"] != "wifi" or
                    (d["kind"] == "wifi" and d["lo"] <= f <= d["hi"])]
            hits.sort(key=lambda d: d["hi"] - d["lo"])
            short = lambda d: d["label"].replace(" (Classic or BLE connections)", "").replace(" (Wi-Fi / Bluetooth)", "").replace("advertising", "adv")
            self.say(f"{f:.1f} MHz: " + (" · ".join(short(d) for d in hits[:2]) if hits else "nothing identified here"), 5)
            return
        if self.zoom_mode and self.sel:
            a, b = sorted(self.sel); B = self.band_meta()
            if B and (b - a) < 0.01 * (self.window(B)[1] - self.window(B)[0]) and tap:   # tap = zoom 4x around point
                win = self.window(B); span = (win[1] - win[0]) / 4; c = a
                full = (B["f_lo"], B["f_lo"] + B["step"] * (B["n"] - 1))
                lo = max(full[0], c - span / 2); hi = min(full[1], lo + span)
                self.zoom[self.band] = (lo, hi); self.sel = None; self.zoom_mode = False; self.save_state(); self.data.kick()
            else:
                self.sel_done = True
            self.dirty = True
    def do(self, act):
        k = act[0]
        if k == "btn":
            b = act[1]
            if b == "view":
                self.view = VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)] if self.view in VIEWS else "split"
            elif b == "band":
                mb = (self.data.meta or {}).get("bands") or {"wifi": 1}; asg = (self.data.meta or {}).get("assign") or {}
                avail = [x for x in BANDS_ORDER if x in mb] + [x for x in mb if x not in BANDS_ORDER and asg.get(x)]   # plugin bands in use
                self.band = avail[(avail.index(self.band) + 1) % len(avail)] if self.band in avail else avail[0]
                self.sel = None; self.sel_done = False
            elif b == "chans": self.panel = "chans" if self.band == "wifi" else "range"
            elif b == "zoom":
                if self.zoom.get(self.band) and not self.zoom_mode:
                    self.zoom.pop(self.band); self.say("Zoom reset")
                else:
                    self.zoom_mode = not self.zoom_mode; self.sel = None; self.sel_done = False
                    if self.view == "floor": self.view = "split"
            elif b == "kind": self.kind = "mean" if self.kind == "max" else "max"
            elif b == "more": self.panel = "more"
            self.save_state(); self.data.kick()
        elif k == "sel":
            a, b = sorted(self.sel) if self.sel else (0, 0)
            if act[1] == "zoom" and b > a:
                self.zoom[self.band] = (a, b); self.say(f"Zoomed to {a:.1f}–{b:.1f} MHz")
            elif act[1] == "scan" and b > a:
                self.confirm = {"msg": f"Scan ONLY {a:.2f}–{b:.2f} MHz? (stops the full sweep)", "act": ("focus", a, b)}; self.panel = "confirm"
            self.sel = None; self.sel_done = False; self.zoom_mode = False; self.save_state(); self.data.kick()
        elif k == "ch":
            self.enabled ^= {act[1]}; self.save_state()
        elif k == "preset": self.enabled = set(act[1]); self.save_state()
        elif k == "width": self.width = act[1]; self.save_state()
        elif k == "range": self.range_s = act[1]; self.save_state(); self.data.kick()
        elif k == "panel": self.panel = act[1]
        elif k == "close": self.panel = None; self.confirm = None
        elif k == "unzoom": self.zoom.pop(self.band, None); self.panel = None; self.save_state()
        elif k == "quiet":
            self.confirm = {"msg": f"Turn the Pi's Wi-Fi + Bluetooth off for {act[1]} min?", "act": ("quiet", act[1])}; self.panel = "confirm"
        elif k == "full":
            try: api("/api/scan?mode=full", "POST"); self.say("Back to full scan"); self.band = "wifi" if self.band == "focus" else self.band
            except Exception as e: self.say("Failed: " + str(e)[:40])
            self.panel = None; self.data.kick()
        elif k == "radio_on":
            try:
                api("/api/quiet/end", "POST"); self.data.quiet = [[a, min(b, time.time())] for a, b in self.data.quiet]
                self.say("Pi radio back on — reconnecting", 5)
            except Exception as e:
                self.say("Failed: " + str(e)[:40])
            self.panel = None; self.data.kick()
        elif k == "noop": pass
        elif k == "mark":
            self.panel = None; t = time.strftime("%H:%M:%S")
            try:
                api("/api/events?source=touchscreen&text=" + urllib.parse.quote(f"Marked on touchscreen {t}"), "POST")
                self.say(f"Event marked at {t} - rename it on the web page", 5)
            except Exception as e:
                self.say("Failed: " + str(e)[:40])
            self.data.kick()
        elif k == "esp_hide": self.esp_dismissed.add(self.esp_id); self.panel = None; self.esp_confirm = False
        elif k == "esp_identify": self.esp_act("identify")
        elif k == "esp_askflash": self.esp_confirm = True
        elif k == "esp_noconfirm": self.esp_confirm = False
        elif k == "esp_flash": self.esp_confirm = False; self.esp_act("flash", confirm=True); self.say("Flashing ESP-SDR…", 4)
        elif k == "sdr_dismiss": self.sdr_dismissed = self.sdr_key(); self.panel = None
        elif k == "sdr_recover": self.sdr_recover()
        elif k == "screen_off": self.panel = None; self.screen_off = True; self.backlight(False)
        elif k == "rxpow":
            dv, on = act[1], act[2]
            def run():
                try:
                    req = urllib.request.Request(API + "/api/hw/config", method="POST", data=json.dumps(dict(device=dv, key="enabled", value=on)).encode(),
                                                 headers={"Content-Type": "application/json"})
                    urllib.request.urlopen(req, timeout=15).read()
                    self.say(("Enabled " if on else "Disabled ") + dv.replace("sdr24", "ESP32").replace("sdr5", "C5"), 4)
                except Exception as e: self.say("Failed: " + str(e)[:40])
                self.data.t_hw = 0; self.data.kick(); self.dirty = True
            threading.Thread(target=run, daemon=True).start()
        elif k == "calibrate": self.panel = None; self.start_calibration()
        elif k == "yes" and self.confirm:
            a = self.confirm["act"]; self.panel = None; self.confirm = None
            try:
                if a[0] == "quiet": api(f"/api/quiet?minutes={a[1]}", "POST"); self.say(f"Pi radio off for {a[1]} min")
                elif a[0] == "focus":
                    api(f"/api/scan?mode=focus&lo={a[1]:.3f}&hi={a[2]:.3f}", "POST")
                    self.band = "focus"; self.say("Focus scan starting…", 5)
            except Exception as e:
                self.say("Failed: " + str(e)[:40])
            self.save_state(); self.data.kick()
        self.dirty = True
    def start_calibration(self):
        self.panel = None; self.cal_pts = [(30, 30), (W - 30, 30), (W - 30, H - 30), (30, H - 30), (W // 2, H // 2)]; self.cal_raw = []; self.dirty = True
    def backlight(self, on):
        try: screenctl.set_screen(on)          # both backlight signals (see screenctl.py)
        except Exception as e: print(f"tft: backlight: {e}", flush=True)

    def keep_quiet(self):
        """Skip redraws now? Each one is heard by an SDR beside the display (see screenctl.py): none while the screen is
        dark (switched off here or on the web page) or while a receiver listens for sensors. A touch always gets a picture."""
        now = time.monotonic()
        if self.press or now - self.t_touch < TOUCH_AWAKE_S: return False
        if now - self.t_quiet >= 0.5:
            self.t_quiet = now; self.quiet = bool(screenctl.dark()) or screenctl.held(DATA_DIR)
        return self.quiet

    def loop(self):
        last = 0; not_before = None
        while True:
            for kind, rx, ry in self.touch.events():
                self.last_raw = (rx, ry); self.t_touch = time.monotonic()
                x, y = self.touch.map(rx, ry)
                (self.on_down if kind == "down" else self.on_move if kind == "move" else self.on_up)(x, y)
            now = time.time()
            due = self.dirty and now - last > (0.08 if self.press else 0.25) or now - last > (1 if self.quiet_left() > 0 else 5)
            if due and not self.keep_quiet():
                touched = self.press or time.monotonic() - self.t_touch < TOUCH_AWAKE_S
                if not_before is None: not_before = now + (0 if touched else screenctl.redraw_delay())
                if now >= not_before or touched: self.dirty = False; last = now; not_before = None; self.render()
            time.sleep(0.02)

def main():
    import signal
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    out = Output(); touch = Touch()
    app = App(out, touch)
    if OUT.startswith("png:"):      # test mode: render a few frames and exit
        time.sleep(float(os.environ.get("AIRSCAN_TFT_WAIT", "3"))); app.render(); return app
    app.loop()

if __name__ == "__main__":
    main()
