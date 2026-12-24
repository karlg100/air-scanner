"""The PiTFT's framebuffer and backlight, for the touchscreen app (tft.py) and the web page's Touchscreen card.

Framebuffer: found by its driver name (fb_hx8357d on the PiTFT 3.5"), not by number. Which /dev/fbN it gets depends on
what else registers a framebuffer first, and changes across boots.

Backlight: on the PiTFT 3.5" two signals light it, and either one high keeps it on: the touch controller's GPIO 2 (the
kernel's soc:backlight, what /sys/class/backlight switches) and the Pi's GPIO 18, which Adafruit wires in through the
"Lite #18" jumper for PWM dimming. GPIO 18 floats high, so switching soc:backlight alone does nothing visible. Turning
the screen off drives both low; turning it on puts GPIO 18 back as an input. AIRSCAN_TFT_BL_GPIO picks another pin, or
"" to leave the Pi's pins alone (for a board where that jumper is cut).

Radio noise: each redraw sends the whole picture to the display over SPI, about 100 ms of noise that an SDR next to it
hears (strongest found: 434.35 MHz). hold() asks the touchscreen app to stop redrawing while a receiver listens to
sensors; the app also stops while the screen is dark.
"""
import glob
import os
import re
import shutil
import subprocess
import time

FB_NAMES = ("hx8357", "ili9341", "ili9486", "ili9488", "st7789", "st7735", "pitft", "panel", "mipi")
BL_GPIO = os.environ.get("AIRSCAN_TFT_BL_GPIO", "18")
SYS = os.environ.get("AIRSCAN_SYSFS_ROOT", "")          # tests point this at a fake tree


def _read(p):
    try:
        with open(SYS + p) as f: return f.read().strip()
    except OSError:
        return None


def find_fb():
    """-> dict(dev, name, size) for the PiTFT's framebuffer, or None."""
    want = os.environ.get("AIRSCAN_FB")
    try: names = sorted(os.listdir(SYS + "/sys/class/graphics"))
    except OSError: return None
    for d in names:
        if not d.startswith("fb") or not d[2:].isdigit(): continue
        name = (_read(f"/sys/class/graphics/{d}/name") or "").lower()
        if want == d or any(k in name for k in FB_NAMES):
            size = _read(f"/sys/class/graphics/{d}/virtual_size") or ""
            return dict(dev=f"/dev/{d}", name=name, size=size.replace(",", "×"))
    return None


def backlights():
    try: return sorted(os.listdir(SYS + "/sys/class/backlight"))
    except OSError: return []


def _run(cmd):
    """Run directly, then with sudo -n if that's refused. -> True on success."""
    for c in (cmd, ["sudo", "-n"] + cmd):
        try:
            if subprocess.run(c, capture_output=True, text=True, timeout=5).returncode == 0: return True
        except (OSError, subprocess.TimeoutExpired):
            pass
    return False


def _write(path, value):
    try:
        with open(SYS + path, "w") as f: f.write(value)
        return True
    except OSError:
        return not SYS and _run(["sh", "-c", f"echo {value} > {path}"])


def gpio_driven_low():
    """True when the backlight GPIO is an output driven low (we turned the screen off), False otherwise, None if unknown."""
    if not BL_GPIO or not shutil.which("pinctrl"): return None
    try: out = subprocess.run(["pinctrl", "get", BL_GPIO], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired): return None
    return " op " in f" {out} " and "lo" in out.split("|")[-1]


def screen_on():
    """Is the screen lit? None when there's no backlight control to ask."""
    bls = backlights()
    if not bls and gpio_driven_low() is None: return None
    if any(_read(f"/sys/class/backlight/{b}/bl_power") not in (None, "0") for b in bls): return False
    return gpio_driven_low() is not True


def dark():
    """Is the backlight switched off? Reads only sysfs, so it's cheap enough to ask every second. None: can't tell."""
    v = [_read(f"/sys/class/backlight/{b}/bl_power") for b in backlights()]
    v = [x for x in v if x is not None]
    return any(x != "0" for x in v) if v else None


# ---- "don't redraw now": a file per receiver in the data folder, saying until when (monotonic time, which all processes share) ----
HOLD_MAX_S = 90.0          # a longer one is left over from before a reboot, or a mistake: ignored


def _hold_file(data_dir, who): return os.path.join(data_dir, "screen_hold." + re.sub(r"\W", "_", who))


def hold(data_dir, who, seconds):
    """Ask the touchscreen app not to redraw while receiver `who` listens. It ends by itself, also if the caller dies."""
    p = _hold_file(data_dir, who)
    try:
        with open(p + ".tmp", "w") as f: f.write(f"{time.monotonic() + min(seconds, HOLD_MAX_S):.2f}")
        os.replace(p + ".tmp", p)
    except OSError:
        pass


def release(data_dir, who):
    try: os.remove(_hold_file(data_dir, who))
    except OSError: pass


def held(data_dir):
    """Does any receiver want the screen to stand still?"""
    for p in glob.glob(os.path.join(glob.escape(data_dir), "screen_hold.*")):
        if p.endswith(".tmp"): continue
        try:
            with open(p) as f: left = float(f.read()) - time.monotonic()
        except (OSError, ValueError):
            continue
        if 0 < left <= HOLD_MAX_S: return True
    return False


def set_screen(on):
    """Light or darken the screen. -> dict of what was switched."""
    done = {}
    for b in backlights():
        done[b] = _write(f"/sys/class/backlight/{b}/bl_power", "0" if on else "1")
    if BL_GPIO and shutil.which("pinctrl") and find_fb():
        done[f"gpio{BL_GPIO}"] = _run(["pinctrl", "set", BL_GPIO, "ip", "pn"] if on else ["pinctrl", "set", BL_GPIO, "op", "dl"])
    if not done: raise RuntimeError("no backlight control found")
    return done
