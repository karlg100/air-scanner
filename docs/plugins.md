# Receiver plugins

Every piece of receiving hardware is managed by a **driver plugin**. The plugin finds the device, identifies it, manages
its firmware, resets it, and opens it as a **receiver**. The rest of the scanner (the supervisor, the scanner worker,
the classifier, the web page) works with any receiver through one interface.

Plugins can also add **bands**, **band classifiers**, **raw-capture decoders** and **capture schedules**. So supporting
new hardware, or new signals, never means editing the scanner itself.

| Built-in plugin | Hardware | Firmware | Spectrum |
| --- | --- | --- | --- |
| `esp_sdr` (`receivers/esp_sdr.py`) | ESP32 boards running ESP-SDR: classic ESP32 on a CH340/CP210x/FTDI bridge, ESP32-C5/C3/C6/S3 on native USB | managed: identify, flash, verify (`firmware/<chip>/`) | on-chip FFT |
| `rtlsdr` (`receivers/rtlsdr.py`) | RTL2832U dongles (Nooelec NESDR, RTL-SDR Blog V3/V4, generic) through librtlsdr | none (driver only) | computed on the Pi from I/Q |
| `sim` (`receivers/sim.py`) | a simulated receiver, for development; idle unless `AIRSCAN_SIM=1` | none | computed from synthetic I/Q |

## How it fits together

```
 receivers/ plugins ──discover()──► rxd.py (airscan-rx, the supervisor)
   esp_sdr, rtlsdr, sim, plugins/*.py      │  gives each receiver an id (sdr24, sdr5, rtl0, ...)
                                           │  starts one scanner worker per receiver, restarts it if it exits
                                           │  runs hardware jobs: identify / flash / reset / restart / USB power-cycle
                                           ▼
                      scanner.py --rx rtl0 --driver rtlsdr --key sn00000001
                           │  driver.open() -> Receiver: plan(), spectrum(), capture_iq(), jobs()
                           ▼
                      SQLite (sweeps, band_sweeps, metrics, rawcap, ...)  ◄── web.py / tft.py
```

- **Plug and play:** the supervisor asks every driver what's plugged in every few seconds (`AIRSCAN_DISCOVER_S`, default 3).
  - A device in the `ready` state becomes a receiver. Its id is fixed by its hardware key (MAC address, USB serial), so it
    keeps its id, settings and history across replugs.
  - A receiver seen for the first time gets every band it hears completely that nobody else sweeps
    (`AIRSCAN_AUTO_ASSIGN=0` turns that off).
- **Independent:** each receiver has its own worker process. One that hangs or crashes is restarted alone. A worker that
  can't reach its device after 6 tries exits on purpose (exit code 3) and gets a fresh start.
- **Hardware jobs** (identify, flash, reset, plugin actions) run in the supervisor. It stops that receiver's worker first
  and starts it again afterwards; the other receivers keep scanning. The web page and touchscreen queue jobs in the
  `rx_cmd` table and follow progress in `meta.rx_job`.
- **Status** goes to `meta[rx:<id>]` (`sdr` and `sdr5` for the two original receivers). Settings live in
  `meta[rx_cfg:<id>]` (`sdr_cfg`, `sdr5_cfg`). The supervisor publishes everything it found in `meta.rx_inventory`, and
  each receiver's capabilities in `meta.rx_caps`, which `bands.load_receivers()` reads to decide who can hear what.

## The interface

All of it is in `receivers/base.py`. A driver subclasses `Driver`, and its opened devices subclass `Receiver`. Override
what applies; the defaults say "not supported".

### Driver: the hardware family

