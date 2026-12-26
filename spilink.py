"""The ESP32s' fast way out: SPI instead of USB, for an ESP32-C5's recordings and an original ESP32's captures (wiring and block
format: docs/esp32-spi.md).

The Pi is the SPI master. The board offers blocks of 16 KiB and changes the level of its "ready" line for each one, so every
edge stands for exactly one block. Commands and replies stay on USB. (An original ESP32 offers one block of 32 KiB for each capture.) Only the standard library is needed: spidev and the GPIO
character device are plain ioctls."""
import ctypes, fcntl, glob, json, os, queue, select, struct, threading, time, weakref, zlib

DEV = os.environ.get("AIRSCAN_SPI", "/dev/spidev1.0")
READY = int(os.environ.get("AIRSCAN_SPI_READY", "26"))   # GPIO number, header pin 37
DEV_ESP32 = os.environ.get("AIRSCAN_SPI_ESP32", "/dev/spidev5.0")
READY_ESP32 = int(os.environ.get("AIRSCAN_SPI_ESP32_READY", "6"))   # header pin 31
BLOCK = 16384
HEAD = struct.Struct("<4sIII16x")
# 50 MHz is left out: it passes short tests, and then damages a third of a recording's blocks (docs/esp32-spi.md).
SPEEDS = (33_400_000, 25_000_000, 20_000_000, 12_500_000, 5_000_000)   # a Pi 5 divides 200 MHz by an even number

_SPI_MESSAGE, _SPI_MODE = 0x40206B00, 0x40016B01
_CHIPINFO, _GET_LINE = 0x8044B401, 0xC250B407
_INPUT, _RISING, _FALLING, _PULL_DOWN = 1 << 2, 1 << 4, 1 << 5, 1 << 9


def parse(raw):
    """(block number, payload) of one block; None if its header is damaged or isn't one."""
    magic, seq, n, check = HEAD.unpack_from(raw)
    if magic != b"SPB1" or check != 0x31425053 ^ seq ^ n ^ 0x5A5AA5A5 or n > len(raw) - HEAD.size: return None
    return seq, raw[HEAD.size:HEAD.size + n]


def _header_chip():
    """The GPIO chip that holds the 40-pin header; its number differs between kernels."""
    for path in sorted(glob.glob("/dev/gpiochip*")):
        try:
            fd = os.open(path, os.O_RDWR | os.O_CLOEXEC); b = bytearray(68)
            try: fcntl.ioctl(fd, _CHIPINFO, b)
            finally: os.close(fd)
        except OSError: continue
        if bytes(b[32:64]).split(b"\0")[0] in (b"pinctrl-rp1", b"pinctrl-bcm2711", b"pinctrl-bcm2835"): return path
    raise OSError("no GPIO header found")


_open = weakref.WeakSet()


def _forked():
    """A forked helper process gets copies of the files, and the kernel keeps the ready line taken until all are closed."""
    for link in list(_open): link.close()


os.register_at_fork(after_in_child=_forked)


class Link:
    """late: take each bit at the clock edge on which the board already moves to the next one, half a clock later than SPI mode 0
    has it. The board's answer is a few nanoseconds behind the clock, so that bit is still there, and fast clocks get twice the time."""
    size, speeds = BLOCK, SPEEDS
    def __init__(self, dev=None, line=None, hz=None, late=True):
        dev, line, hz = dev or DEV, READY if line is None else line, hz or self.speeds[-1]
        self.hz, self.late, self.bad, self.expect, self._mode = hz, late, [], 0, None
        self.gpio = None; self.spi = os.open(dev, os.O_RDWR | os.O_CLOEXEC); _open.add(self)
        try:
            chip = os.open(_header_chip(), os.O_RDWR | os.O_CLOEXEC)
            try:
                req = bytearray(592); struct.pack_into("<I", req, 0, line); req[256:267] = b"air-scanner"
                struct.pack_into("<Q", req, 288, _INPUT | _RISING | _FALLING | _PULL_DOWN); struct.pack_into("<II", req, 560, 1, 64)
                fcntl.ioctl(chip, _GET_LINE, req); self.gpio = struct.unpack_from("<i", req, 588)[0]
            finally: os.close(chip)
        except BaseException: self.close(); raise
        self.buf = ctypes.create_string_buffer(self.size)
        try: self.piece = min(self.size, int(open("/sys/module/spidev/parameters/bufsiz").read()))      # what the driver takes at once
        except (OSError, ValueError): self.piece = 4096

    def close(self):
        for fd in (self.spi, self.gpio):
            if fd is not None: os.close(fd)
        self.spi = self.gpio = None

    def start(self):
        """Before a command that uses the link: forget edges left over from the last one."""
        while select.select([self.gpio], [], [], 0)[0]: os.read(self.gpio, 48 * 64)
        self.expect = self.pending = 0; self.bad = []
        if self._mode != self.late: fcntl.ioctl(self.spi, _SPI_MODE, struct.pack("B", self.mode())); self._mode = self.late

    def mode(self): return int(self.late)

    def raw(self): return self.buf.raw

    def block(self, timeout):
        """The next block's payload, or None if none is ready in time. b"" for a damaged one."""
        if not self.pending:
            if not select.select([self.gpio], [], [], timeout)[0]: return None
            self.pending = len(os.read(self.gpio, 48 * 64)) // 48
        self.pending -= 1
        for at in range(0, self.size, self.piece):             # one after the other, with the board selected all along
            n = min(self.piece, self.size - at)
            fcntl.ioctl(self.spi, _SPI_MESSAGE, struct.pack("<QQIIHBBBBBB", 0, ctypes.addressof(self.buf) + at, n, int(self.hz), 0, 8, at + n < self.size, 0, 0, 0, 0))
        got = parse(self.raw())
        if got is None or got[0] != self.expect: self.bad.append(self.expect); self.expect += 1; return b""
        self.expect += 1
        return got[1]

    def damaged(self, blocks):
        """How many of a recording's `blocks` came damaged. The board lets go of the ready line at the end, which can look like one more."""
        return sum(q < blocks for q in self.bad)

    def slower(self):
        """One step down after errors. False: it was at the lowest speed already."""
        below = [h for h in self.speeds if h < self.hz]
        if below: self.hz = below[0]
        return bool(below)

    def __str__(self): return f"SPI {self.hz / 1e6:.0f} MHz"


