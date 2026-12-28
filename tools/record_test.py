#!/usr/bin/env python3
"""Check an ESP32-C5's gap-free recorder on the board: record_test.py PORT [--out DIR] [--steps usb,gap,view,link,four,stream,wide,modem,memory,stress,spiself,spi,slow]

usb    the USB port's real speed, three ways of writing
gap    recordings with no squelch at 4, 8 and 10 MS/s: any lost sample is reported by the board and seen in the numbering
view   the recorder's spectrum against an ordinary CAP16 capture's
link   the 5.73 GHz speaker link at 8 MS/s with a squelch: burst spacing across a few seconds
four   4-bit samples: no squelch at 4 and 8 MS/s, the spectrum against CAP16, and the link
stream 4 MS/s, 4 bits, the first 580 us of every burst: 5 s, then 60 s
wide   20 MS/s with a squelch
modem  the other commands still work afterwards (SPEC, CAP16, SURVEY)
memory free memory after each of three surveys and recordings: it has to settle
stress 60 recordings of 0.3 s, 8 and 4 bits by turns: every one has to end properly (not a default step)
spiself the SPI side of the board reading itself back on unwired pins (D0, D1, D4): works without the wires
spi    the wired SPI link: every clock, then 16 MiB, then recordings that USB can't carry (docs/esp32-spi.md)
slow   2 and 1 MS/s (firmware with REC1M): the spectrum against CAP16, then everything for --seconds over SPI, and what the processor has left
Every step prints one JSON line. Nobody else may have the port open."""
import argparse, json, os, sys, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from espsdr import ESPSDR, rec_run, rec_join, spec_run

RATES = {1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}


