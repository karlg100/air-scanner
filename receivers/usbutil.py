"""USB helpers shared by drivers: sysfs lookups, "is this port open elsewhere", USB device reset, hub power-cycling."""
import os, glob, fcntl, subprocess

SYS = os.environ.get("AIRSCAN_SYSFS", "/sys")      # tests point these two at a fake tree
DEVDIR = os.environ.get("AIRSCAN_DEVDIR", "/dev")


def dev_path(tty):
    return os.path.join(DEVDIR, tty)


def read(p, default=None):
    try:
        with open(p) as f: return f.read().strip()
    except Exception:
        return default


def usb_dir_of_tty(tty):
    """sysfs directory of the USB device behind /dev/<tty> (the one with idVendor), or None."""
    d = os.path.realpath(f"{SYS}/class/tty/{os.path.basename(tty)}/device")
    for _ in range(6):
        if os.path.exists(os.path.join(d, "idVendor")): return d
        d = os.path.dirname(d)
    return None


def usb_info(d):
    """vid, pid, serial, product, manufacturer, busnum, devnum of a sysfs USB device directory."""
    g = lambda k: read(os.path.join(d, k))
    return dict(vid=g("idVendor") or "", pid=g("idProduct") or "", serial=g("serial"), product=g("product"),
                maker=g("manufacturer"), busnum=g("busnum"), devnum=g("devnum"), path=os.path.basename(d))


def usb_devices(ids):
    """sysfs USB devices whose vid:pid is in `ids`. Returns [(dir, info)]."""
    out = []
    for d in sorted(glob.glob(f"{SYS}/bus/usb/devices/*")):
        vid, pid = read(os.path.join(d, "idVendor")), read(os.path.join(d, "idProduct"))
        if vid and f"{vid}:{pid}" in ids: out.append((d, usb_info(d)))
    return out


def ttys():
    try: return sorted(t for t in os.listdir(f"{SYS}/class/tty") if t.startswith(("ttyUSB", "ttyACM")))
    except OSError: return []


def _family():
    """This process and its children: their open files don't count as 'in use by another program'."""
    me, kids = os.getpid(), set()
    for st in glob.glob("/proc/[0-9]*/stat"):
        try:
            f = open(st).read().rsplit(")", 1)[1].split()
            if int(f[1]) == me: kids.add(int(st.split("/")[2]))
        except Exception:
            pass
    return {me} | kids


def open_elsewhere(path):
    """Is `path` open in a process outside this one and its children?"""
    ours = _family()
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if int(fd.split("/")[2]) in ours: continue
            if os.readlink(fd) == path: return True
        except (OSError, ValueError):
            pass
    return False


def holders(path):
    """PIDs that have `path` open."""
    out = set()
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if os.readlink(fd) == path: out.add(int(fd.split("/")[2]))
        except (OSError, ValueError):
            pass
    return out


USBDEVFS_RESET = 0x5514


def usb_reset(busnum, devnum):
    """Re-enumerate one USB device (like unplugging it) through USBDEVFS_RESET. Needs write access to its usbfs node
    (the udev rule in system/udev gives that to the plugdev group for known receivers)."""
    p = f"/dev/bus/usb/{int(busnum):03d}/{int(devnum):03d}"
    fd = os.open(p, os.O_WRONLY)
    try: fcntl.ioctl(fd, USBDEVFS_RESET, 0)
    finally: os.close(fd)
    return f"reset {p}"


def hub_power_cycle(hub=None, ports=None):
    """Cut and restore power to USB sockets with uhubctl (on a Pi 3 all four sockets are ganged). Returns (ok, message)."""
    hub = hub or os.environ.get("AIRSCAN_USB_HUB", "1-1"); ports = ports or os.environ.get("AIRSCAN_USB_PORTS", "2-5")
    try:
        r = subprocess.run(["sudo", "-n", "/usr/sbin/uhubctl", "-l", hub, "-p", ports, "-a", "cycle", "-d", "3"],
                           capture_output=True, text=True, timeout=30)
        return r.returncode == 0, ((r.stdout + r.stderr).strip().splitlines() or [""])[-1]
    except Exception as e:
        return False, str(e)