class Snapshots(Link):
    """An original ESP32's captures, one block each. That chip works in SPI mode 1: the first bit appears with the first clock edge.
    late: take each bit half a clock later than usual, on the edge that brings the next one. The Pi's first bit is then nothing yet, and
    everything comes one bit late, which raw() undoes. The block ends in filler, so nothing is missing at its end."""
    size = 32 + 32768 + 8
    speeds = (20_000_000, 14_300_000, 12_500_000, 10_000_000, 8_400_000, 5_000_000, 2_500_000)       # Espressif names 10 MHz as the most

    def __init__(self, dev=None, line=None, hz=None, late=False):
        super().__init__(dev or DEV_ESP32, READY_ESP32 if line is None else line, hz, late)

    def mode(self): return 0 if self.late else 1

    def raw(self):
        b = self.buf.raw
        return (int.from_bytes(b, "big") << 1 & (1 << 8 * len(b)) - 1).to_bytes(len(b), "big") if self.late else b

    def capture(self, dev, samples, rate):
        """(I and Q as signed bytes, microseconds it took). A damaged block is asked for once more: the board still has it."""
        self.start(); _, n, crc, us = dev.cmd(f"CAPSPI {samples} {rate}").split()
        for again in (False, True):
            if again: self.start(); dev.cmd("CAPSPI?")         # nothing in between: any other command lets go of the capture
            b = self.block(0.6)
            if b is None: break
            if len(b) == 2 * int(n) and zlib.crc32(b) == int(crc, 16): return b, int(us)
        raise RuntimeError("the capture came damaged over SPI" if b is not None else "no capture came over SPI")


class Reader:
    """Fetch blocks on a thread of their own, so that the link keeps going while the ones before are taken apart."""
    def __init__(self, link):
        self.link, self.q, self.stop = link, queue.Queue(2048), threading.Event()
        self.t = threading.Thread(target=self._run, name="spi", daemon=True); self.t.start()

    def _run(self):
        while not self.stop.is_set():
            try: b = self.link.block(0.05)
            except Exception as e: b = e
            if b is None: continue
            while not self.stop.is_set():                 # full: the board's memory takes up the rest
                try: self.q.put(b, timeout=0.05); break
                except queue.Full: pass
            else: self.q.queue.append(b)
            if isinstance(b, Exception): return

    def get(self, timeout):
        """The next payload (b"" for a damaged block), or None if none came in time."""
        try: b = self.q.get(timeout=timeout) if timeout else self.q.get_nowait()
        except queue.Empty: return None
        if isinstance(b, Exception): raise b
        return b

    def close(self): self.stop.set(); self.t.join()


def test(dev, link, kib):
    """Time `kib` of known data through the link, on the board's command SPITEST. None: no block ever came."""
    import numpy as np
    link.start(); dev.s.write(f"SPITEST {kib} 1\n".encode())
    head = dev.s.readline().decode(errors="replace").strip()
    if not head.startswith("SPITEST "): raise RuntimeError(f"SPITEST: {head}")
    n = json.loads(head[8:])["ring"] // 4; ring = (np.arange(n, dtype=np.uint64) * 2654435761 & 0xFFFFFFFF).astype("<u4").tobytes(); ring += ring[:link.size]
    got = wrong = 0; t0 = time.monotonic()
    while got < kib * 1024:
        b = link.block(0.5)
        if b is None: dev.s.write(b"\n"); break
        at = got % (n * 4)
        if not b: wrong += 1; break
        if b != ring[at:at + len(b)]: wrong += 1
        got += len(b)
    dt = time.monotonic() - t0
    if wrong and got < kib * 1024: dev.s.write(b"\n")
    end = dev.s.readline().decode(errors="replace").strip()
    if not end.startswith("SPITESTEND "): raise RuntimeError(f"SPITEST: {end}")
    if not got and not wrong: return None
    end = json.loads(end[11:])
    return dict(hz=link.hz, late=link.late, mb_s=round(got / dt / 1e6, 2), wrong=wrong, ok=not wrong and got == kib * 1024 and not end["cut"], board=end)


def find(dev, say=None, kind=Link, path=None, sizes=(1024, 4096)):
    """The link to this board at the fastest clock that carries `sizes` KiB without an error, or None if it isn't wired."""
    if not os.path.exists(path or DEV): return None
    link = kind()
    try:
        first = test(dev, link, 64)                       # slowly: is this board on the other end at all?
        if first is None or not first["ok"]:
            if say and first: say(f"SPI is wired but not readable: {first}")
            link.close(); return None
        for link.hz in link.speeds:
            for link.late in (True, False):
                for kib in sizes:
                    r = test(dev, link, kib)
                    if not r or not r["ok"]: break
                if r and r["ok"]:
                    if say: say(f"{link}, {r['mb_s']} MB/s")
                    return link
        link.close(); return None
    except BaseException: link.close(); raise
