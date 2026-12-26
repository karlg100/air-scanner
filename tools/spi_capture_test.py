"""Check an original ESP32's SPI wires: spi_capture_test.py PORT (docs/esp32-spi.md). Needs a firmware whose CAPS lists CAPSPI, and the
port to itself: switch that receiver off in the scanner first."""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import espsdr, spilink

d = espsdr.ESPSDR(sys.argv[1], baud=230400, run_baud=None)
try:
    if "CAPSPI" not in d.cmd("CAPS").split(): sys.exit("this board's firmware has no CAPSPI")
    link = spilink.Snapshots()
    for link.hz in link.speeds:
        for link.late in (False, True): print(link, "late" if link.late else "    ", spilink.test(d, link, 1024) or "nothing came: not wired?", flush=True)
    link.close()
    d.spi = spilink.find(d, print, spilink.Snapshots, spilink.DEV_ESP32, (256, 1024))
    d.cmd("FREQ 2441"); link = d.spi
    for way in ("SPI", "serial port") if link else ("serial port",):
        d.spi = link if way == "SPI" else None; n = 50 if d.spi else 5; bad = 0; t = time.time()
        for _ in range(n):
            try: d.cap16(16380, 0)
            except Exception as e: bad += 1; print(" ", e); d.sync()
        print(f"{way}: {n} captures, {bad} failed, {(time.time() - t) / n * 1000:.0f} ms each", flush=True)
    if link: link.close()
    d.spi = None
finally: d.close()
