"""Minimal ESP-SDR serial client (burst firmware, UART)."""
import serial, time, zlib, struct, json, os, secrets

def is_native_usb(port):
    """Is this tty an Espressif native USB-Serial/JTAG port (USB vendor 303a)?"""
    d = os.path.realpath(os.environ.get("AIRSCAN_SYSFS", "/sys") + f"/class/tty/{os.path.basename(port)}/device")
    for _ in range(6):
        p = os.path.join(d, "idVendor")
        if os.path.exists(p):
            try: return open(p).read().strip() == "303a"
            except OSError: return False
        d = os.path.dirname(d)
    return False

class ESPSDR:
    def __init__(self, port="/dev/ttyUSB0", baud=2000000, timeout=3, run_baud=1000000, native=None):
        if native is None: native = is_native_usb(port)
        self.native = native
        if native:
            # Espressif USB-Serial/JTAG (C5, C3, C6, S3...): baud is meaningless, and DTR/RTS must stay as the kernel sets
            # them on open. Driving them low resets the chip, and with DTR low into download mode.
            self.s = serial.Serial(); self.s.port = port; self.s.baudrate = 115200; self.s.timeout = timeout
            self.s.write_timeout = 5; self.s.dtr = True; self.s.rts = True; self.s.open()
            time.sleep(0.3); run_baud = None
        else:
            self.s = serial.Serial(port, baud, timeout=timeout)
            # Opening a CH340 port does not reset the board, and a previous session may
            # have left it at another baud. Pulse EN via RTS (DTR low keeps GPIO0 high).
            self.s.dtr = False
            self.s.rts = True; time.sleep(0.2); self.s.rts = False
            time.sleep(2.5)
        for attempt in range(4):
            try:
                self.sync(); break
            except RuntimeError:
                if attempt == 3: raise
                time.sleep(1)
        if run_baud and run_baud != baud:
            self.set_baud(run_baud)

    def sync(self):
        nonce = str(secrets.randbelow(10**9))
        self.s.write(b"\n")
        time.sleep(0.2)
        self.s.reset_input_buffer()
        self.s.write(f"SYNC {nonce}\n".encode())
        end = time.time() + 5
        buf = b""
        while time.time() < end:
            buf += self.s.read(self.s.in_waiting or 1)
            if f"SYNC {nonce}".encode() in buf:
                self.s.readline()
                return
        raise RuntimeError("no SYNC echo: %r" % buf[-200:])

    def set_baud(self, baud=1000000):
        """CH340 bridges drop bytes at 2 Mbaud; switch both ends to 1 Mbaud."""
        self.s.write(f"BAUD {baud}\n".encode())
        self.s.flush()
        r = self.s.readline().decode(errors="replace").strip()
        time.sleep(0.05)
        self.s.baudrate = baud
        time.sleep(0.05)
        self.s.reset_input_buffer()
        self.sync()
        return r

    def cmd(self, line):
        self.s.write((line + "\n").encode())
        r = self.s.readline().decode(errors="replace").strip()
        if r.startswith("ERR"):
            raise RuntimeError(f"{line}: {r}")
        return r

    def read_exact(self, n):
        out = bytearray()
        while len(out) < n:
            chunk = self.s.read(n - len(out))
            if not chunk:
                raise TimeoutError(f"short read {len(out)}/{n}")
            out += chunk
        return bytes(out)

    def cap16(self, samples, rate_code=0):
        r = self.cmd(f"CAP16 {samples} {rate_code}")
        _, n, crc, us = r.split()
        data = self.read_exact(int(n) * 2)
        if zlib.crc32(data) != int(crc, 16):
            raise RuntimeError("CRC mismatch")
        import numpy as np
        a = np.frombuffer(data, dtype=np.int8).astype(np.float32).reshape(-1, 2)
        return (a[:, 0] - 1j * a[:, 1]), int(us)   # undo the negated Q

    def close(self):
        try: self.cmd("RELEASE")
        except Exception: pass
        self.s.close()


# ---- on-chip spectrum (SPEC) ----
import numpy as _np

def spec_run(dev, ms, rate_code=0, bins=256, detector=0, mirror=True):
    """Run SPEC for `ms` milliseconds. Returns (center_MHz, sample_rate, list of (ffts, flags, gainmeta, power_dB array))."""
    dev.s.write(f"SPEC {ms} 1 1 {detector} {rate_code} {bins}\n".encode())
    head = dev.s.readline().decode(errors="replace").split()
    if not head or head[0] != "SPEC":
        raise RuntimeError(f"SPEC start: {head}")
    nb, rate, _, mhz = int(head[1]), int(head[2]), head[3], int(head[4])
    flen = 28 + nb + 4
    buf = bytearray(); frames = []; end = None
    deadline = time.time() + ms / 1000 + 4
    while time.time() < deadline:
        buf += dev.s.read(dev.s.in_waiting or 1)
        while True:
            j = buf.find(b"SPC1"); k = buf.find(b"SPECEND")
            if k >= 0 and (j < 0 or k < j):
                nl = buf.find(b"\n", k)
                if nl < 0: break
                end = bytes(buf[k:nl]).decode(); del buf[:nl + 1]; break
            if j < 0 or len(buf) < j + flen: break
            fr = bytes(buf[j:j + flen])
            if zlib.crc32(fr[:-4]) == struct.unpack("<I", fr[-4:])[0]:
                ffts, flags, gm = struct.unpack_from("<HBB", fr, 20)
                mult = fr[27] or 2
                p = _np.frombuffer(fr, dtype=_np.uint8, count=nb, offset=28).astype(_np.float32) / mult
                # ESP32 on-chip FFT runs on (I,-Q) so the spectrum is mirrored about the LO;
                # reverse it (k -> N-k) before centring. Verified against raw I/Q (corr 0.84 vs ~0).
                if mirror:
                    p = _np.roll(p[::-1], 1)
                frames.append((ffts, flags, gm, _np.fft.fftshift(p)))
                del buf[:j + flen]
            else:
                del buf[:j + 4]
        if end: break
    if not end:
        raise RuntimeError("no SPECEND")
    return mhz, rate, frames, end

def freq_axis(center_mhz, rate, bins):
    return center_mhz + (_np.arange(bins) - bins // 2) * (rate / 1e6 / bins)