| Method | Called by | Does |
| --- | --- | --- |
| `discover(owned)` | supervisor, every few seconds | Devices present now, as `Candidate`s. Must be quick, and must not open devices in `owned` (addresses or keys a worker holds). |
| `find(key)` | worker, reconnecting | One device by hardware key, without disturbing others |
| `identify(cand, job)` | supervisor job | Talk to the device to find out exactly what it is (may take seconds) |
| `legacy_id(cand)` | supervisor | A fixed receiver id, if the device should keep one (ESP-SDR: `sdr24`, `sdr5`) |
| `caps_hint(cand)` | supervisor | `Caps` before the device is opened, so bands can be assigned right away |
| `firmware(cand)` | supervisor | `{managed, installed, available, update}` for the hardware card |
| `flash(cand, job)` | supervisor job | Install firmware |
| `reset(cand, job, hard)` | supervisor job | Soft reset (the device's own reset), or `hard=True` for a USB-level reset |
| `actions(cand, running)` | supervisor | Extra hardware-card buttons: `[dict(id, label, confirm=None)]` |
| `action(cand, act, job, args)` | supervisor job | Run one of those |
| `settings(cand)` | supervisor, worker | Settings form: `[dict(key, label, type="number"\|"toggle", default, min, max, step, help)]` |
| `open(cand, settings)` | worker | Open the device: returns a `Receiver` |

A `Candidate` carries `driver`, `key` (stable identity), `address` (how to reach it now), `label`, `profile` (the exact
model), `state` (`ready`, `needs_firmware`, `unidentified`, `busy`, `error` or `unsupported`), and the `summary` and
`details` rows the hardware card shows. Only `ready` devices get a worker. The others show up as cards with the driver's
actions, for example **Identify** and **Flash** on a new ESP32.

`Job` is how slow operations report progress: `job.update(pct=…, msg=…)` and `job.log(line)` appear live on the
hardware card and the touchscreen.

### Receiver: one opened device

| Member | Does |
| --- | --- |
| `caps` | A `Caps`: frequency `ranges`, raw-capture `rates` (code → Hz), `bw_max` (usable span per tuning), `gain`, `spectrum` (`onboard` or `host`), `max_iq`, `iq_seconds` (how long a capture takes), `xtal` (its own spurs), `features` (e.g. `wifi_survey`), `chip` |
| `info` | Firmware / driver version line |
| `configure(settings)` | Apply settings from the hardware panel; return notes (logged as events, e.g. a gain change) |
| `tune(mhz)`, `set_gain(g)`, `set_bandwidth(mhz)` | Basic control (`tune` returns the frequency it actually tuned) |
| `spectrum(fc, ms, bw, rate, bins, dc_khz, res)` | Mean and peak-hold spectrum around `fc` for `ms`: `(axis_mhz, mean_db, max_db, n_ffts)`, with the LO's DC spike interpolated over. Host-FFT receivers can use `hostdsp.spectrum_from_iq()`. |
| `capture_iq(fc, rate, n, bw)` | One raw capture: `(complex64 samples, fs_hz, raw_int16 or None)`. `fc=None` means stay tuned. |
| `plan(band_key, band)` | How to sweep a band: `dict(los, bw, join, split, spurs, cover)`. The default (`generic_plan`) tiles the band with overlapping tunings and keeps LOs off the band's expected signals. |
| `iq_plan(lo, hi)` | LO, rate and filter for a **Capture I/Q** selection |
| `focus_plan(lo, hi)` | Fine-resolution sweep of a focus range |
| `jobs()` | On-device extras run between sweeps: `[fn(ctx) -> (tag, replaces_raw) or None]` |
| `tasks(bands)` | Those extras that can have a share of the receiver's time: `[dict(id, title, about, run, turn_s, every_s, ready)]`. While `ctx.scheduled` is set, `jobs()` leaves them out |
| `stream(fc, rate, seconds, chunk)` | Continuous I/Q for listeners: yields `(samples, raw_int16 or None)`. The default strings captures together; override it if the device can stream (the RTL-SDR plugin does). |
| `record(rate, seconds, squelch_db, keep_going, max_samples, bits, burst_us, on_frame)` | Optional, with `"gapfree"` in `caps.features`: a recording without gaps that leaves the silence out, for **Record without gaps** (`iqrec.py`). `bits=4` and `burst_us` only with `"gapfree4"` |
| `status()` | Extra `[label, value]` rows for the hardware card |
| `close()` | Let go of the device |

Raise `DeviceGone` when the device has disappeared and `NotAnswering` when it is there but silent. The worker waits for
a gone device to come back, and retries a silent one before exiting for a restart.

### On-hardware classification

Some receivers can classify signals themselves. The ESP32-C5's own Wi-Fi and 802.15.4 radios, for example, decode
beacons and frames. A receiver exposes that through `jobs()`. Each job gets a `ctx`:

| `ctx` member | What it is |
| --- | --- |
| `db` | the SQLite connection |
| `device` | the receiver id |
| `bands` | the bands assigned to this receiver |
| `settings` | its settings |
| `submit(fn, *args)` / `pending()` | the low-priority decoder process: `submit` returns False when it's busy |
| `db_path` | for work done in the decoder process |
| `log` | the logger |

A job writes its results to the database and returns `(tag, replaces_raw)`. The ESP-SDR plugin's modem jobs write
`modem_survey`, `modem_zsurvey` and `modem_label`. `web.py` reads those to mark detections **radio ✓** and to calibrate
dBm, for any receiver whose `caps.features` includes `wifi_survey`.

## Writing a plugin

Put a file in `plugins/` (next to the app, or `AIRSCAN_PLUGIN_DIR`). Then restart: `sudo systemctl restart airscan-rx
airscan-web`. A plugin either lists `DRIVERS = [MyDriver]`, or defines `register(api)`:

```python
# plugins/hackrf.py — an example skeleton for an I/Q-only receiver
from receivers.base import Driver, Receiver, Caps, Candidate, DeviceGone
from receivers import hostdsp, usbutil

class HackRF(Driver):
    name, title, id_prefix = "hackrf", "HackRF One", "hackrf"

    def discover(self, owned=()):
        out = []
        for d, info in usbutil.usb_devices({"1d50:6089"}):
            key = info["serial"] or info["path"]
            out.append(Candidate(driver=self.name, key=key, address=f"hackrf:{key}", label="HackRF One",
                                 state="ready", usb="1d50:6089", profile="hackrf", details=[["Serial", key]]))
        return out

    def caps_hint(self, cand):
        return Caps(ranges=[(1, 6000)], rates={10: 10e6, 20: 20e6}, bw_max=16, spectrum="host", chip="HackRF One")

    def settings(self, cand):
        return [dict(key="gain", label="VGA gain (dB)", type="number", default=20, min=0, max=62),
                dict(key="dwell_ms", label="Dwell per tuning (ms)", type="number", default=50, min=10, max=1000)]

    def open(self, cand, settings):
        return HackRFReceiver(cand, settings)

class HackRFReceiver(Receiver):
    def __init__(self, cand, settings):
        super().__init__()
        self.caps = HackRF().caps_hint(cand); self.info = "libhackrf"
        ...                                            # open the device
    def tune(self, mhz): ...
    def set_gain(self, g): ...
    def capture_iq(self, fc, rate, n=None, bw=None): ...   # return samples, fs, None
    def spectrum(self, fc, ms, bw=None, rate=None, bins=None, dc_khz=None, res=None):
        chunks = [self.capture_iq(fc, 20, 262144)[0]]
        return hostdsp.spectrum_from_iq(chunks, 20e6, fc, bins or 1024, dc_khz)

DRIVERS = [HackRF]
```

Other things a plugin can add, through `register(api)`:

```python
def register(api):
    # a band: shows up in the hardware panel's band pills, gets a page panel, a classifier pass and noise-floor trends
    api.add_band("pager", label="Pagers (POCSAG)", f_lo=929.0, f_hi=932.0, step=0.0125,
                 regions={7929: ("Pagers", 929.0, 932.0)},          # metrics codes: unique integers
                 known=[(929.6, 929.7, "POCSAG pager", "")])         # labels for the generic classifier
    # a classifier for a band: fn(mean_db, max_db, freq, ts) -> [dict(label, lo, hi, confidence, evidence)]
    api.add_classifier("pager", my_classifier)
    # a decoder for raw captures: by job kind ("wifi", "ble", "band", ...) or by band key for "band" captures
    api.add_decoder("pager", lambda x, fs, fc, raw: {"pocsag": decode(x, fs)})
    # where to take raw captures in a band: fn(state) -> (kind, target, fc_mhz, min_rate_hz)
    api.add_raw_jobs("pager", lambda st: ("band", "pager", 929.65, 1e6))
```

### Listeners

A **listener** decodes from continuous I/Q for a few seconds at a time. The worker pauses sweeping for it: `listen_s`
seconds every `listen_every_s`, one assigned band per turn. It calls `fn(rx, band, seconds)`; the function tunes with
`rx.tune()`, reads `rx.stream(fc, rate, seconds)` (gap-free on an RTL-SDR, strung-together captures elsewhere) and
returns decodes as dicts with `model`, `id`, `freq_mhz`, `ts` and any readings. They're stored in the `decodes` table,
and `web.py` marks the matching detections **decoded ✓**. Give the function an `available()` attribute if it depends
on an external program or on the time of day, and `every_s` if one turn in so many seconds is enough. `rx.home` is
the scanner's position, (lat, lon), or None if nobody set it. Aircraft, stations and
other things that aren't sensors are returned with a `kind`, as described in [decoded.md](decoded.md); the page then shows them
without any change to it.

Optional attributes of the function:

| Attribute | Effect |
| --- | --- |
| `fn.schedule = ("air_s", "air_every_s")` | Its own clock instead of a turn in the shared rotation. Names two receiver settings: seconds per turn, and seconds between turns. 0 or missing turns it off. Checked between bands; it gives way to anyone who wants the receiver. |
| `fn.title`, `fn.about` | What it is called and what it brings in, for the Scan time dialog; `fn.titles = {band: (title, about)}` where one function serves several bands |
| `fn.every(db, usual)` | Seconds until the next turn, in place of the second setting: lightning listens more often during a storm. |
| `fn.store(db, device, band, decodes, source)` | Keeps the decodes itself, in place of the usual rows in `decodes`. |
| `fn.gain = "own"` | It sets the gain itself. Otherwise the receiver's `listen_gain` is used. The sweep gain is restored either way. |
| `fn.decode(recording, state)` | `fn(rx, band, seconds, state)` then only records and returns something picklable (or None), and `decode` makes the decodes in the decoder process. Each half keeps its own `state`, a JSON dict, between turns; `fn` can read decode's in `state["decoded"]`. |

`receivers/radio.py` uses all three: it records 2 MHz of the FM band for 12 s, and the decoder process then reads the RDS
(`rds.py`) and HD Radio (`nrsc5`, a separate GPL-3 program) of every station in it. `POST /api/listen/now {"band": "fm"}` runs a
band's scheduled listeners turn after turn, at once.

The built-in ones are `receivers/datarx.py` (the scanner's own decoders in `datamodes/`: APRS, weather balloons, pagers, AIS; see
[identification.md](identification.md#data-signals)) and `receivers/rtl433.py`: it pipes the I/Q as cu8 into `rtl_433 -r cu8:- -F json` for the 433, 868
and 915 MHz bands. rtl_433 is GPL-2.0 and runs as a separate process, so nothing of it is linked in.

Aircraft on 1090 and 978 MHz have two more: `receivers/adsb.py` and `uat978.py` decode them themselves (`modes.py`, `uat.py`, `aircraft.py`), with no
external program. They have schedules of their own: `listen.schedule = ("air_s", "air_every_s")` names the settings for how
long and how often, so they don't wait for a turn among the sensor bands.

Installed Python packages can register the same way, through an `airscan.plugins` entry point that names a
`register(api)` function. `AIRSCAN_DRIVERS=esp_sdr,rtlsdr` limits which drivers run. `meta.rxd.plugins` lists what
loaded and any load errors, and the supervisor logs them too.

## Testing without hardware

- **The simulated receiver:** `AIRSCAN_SIM=1 python3 rxd.py` runs everything against it (see
  [development.md](development.md#running-without-hardware)).
- **ESP-SDR:** `tests/esp_emulator.py` is an emulated board on a pseudo-terminal, speaking the firmware's serial
  protocol.
- **RTL-SDR:** `tests/fake_librtlsdr.c` is a fake librtlsdr with the same C API.
- **End to end:** `tests/test_supervisor.py` runs the supervisor against two emulated ESP-SDR boards and a fake RTL-SDR.
- **Your own plugin:** write the same kind of test: a fake device under `AIRSCAN_SYSFS` / `AIRSCAN_DEVDIR`, or a fake
  library.