def psd(x, n=256):
    """The quieter quarter of the time: bursts that only one of two recordings caught don't count."""
    x = x[:len(x) // n * n].reshape(-1, n) * np.hanning(n)
    return 10 * np.log10(np.fft.fftshift(np.percentile(np.abs(np.fft.fft(x, axis=1)) ** 2, 25, 0)) + 1e-9)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("port"); ap.add_argument("--out", default="/tmp/record_test")
    ap.add_argument("--steps", default="usb,gap,view,link,four,stream,wide,modem,memory"); ap.add_argument("--mhz", type=int, default=5731); ap.add_argument("--seconds", type=int, default=60)
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    d = ESPSDR(a.port)
    def say(step, **k): print(json.dumps(dict(step=step, **k)), flush=True)
    def rec(name, ms, rate, sq, save=False, bits=8, burst_us=0):
        h, fr, e = rec_run(d, ms, rate, sq, bits=bits, burst_us=burst_us)
        j = rec_join(fr)
        if save:
            np.savez_compressed(os.path.join(a.out, name + ".npz"), index=[i for i, _ in j], count=[len(x) for _, x in j], fs=h["hz"], mhz=h["mhz"],
                                iq=np.concatenate([np.stack([x.real, x.imag], 1).astype(np.int8) for _, x in j]) if j else np.zeros((0, 2), np.int8))
        k = {q: e[q] for q in ("status", "detail", "samples", "us", "kept", "lost", "unfinished", "frames", "late_max", "slice_max", "fifo_max",
                               "heap_ok", "stack", "bad_frames", "missing_frames", "wall_s", "bytes", "dma_retries", "kcycles", "bad_blocks", "spi_blocks", "spi_cut", "spi_starved") if q in e}
        say(name, msps=h["hz"] / 1e6, squelch=sq, floor=h["floor_dbfs"], dc=h["dc"], stretches=len(j), measured_msps=round(e["samples"] / max(e["us"], 1), 3),
            heard=round(1 - e["lost"] / max(e["samples"], 1), 4), **k)
        return h, j, e
    try:
        say("info", info=d.cmd("INFO"), caps=d.cmd("CAPS"), mem=d.cmd("MEM?"))
        d.cmd("GAIN MANUAL 65"); d.cmd("BANDWIDTH 11"); d.cmd(f"FREQ {a.mhz}")
        for step in a.steps.split(","):
            try:
                if step == "usb":
                    for mode in (0, 1, 2):
                        d.s.write(f"USBTEST 1024 {mode}\n".encode()); n = int(d.s.readline().split()[1]); t0 = time.time()
                        ref = bytes((j * 7 + (j >> 8)) & 255 for j in range(1024)); b = d.read_exact(n); t = time.time() - t0
                        say("usb", mode=mode, mb_s=round(n / t / 1e6, 3), intact=b == ref * (n // 1024), end=d.s.readline().decode().strip())
                elif step == "gap":
                    for rate in (5, 4, 3):
                        rec(f"gap{int(RATES[rate] / 1e6)}", 100, rate, 0)
                    h, j, e = rec("gap8_long", 500, 4, 0, True)
                elif step == "view":
                    x, us = d.cap16(16380, 4); h, j, e = rec("view", 20, 4, 0)
                    p, q = psd(x), psd(j[0][1]); say("view_vs_cap16", corr=round(float(np.corrcoef(p, q)[0, 1]), 3), level_diff_db=round(float(np.median(q - p)), 2))
                elif step == "link":
                    h, j, e = rec("link", 5000, 4, 6, True); fs = h["hz"]
                    b = [(i / fs * 1e3, len(x) / fs * 1e6, float(10 * np.log10(np.mean(np.abs(x) ** 2) + 1e-9))) for i, x in j]
                    long = [v for v in b if 60 < v[1] < 200]
                    say("link_bursts", n=len(b), linklike=len(long), first=[[round(q, 3) for q in v] for v in long[:16]])
                elif step == "four":
                    for rate in (5, 4): rec(f"four{int(RATES[rate] / 1e6)}", 100, rate, 0, bits=4)
                    rec("four8_long", 900, 4, 0, bits=4)
                    x, us = d.cap16(16380, 4); h, j, e = rec("four_view", 20, 4, 0, True, bits=4)
                    p, q = psd(x), psd(j[0][1]); say("four_vs_cap16", corr=round(float(np.corrcoef(p, q)[0, 1]), 3), level_diff_db=round(float(np.median(q - p)), 2))
                    rec("four_link", 5000, 4, 6, True, bits=4)
                elif step == "spiself":
                    d.s.write(b"SPITEST 512 3\n"); d.s.timeout = 60; say("spiself", start=d.s.readline().decode().strip(), end=d.s.readline().decode().strip()); d.s.timeout = 3
                elif step == "spi":
                    import spilink
                    link = spilink.Link()
                    for link.hz in spilink.SPEEDS:
                        for link.late in (True, False): say("spi_clock", **(spilink.test(d, link, 2048) or dict(hz=link.hz, wired=False)))
                    link.close(); d.spi = spilink.find(d)
                    if not d.spi: continue
                    say("spi_long", **spilink.test(d, d.spi, 16384))
                    rec("spi4_4bit", 10000, 5, 0, bits=4); rec("spi8_link", 10000, 4, 6); rec("spi4_8bit", 3000, 5, 0)
                    d.spi.close(); d.spi = None
                elif step == "slow":
                    import spilink
                    x, us = d.cap16(16380, 4)
                    for rate, bits, fs in ((6, 4, 2e6), (6, 8, 2e6), (7, 8, 1e6), (7, 4, 1e6)):
                        h, j, e = rec(f"slow{fs / 1e6:.0f}_{bits}bit", 100, rate, 0, bits=bits); n = 256; m = int(n * fs / 8e6)
                        q = psd(j[0][1], m) - 20 * np.log10(m); p = psd(x, n)[n // 2 - m // 2:][:m] - 20 * np.log10(n); k = slice(m // 5, m - m // 5)
                        say("slow_vs_cap16", msps=fs / 1e6, bits=bits, noise_diff_db=round(float(np.median((q - p)[k])), 2), worst_db=round(float(np.abs((q - p)[k] - np.median((q - p)[k])).max()), 2))
                    d.spi = spilink.find(d)
                    if not d.spi: say("slow", error="SPI isn't wired or doesn't work"); continue
                    say("slow_link", **spilink.test(d, d.spi, 16384))
                    for rate, bits, sq in ((6, 4, 0), (7, 8, 0), (6, 4, 6), (5, 4, 0)):
                        got = [0, None, 0]
                        def take(f):
                            if got[1] not in (None, f[0]) and not sq: got[2] += 1
                            got[0] += len(f[1]); got[1] = f[0] + len(f[1])
                        h, _, e = rec_run(d, a.seconds * 1000, rate, sq, on_frame=take, raw=True, bits=bits)
                        say("slow_long", msps=h["hz"] / 1e6, bits=bits, squelch=sq, fifo=h["fifo"], block=h["spi"], got=got[0], gaps=got[2], heard=round(1 - e["lost"] / max(e["samples"], 1), 5),
                            **{q: e[q] for q in ("status", "detail", "samples", "us", "kept", "lost", "unfinished", "late_max", "fifo_max", "kcycles", "bad_frames", "missing_frames", "bad_blocks", "spi_blocks", "spi_cut", "spi_starved", "bytes", "wall_s") if q in e})
                    d.spi.close(); d.spi = None
                elif step == "stream":
                    for name, ms in (("stream5", 5000), ("stream60", 60000)):
                        h, j, e = rec(name, ms, 5, 6, True, bits=4, burst_us=580); n = np.array([len(x) for _, x in j]) / h["hz"] * 1e6
                        say(name + "_lengths", kb_s=round(e["bytes"] / max(e["wall_s"], .1) / 1e3), kept_pct=round(100 * e["kept"] / e["samples"], 1), longest_us=round(float(n.max()), 1) if len(n) else None,
                            hist={int(k): int(v) for k, v in zip(*np.unique(np.round(n / 50) * 50, return_counts=True))})
                elif step == "wide":
                    d.cmd("BANDWIDTH 20"); rec("wide20", 3000, 2, 8); d.cmd("BANDWIDTH 11")
                elif step == "memory":
                    seen = []
                    for _ in range(3):
                        d.s.write(b"SURVEY 100 1,6,11,36,149\n"); t0 = time.time(); line = ""
                        while time.time() - t0 < 15 and not line.startswith(("SURVEYEND", "ERR")): line = d.s.readline().decode(errors="replace")
                        rec_run(d, 50, 4, 0); seen.append(json.loads(d.cmd("MEM?")[4:])["internal"])
                    say("memory", internal=seen)
                elif step == "stress":
                    ends = {}; retries = lost = 0; n = 0
                    for n in range(60):
                        _, fr, e = rec_run(d, 300, (4, 5)[n // 2 % 2], 6, bits=(8, 4)[n % 2]); ends[e["status"]] = ends.get(e["status"], 0) + 1
                        retries += e.get("dma_retries", 0); lost += e["lost"]
                    say("stress", runs=n + 1, ends=ends, dma_retries=retries, lost=lost)
                elif step == "modem":
                    _, _, fr, end = spec_run(d, 250, 0, 256); say("spec", frames=len(fr), end=end)
                    x, us = d.cap16(16380, 2); say("cap16", us=us, rms=round(float(np.sqrt(np.mean(np.abs(x) ** 2))), 2))
                    d.s.write(b"SURVEY 250 1,6,11,36,149\n"); t0 = time.time(); lines = []
                    while time.time() - t0 < 15 and not (lines and lines[-1].startswith(("SURVEYEND", "ERR"))): lines.append(d.s.readline().decode(errors="replace").strip())
                    say("survey", networks=sum(l.startswith("B ") for l in lines), end=lines[-1])
                    for c in ("GAIN MANUAL 65", "BANDWIDTH 11", f"FREQ {a.mhz}"): d.cmd(c)
                    rec("after_survey", 100, 4, 0); say("mem", mem=d.cmd("MEM?"))
            except Exception as e:
                say(step, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-400:])
                time.sleep(1); d.s.reset_input_buffer()
                try: d.sync()
                except Exception as e2: say(step, lost=str(e2)); break
    finally:
        d.close()


if __name__ == "__main__":
    main()
