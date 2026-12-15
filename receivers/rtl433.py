"""Sensor, remote and meter decoding with rtl_433 (github.com/merbanan/rtl_433), for the ISM bands.

rtl_433 knows 250+ device protocols (weather stations, tyre-pressure sensors, doorbells, remotes, utility meters, ...).
The scanner worker pauses sweeping for a few seconds now and then (listen_s every listen_every_s), streams the
receiver's raw I/Q into `rtl_433 -r cu8:- -F json` and stores every decode in the `decodes` table. web.py then
marks the matching detections "decoded ✓" and lists the devices.

rtl_433 runs as a separate program (GPL-2.0; sudo apt install rtl-433), so nothing of it is linked in. Any receiver
that covers the band works, not only an RTL-SDR: the I/Q is converted to 8-bit unsigned (cu8) on the way in.
AIRSCAN_RTL433 points at another binary.
"""
import os, json, time, shutil, threading, subprocess, logging
import numpy as np

log = logging.getLogger("airscan.rtl433")

# band -> [(centre MHz, sample rate Hz)], taken in turn. rtl_433's defaults: 433.92 at 250 kHz; 868/915 want 1 MHz for
# FSK sensors. Itron ERT meters (SCM, SCM+, IDM) hop across 910-920 MHz, so 915 rotates over four 1 MHz windows there.
LISTEN = {"ism433": [(433.92, 250e3)], "ism868": [(868.3, 1.024e6)],
          "ism915": [(915.0, 1.024e6), (912.6, 1.024e6), (917.4, 1.024e6), (910.6, 1.024e6)],
          "ism315": [(315.0, 1.024e6)], "sec345": [(345.0, 1.024e6)]}
_turn = {}
STD = {"time", "model", "id", "channel", "mod", "freq", "freq1", "freq2", "rssi", "snr", "noise", "protocol"}


def binary():
    return os.environ.get("AIRSCAN_RTL433") or shutil.which("rtl_433")


def available():
    b = binary()
    return bool(b and os.access(b, os.X_OK))


def to_cu8(x, raw=None):
    """8-bit unsigned interleaved I/Q, as rtl_433 reads it."""
    if raw is not None and raw.dtype == np.uint8:     # already the dongle's own cu8 bytes
        return raw.tobytes()
    if raw is not None and raw.dtype != np.uint8 and np.abs(raw).max() <= 128:
        return np.clip(raw.astype(np.int16) + 128, 0, 255).astype(np.uint8).tobytes()
    a = np.empty(2 * len(x), np.float32); a[0::2] = x.real; a[1::2] = x.imag
    return np.clip(np.round(a + 127.5), 0, 255).astype(np.uint8).tobytes()


def _pick(rates, want):
    r = sorted(rates.items(), key=lambda kv: kv[1])
    return next(((k, v) for k, v in r if v >= want * 0.98), r[-1])


def decode_stream(chunks, fs, fc, timeout=15):
    """Feed I/Q chunks [(x, raw)] to rtl_433; returns its decodes (dicts, with ts and absolute freq in MHz)."""
    p = subprocess.Popen([binary(), "-r", "cu8:-", "-s", str(int(fs)), "-f", str(int(round(fc * 1e6))), "-F", "json",
                          "-M", "level", "-M", "protocol"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out = []

    def reader():
        for line in p.stdout:
            try: d = json.loads(line)
            except ValueError: continue
            d["ts"] = time.time(); out.append(d)
    t = threading.Thread(target=reader, daemon=True); t.start()
    try:
        for x, raw in chunks:
            p.stdin.write(to_cu8(x, raw))
    except BrokenPipeError:
        pass
    finally:
        try: p.stdin.close()
        except Exception: pass
        try: p.wait(timeout)
        except subprocess.TimeoutExpired: p.kill()
        t.join(5)
    for d in out:
        f = d.get("freq") or d.get("freq1")
        d["freq_mhz"] = float(f) if f else float(fc)
    return out


def listen(rx, band, seconds):
    """Tune `rx` to the band's rtl_433 frequency and decode for `seconds`."""
    opts = LISTEN[band]; i = _turn.get(band, 0); _turn[band] = i + 1
    fc_want, fs_want = opts[i % len(opts)]
    code, fs = _pick(rx.caps.rates, fs_want)
    fc = rx.tune(fc_want)
    return decode_stream(rx.stream(None, code, seconds), fs, fc)


def store(db, device, band, decodes, source="rtl_433"):
    db.execute("""CREATE TABLE IF NOT EXISTS decodes (ts REAL, device TEXT, band TEXT, source TEXT, freq REAL, model TEXT,
                  dev_id TEXT, rssi REAL, snr REAL, data TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS decodes_band_ts ON decodes(band, ts)")
    db.executemany("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)",
                   [(d["ts"], device, band, source, d["freq_mhz"], d.get("model"), str(d.get("id", d.get("channel", ""))),
                     d.get("rssi"), d.get("snr"), json.dumps({k: v for k, v in d.items() if k not in STD and k not in ("ts", "freq_mhz")}))
                    for d in decodes])
    db.commit()


listen.available = available


def register(api):
    for band in LISTEN:
        api.add_listener(band, "rtl_433", listen)
