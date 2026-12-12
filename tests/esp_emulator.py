"""An emulated ESP-SDR board on a pseudo-terminal, for testing the ESP-SDR plugin, the supervisor and the scanner worker
without hardware. It speaks enough of the firmware's serial protocol: SYNC, INFO, CAPS, GAIN, GAIN?, BANDWIDTH, FREQ,
TRANSPORT?, RELEASE, SPEC (with mirrored on-chip FFT frames, as the real chips send them), CAP16, and empty SURVEY /
ZSURVEY replies for the modem layer.

The scene: a noise floor, a strong 20 MHz channel at 2437 MHz, and a 5 GHz channel at 5180 MHz.

make_board() also builds the sysfs entries the drivers look at (AIRSCAN_SYSFS) and a /dev symlink (AIRSCAN_DEVDIR).
pty_shim/sitecustomize.py makes pyserial ignore the DTR/RTS ioctls a pty doesn't support.
"""
import os, pty, struct, threading, time, zlib, tty as _tty
import numpy as np

PROFILES = {
    "esp32c5": dict(info="C5SDR 1 emulated esp32c5", caps="CAPS SPEC CAP16 SURVEY CAPSNIFF ZSURVEY", gain_max=80,
                    rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}, vid="303a", pid="1001", tty="ttyACM0"),
    "esp32":   dict(info="ESP32SDR 1 emulated esp32", caps="CAPS SPEC CAP16", gain_max=81,
                    rates={0: 80e6, 1: 40e6, 6: 16e6}, vid="1a86", pid="7523", tty="ttyUSB0"),
}
SCENE = [(2437.0, 18.0, 30.0), (5180.0, 18.0, 25.0)]     # (centre MHz, width MHz, dB over the floor)
FLOOR = 40.0


class FakeEsp:
    def __init__(self, profile):
        self.P = PROFILES[profile]; self.profile = profile
        self.freq = 2437; self.bw = 48; self.gain = 60
        self.master, slave = pty.openpty()
        _tty.setraw(self.master); _tty.setraw(slave)
        self.slave_path = os.ttyname(slave); self._slave = slave
        self.commands = []
        self.stop = False
        threading.Thread(target=self._loop, daemon=True).start()

    def _send(self, b):
        if isinstance(b, str): b = b.encode()
        view = memoryview(b)
        while view:
            try: n = os.write(self.master, view); view = view[n:]
            except BlockingIOError: time.sleep(0.001)
            except OSError: return

    def _loop(self):
        buf = b""
        while not self.stop:
            try: chunk = os.read(self.master, 4096)
            except OSError: time.sleep(0.05); continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.decode(errors="replace").strip()
                if line: self._cmd(line)

    def _spectrum(self, lo, rate, nb):
        df = rate / 1e6 / nb
        f = lo + (np.arange(nb) - nb // 2) * df
        c = np.full(nb, FLOOR) + np.random.default_rng().normal(0, 0.7, nb)
        for fc, w, lvl in SCENE:
            c[np.abs(f - fc) <= w / 2] += lvl
        c[nb // 2] += 15                                   # DC spike
        q = np.fft.ifftshift(c)                            # natural FFT order
        m = np.roll(q[::-1], 1)                            # the chip's FFT is mirrored about the LO
        return np.clip(np.round(m * 2), 0, 255).astype(np.uint8)   # mult = 2

    def _cmd(self, line):
        p = line.split(); c = p[0].upper(); self.commands.append(line)
        if c == "SYNC": self._send(f"SYNC {p[1] if len(p) > 1 else ''}\n")
        elif c == "INFO": self._send(self.P["info"] + "\n")
        elif c == "CAPS": self._send(self.P["caps"] + "\n")
        elif c == "GAIN?": self._send(f"GAIN MANUAL {self.gain} 0 {self.P['gain_max']} 1\n")
        elif c == "GAIN": self.gain = int(p[2]); self._send("OK\n")
        elif c == "BANDWIDTH": self.bw = int(p[1]); self._send("OK\n")
        elif c == "FREQ": self.freq = int(p[1]); self._send("OK\n")
        elif c == "TRANSPORT?": self._send("TRANSPORT emulated\n")
        elif c in ("RELEASE", "BAUD"): self._send("OK\n")
        elif c == "SPEC":
            ms, det, code, nb = int(p[1]), int(p[4]), int(p[5]), int(p[6])
            rate = self.P["rates"][code]
            self._send(f"SPEC {nb} {int(rate)} x {self.freq}\n")
            for _ in range(max(1, ms // 50)):
                data = self._spectrum(self.freq, rate, nb).tobytes()
                head = b"SPC1" + bytes(16) + struct.pack("<HBB", 20, 0, 0) + bytes(3) + bytes([2])
                fr = head + data
                self._send(fr + struct.pack("<I", zlib.crc32(fr)))
            self._send("SPECEND ok\n")
        elif c == "CAP16":
            n, code = int(p[1]), int(p[2]); rate = self.P["rates"][code]
            t = np.arange(n) / rate; r = np.random.default_rng()
            x = 3 * (r.standard_normal(n) + 1j * r.standard_normal(n)) + 40 * np.exp(2j * np.pi * 1.0e6 * t) * (r.random() < 0.5)
            iq = np.empty(2 * n, np.int8); iq[0::2] = np.clip(x.real, -127, 127); iq[1::2] = np.clip(-x.imag, -127, 127)
            data = iq.tobytes()
            self._send(f"CAP16 {n} {zlib.crc32(data):08x} 1000\n"); self._send(data)
        elif c == "SURVEY":
            chs = p[2].split(","); self._send("SURVEY ok\n")
            for ch in chs: self._send(f"SV {ch} {p[1]}\nSVEND {ch} 0 0\n")
            self._send("SURVEYEND\n")
        elif c == "ZSURVEY":
            chs = p[2].split(",") if len(p) > 2 else [str(x) for x in range(11, 27)]; self._send("ZSURVEY ok\n")
            for ch in chs: self._send(f"ZC {ch} {p[1]} -90 0 0\nZCEND {ch}\n")
            self._send("ZSURVEYEND\n")
        else:
            self._send(f"ERR unknown {c}\n")


def make_board(root, profile, serial="EMU0001", busnum=1, devnum=5):
    """Start an emulated board and give it sysfs entries under root/sys and a node under root/dev."""
    fe = FakeEsp(profile); P = PROFILES[profile]
    sysfs, dev = os.path.join(root, "sys"), os.path.join(root, "dev")
    usb = os.path.join(sysfs, "devices", "usb1", f"1-{devnum}")
    itf = os.path.join(usb, f"1-{devnum}:1.0")
    os.makedirs(itf, exist_ok=True); os.makedirs(os.path.join(sysfs, "class", "tty", P["tty"]), exist_ok=True); os.makedirs(dev, exist_ok=True)
    for k, v in dict(idVendor=P["vid"], idProduct=P["pid"], serial=serial if P["vid"] == "303a" else "", product=f"emulated {profile}",
                     manufacturer="test", busnum=str(busnum), devnum=str(devnum)).items():
        if v: open(os.path.join(usb, k), "w").write(v + "\n")
    link = os.path.join(sysfs, "class", "tty", P["tty"], "device")
    if not os.path.islink(link): os.symlink(itf, link)
    node = os.path.join(dev, P["tty"])
    if os.path.lexists(node): os.remove(node)
    os.symlink(fe.slave_path, node)
    return fe
