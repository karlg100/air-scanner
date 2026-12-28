# Architecture

## Processes

```
 ESP32 (CH340) ─────┐                                   ┌─► scanner.py --rx sdr24 ─┐
 ESP32-C5 (USB) ────┼─ receivers/ plugins ─► rxd.py ─────┼─► scanner.py --rx sdr5  ─┤  each with a decoder
 RTL-SDR (USB) ─────┘   (esp_sdr, rtlsdr,  [airscan-rx]  └─► scanner.py --rx rtl0  ─┤  worker process (nice 10)
                         sim, plugins/*.py)  supervisor                              │
 Pi Bluetooth hci0 ──raw HCI──► ble_scan.py [airscan-ble] ───────────────────────────┤
                                                                                     ▼
                                                              SQLite  data/airscan.db  (WAL)
                                                                                     ▲
 browser ◄──HTTP :8080──► web.py [airscan-web] ──────────────────────────────────────┘
                              │  classify.py, iqanalyse/modem summaries, radio.sh (sudo)
 PiTFT /dev/fb1 ◄── tft.py [airscan-tft] ──HTTP──► web.py
```

- **Receivers are plugins.** `rxd.py` (the supervisor, service `airscan-rx`) asks every driver in `receivers/` what's
  plugged in, gives each working receiver an id, and keeps one `scanner.py` worker running per receiver. It also runs
  hardware jobs (identify, flash, reset, restart, USB power-cycle) queued in the `rx_cmd` table, polls the Pi's Wi-Fi
  link and prunes old data. See [plugins.md](plugins.md).
- **Scanners write; the web server mostly reads.** Settings go the other way through the `meta` table: the web page
  writes a key such as `rx_cfg:rtl0` and the worker picks it up on its next cycle. The same path carries band
  assignment, focus mode, receiver on/off and I/Q capture requests.
- **Decoding never blocks sweeping.** Raw captures, labelled CAPSNIFF runs and I/Q dwell analysis are submitted to a
  `ProcessPoolExecutor(max_workers=1)` running at nice 10. That worker writes its results to the database itself.
- **The touchscreen UI** is a client of the web API, like the browser.
- **Receive-only:**
  - the ESP32s run ESP-SDR (receive-only firmware); an RTL2832U has no transmitter at all;
  - the C5's Wi-Fi and 802.15.4 receivers are used in promiscuous mode, which sends no ACKs, probes or beacon requests;
  - the BLE scan is passive.

## Scanner worker cycle (`scanner.py`)

The worker knows nothing about the hardware; everything goes through the `Receiver` interface.

1. Check the receiver is enabled (`meta.rx_enabled`) and has work: assigned bands (`meta.band_assign`), a focus range,
   or an I/Q request. If not, close the device (so it can be flashed or used elsewhere) and idle.
2. Connect if needed: `driver.find(key)`, then `driver.open()`. Apply settings from `meta[rx_cfg:<id>]` (`sdr_cfg` /
   `sdr5_cfg` for the original two).
3. Run any queued **I/Q dwell** (`meta.iq_req`) for this receiver.
4. **Focus mode** (`meta.scan_cfg.mode == "focus"` and this receiver chosen for it): sweep only that range
   (`receiver.focus_plan`), then repeat.
5. **Sweep:**
   - 2.4 and 5 GHz every cycle; other bands every `extra_every` cycles, or every cycle if they're all this receiver has.
   - Each band's plan comes from `receiver.plan()`. The ESP-SDR plugin keeps its hand-tuned plans:
     - ESP32 2.4 GHz: LOs 2425 and 2450 MHz.
     - C5 2.4 GHz: 2415, 2445 and 2475 MHz.
     - C5 5 GHz: 19 LOs, 5170–5890 MHz in 40 MHz steps.
     Everything else uses `generic_plan`: overlapping tunings, with LOs kept off the band's expected signals.
   - Each LO gives a mean and a peak-hold spectrum (`receiver.spectrum()`: on-chip FFT for ESP-SDR, computed from I/Q
     for an RTL-SDR). Crystal spurs are patched and the tunings stitched onto the band's grid.
   - Stored in `sweeps` (2.4 GHz) or `band_sweeps` (other bands), with per-region `metrics`.
   - If the sweep shows an unknown signal that's due a capture, it's captured there and then ([unknown-signals.md](unknown-signals.md)).
6. **On-device extras** (`receiver.jobs()`): for the ESP32-C5 with the modem-layer firmware, a Wi-Fi survey every
   `survey_every_s`, an 802.15.4 survey every `zsurvey_every_s`, a short 2.4 GHz recording for Bluetooth and Zigbee every `near_every_s`, otherwise a labelled
   CAPSNIFF run every `label_every` cycles (which replaces that cycle's plain raw captures).
7. **Raw I/Q captures** for the decoders (`rawjobs.py`):
   - A slow link (the CH340 ESP32, ~1.5 s per capture) takes one every `raw_every` cycles; fast ones take `raw_every`
     per cycle.
   - Captures rotate round-robin across the assigned bands: BLE/Wi-Fi/802.15.4 at 2.4 GHz, busy channels first at 5 GHz,
     DECT, n41 slices, and burst inventory plus plugin decoders anywhere else.
   - Captures are skipped while the decoder has work pending.
8. **Listeners** (`receivers.LISTENERS`, e.g. rtl_433 on the ISM bands): `listen_s` seconds of continuous I/Q every
   `listen_every_s`, one assigned band per turn; decodes go to the `decodes` table.
9. At least `AIRSCAN_MIN_CYCLE_S` (2 s) per cycle, so a fast receiver doesn't flood the database.

**Recovery:**
- A worker whose device is present but silent for 6 reconnects in a row exits (code 3), and the supervisor starts a
  fresh one.
- A receiver that drops off USB for 60 s gets a USB power-cycle from the supervisor. Never while another receiver is
  working (the Pi 3's USB power is ganged), and at most 3 tries.

With **time shares** set for the receiver (`meta.time_shares`, `timeshare.py`), steps 5 to 8 don't run in a fixed order. Each pass runs one job, the one furthest behind its share: one band of the round of sweeps (extras
and raw captures follow the last one), one listener's turn, or one of the receiver's `tasks()`. Either way the worker writes its jobs to `meta["time_jobs:<id>"]` and the time each took to `rx_time`.

## File map

| File | Role |
| --- | --- |
| `rxd.py` | Receiver supervisor (above): discovery, receiver ids, one worker per receiver, hardware jobs, USB recovery, Pi Wi-Fi link, pruning. |
| `scanner.py` | Scanner worker (above): drives one receiver through the plugin interface. Also `open_db()` (the schema), focus sweeps and I/Q dwell. |
| `receivers/` | Plugins and their interface: `base.py` (Driver, Receiver, Caps, generic_plan), `esp_sdr.py`, `rtlsdr.py`, `sim.py`, `hostdsp.py` (spectra from I/Q, stitching, spur and DC patching), `usbutil.py`. See [plugins.md](plugins.md). |
| `receivers/rtl433.py` | The rtl_433 listener: streams I/Q as cu8 into `rtl_433 -F json`, stores the decodes. |
| `receivers/radio.py`, `rds.py` | Radio stations: records parts of the FM band, decodes RDS, runs nrsc5 for HD Radio. |
| `receivers/lightning.py` | The lightning listener: broadband impulses at 53 MHz, and which clusters of them are a flash ([lightning.md](lightning.md)). |
| `receivers/datarx.py`, `datamodes/` | Data signals the scanner decodes itself, one file per system: ACARS, AIS, APRS, LoRa, pagers, SAME alerts, weather balloons. |
| `receivers/fmlist.py` | US FM stations per channel from the FCC, to check call signs. |
| `spilink.py` | Recordings from an ESP32 over SPI ([esp32-spi.md](esp32-spi.md)). |
| `audio.py`, `media.py` | I/Q to sound (AM, FM, SSB), and what a signal at a frequency can be played or decoded as. |
| `follow.py`, `channels.py`, `walkies.py` | Follow mode, which stays on whichever channel talks; the police and fire channels near you; walkie-talkie channels and conversations. |
| `imaging.py`, `recorder.py`, `satpass.py` | Weather fax and SSTV pictures; the recording schedule and its presets; weather-satellite passes. |
| `apitokens.py` | Tokens for the MCP endpoint. |
| `mcp_server.py` | MCP server for AI assistants: tools over the web API; stdio, and Streamable HTTP at `/mcp` in web.py. See [mcp.md](mcp.md). |
| `netlabels.py` | Which networks are yours: groups BSSIDs into APs (vendor-neutral), works out ownership from the Pi's own link, applies your labels. |
| `rawjobs.py` | Raw-capture schedule per band and the analysis run in the decoder process (plus plugin decoders). |
| `espsdr.py` | (used by the esp_sdr plugin) ESP-SDR serial client: SYNC/INFO/CAPS, `cmd`, `cap16` (raw I/Q with CRC), `spec_run` (on-chip FFT, mirror-corrected). |
| `bands.py` | The single definition of bands (built in, and those plugins add), the receiver table (`load_receivers` from what the supervisor found), support, default assignment, plans and the focus-mode owner. |
| `modem.py` | Host side of the C5 modem layer: `survey`, `zsurvey`, `capsniff`; parsing; `label_bursts` (matches I/Q bursts to decoded frames); `z_networks` (802.15.4 PANs). |
| `timeshare.py` | How a receiver's time is divided: which job is next, the record of what each got, the shares set on the page |
| `air24.py`, `nearby.py` | Bluetooth and 802.15.4 from raw samples, and the one list of devices nearby made from that, the Bluetooth chip and the 802.15.4 radio ([decoded.md](decoded.md)). |
| `pictures.py` | What the Pictures page says besides the pictures: which kinds can be received here, and how each try ended. |
| `iqrec.py` | Recordings without gaps: joins the stretches of signal, finds the kinds of burst and their periods, hands samples of them to `iqanalyse.py`, writes the SigMF file. |
| `videostill.py` | One still picture from analog video: a quarter second of FM video with gaps, laid together by its line and field sync. |
| `iqanalyse.py` | "Capture I/Q" analysis: burst measurement, modulation features, guesses, decoders, spectrogram images, SigMF writer. |
| `soundlink.py` | A soundbar's wireless speaker link as sound, channel by channel ([soundbar-link.md](soundbar-link.md)) |
| `pskdemod.py` | DQPSK bursts in a capture: symbol rate, exact carrier and bits. `iqdemod.py` uses it. |
| `classify.py` | Spectral classifier for stored sweeps (2.4 GHz, 5 GHz, DECT, n41, focus). |
| `classifiers/` | One file per kind of signal, run by `classify.py`: spurs, combs, cell carriers, sparse networks, everything else. |
| `cars.py` | Cars by their tire sensors, and the log of when each was heard ([decoded.md](decoded.md#cars)). |
| `decoded.py` | Decoded data of every kind: how decoders store it and how the page, the API and MCP read it. See [decoded.md](decoded.md). |
| `digital/` | Digital voice, one file per system (P25, DMR): calls, who is talking, speech. See [digital-voice.md](digital-voice.md). |
| `unknowns.py` | Signals nothing could name: cases, automatic captures, decoding attempts, learned classifiers. See [unknown-signals.md](unknown-signals.md). |
| `rawiq.py` | OFDM presence check (cyclic prefix and STF) and the BLE advertising decoder. |
| `phy80211.py` | 802.11 decoder: OFDM L-SIG, HT-SIG, VHT-SIG-A, HE-SIG-A, legacy MAC; 802.11b DSSS. |
| `phy154.py` | IEEE 802.15.4 O-QPSK decoder and MAC parser. |
| `modes.py` | Mode S / ADS-B decoder for 1090 MHz: preamble search, bit decisions, parity, message fields, positions (CPR). |
| `aircraft.py` | Aircraft built up from those messages, with checks against false ones; tail number, country and airline from the address and callsign. |
| `receivers/adsb.py` | The aircraft listener, on a schedule of its own. |
| `uat.py`, `receivers/uat978.py` | The same for 978 MHz (UAT, US): decoder with Reed-Solomon repair, weather reports from ground stations, and its listener. |
| `ui/aircraft.js`, `ui/geo.json` | The aircraft map and its outlines (made by `scripts/build-geo.py`). |
| `phydect.py` | DECT decoder: S-field sync, A-field CRC, RFPI. |
| `burstclass.py` | Burst inventory for raw captures; LTE/NR numerology check. |
| `web.py` | HTTP server and JSON API, plus summaries and cross-checks: decoders, radio (Wi-Fi and 802.15.4), dBm calibration, hardware status and actions, I/Q requests. |
| `index.html`, `ui/` | The web page: the markup, one stylesheet and plain scripts that share one scope, loaded in the order `index.html` lists them. No build step, no external libraries. |
| `ui/core.js` | State and helpers: settings, polling, the time window, bands and channels, dialogs, which page shows. |
| `ui/charts.js` | Spectrum and waterfall. The waterfall is decoded once into an off-screen texture and drawn from it, so scrolling costs one image copy per frame. |
| `ui/onair.js` | The side panel. |
| `ui/decoded.js` | The Decoded page, and the same cards in the side panel. |
| `ui/bands.js`, `ui/antenna.js` | The band dialog with its frequency map, and the antenna dialog. `ui/antmodel.js` is the antenna estimate, the same as `antennas.py`. |
| `ui/hardware.js`, `ui/listen.js`, `ui/pages.js`, `ui/start.js` | Receivers and alerts; the player; Police & Fire, Media and Pictures; start-up, channel chips, keys and refresh times. |
| `ui/walkies.js`, `ui/time.js`, `ui/cars.js`, `ui/nearby.js` | The Walkies page, the Scan time dialog, and the Decoded page's views of cars and of devices nearby. |
| `screenctl.py` | The touchscreen's framebuffer and backlight, and when it last redrew. |
| `tft.py` | PiTFT UI: pygame drawn offscreen, written to `/dev/fb1` as RGB565, touch through evdev. |
| `ble_scan.py` | Passive BLE scanner over raw HCI (CAP_NET_RAW). Writes `ble_dev` and `ble_stats`. |
| `espflash.py` | (used by the esp_sdr plugin and `scripts/flash.py`) identification (esptool) and ESP-SDR flashing (chunked for native USB). |
| `radio.sh` | Quiet Pi radio: rfkill Wi-Fi and Bluetooth, with a transient systemd timer to turn them back on. |
| `backfill.py` | One-off: compute metrics for old sweeps after adding a tracked channel. |
| `ap_names.json` | Optional, legacy: BSSID bytes 2–5 → AP name, imported once into `net_labels`. Not committed. |
| `ap_radios.json` | Optional fallback of your APs' channels when there's no live survey. Not committed. |

## Database (`data/airscan.db`)

| Table | Written by | Contents |
| --- | --- | --- |
| `sweeps(ts, mean, max, ffts)` | scanner | 2.4 GHz spectra (float16 blobs on the band grid) |
| `band_sweeps(band, ts, mean, max)` | scanner | every other band's spectra, and focus |
| `metrics(ts, ch, floor, level, peak, …)` | scanner | Per-region floor, level and peak. Codes: 1–13 Wi-Fi; 1000+ch for 5 GHz; 101/102 DECT EU/US; 141 n41; 900 focus; 4433/4868/4915/5090 for the sub-GHz bands and ADS-B. |
| `rawcap(ts, kind, target, freq, result)` | decoder worker | Raw-capture decode results (JSON) |
| `modem_survey(ts, channel, dwell_ms, result, device)` | scanner | Wi-Fi survey per channel (BSSs, addresses, totals, noise floor) |
| `modem_zsurvey(ts, channel, result, device)` | scanner | 802.15.4 survey per channel (energy detect, frames) |
| `rx_time(rx, t0, job, secs, turns, gap)` | scanner | What a receiver's time went to, per job and 2 minutes, kept a day; `gap`: the longest wait before a turn |
| `modem_label(ts, channel, result, device)` | decoder worker | Labelled CAPSNIFF results |
| `pi_link(ts, state, freq, channel, …)` | supervisor | Changes in the Pi's own Wi-Fi link |
| `net_labels(kind, key, owner, name, updated)` | web | Your labels: kind `bssid` or `ssid`; owner `mine` / `neighbour` / NULL (automatic); a name |
| `tire_sensor`, `tire_visit`, `tire_listen` | scanner | Tire sensors, when each was heard, and how long the scanner listened; kept until deleted |
| `decodes(ts, device, band, source, freq, model, dev_id, rssi, snr, data)` | scanner | Devices a listener decoded (rtl_433: sensors, remotes, meters) with their readings |
| `unknown_signals`, `unknown_caps` | web, scanner, decoder worker | Unknown signals with their state and result; their captures and what each segment demodulated to |
| `learned_classifiers(id, name, rule, case_id, created)` | web | Classifiers added for unknown signals (JSON rules) |
| `rx_cmd(id, ts, target, action, args, state, result)` | web → supervisor | Hardware job queue: identify, flash, reset, restart, power_cycle, ignore, plugin actions |
| `events(id, ts, text, created, source)` | web | Event tags |
| `quiet(start, end)` | web | "Quiet Pi radio" periods |
| `ble_dev`, `ble_stats` | ble_scan | BLE devices and per-minute counts |
| `meta(key, value)` | all | Settings and state (below) |

Everything time-stamped is pruned after `AIRSCAN_KEEP_DAYS` days.

### `meta` keys

| Key | Meaning |
| --- | --- |
| `band_assign` | `{band: receiver}`. Default `{"wifi":"sdr24","dect":"sdr24","n41":"sdr24","wifi5":"sdr5"}`. |
| `rx_enabled` | `{receiver: false}` switches a receiver off |
| `rx:<id>` (`sdr`, `sdr5` for the original two) | Receiver status from its worker: state (ok / disconnected / error / idle / disabled), since, error, info, caps, status rows |
| `rx_cfg:<id>` (`sdr_cfg`, `sdr5_cfg`) | Receiver settings from the hardware panel (validated against the plugin's settings form) |
| `rx_ids` | `{driver:hardware-key: receiver id}` |
| `rx_caps` | `{receiver id: capabilities}` for the band table |
| `rx_inventory` | Everything the drivers found: state, settings form, actions, firmware, worker status |
| `rx_job` | Progress of the current hardware job |
| `rx_seen`, `rx_ignored` | Receivers already given their default bands; devices the user told the panel to ignore |
| `rxd` | Supervisor heartbeat, drivers and plugin load results |
| `gain`, `sdr5_gain` | Gain in use (the original two receivers; others report it in their status) |
| `scan_cfg` | `{"mode":"full"}` or `{"mode":"focus","lo":…,"hi":…}` |
| `focus_grid` | The frequency grid of the current focus sweep |
| `iq_req` | The current or last I/Q dwell request and its state (queued / capturing / analysing / done / failed) |
| `pi_link_now` | Current Pi Wi-Fi link |

## Environment variables

| Variable | Default | Used by |
| --- | --- | --- |
| `AIRSCAN_DRIVERS` | all | supervisor, web: only these driver plugins (e.g. `esp_sdr,rtlsdr`) |
| `AIRSCAN_PLUGIN_DIR` | `./plugins` | drop-in plugin files |
| `AIRSCAN_DISCOVER_S`, `AIRSCAN_AUTO_ASSIGN` | 3, 1 | supervisor: discovery interval; give new receivers the bands nobody sweeps |
| `AIRSCAN_ESP_PORTS` | `/dev/ttyUSB0` | esp_sdr: USB-serial ports to probe for ESP-SDR without being asked (native USB is always probed) |
| `AIRSCAN_LIBRTLSDR` | found by ctypes | rtlsdr: path to librtlsdr |
| `AIRSCAN_SIM` | 0 | sim: number of simulated receivers |
| `AIRSCAN_DEVICE` | `sdr24` | scanner without the supervisor (old units): which ESP-SDR receiver to find |
| `AIRSCAN_EXTRA_DWELL_MS`, `AIRSCAN_MIN_CYCLE_S` | 300, 2 | dwell on extra bands (on-chip FFT receivers); shortest cycle |
| `AIRSCAN_RAW_GAIN_DROP` | 18 | gain reduction on every other raw capture |
| `AIRSCAN_SYSFS`, `AIRSCAN_DEVDIR` | `/sys`, `/dev` | where drivers look for USB devices (tests point these at a fake tree) |
| `AIRSCAN_USB_HUB`, `AIRSCAN_USB_PORTS` | `1-1`, `2-5` | uhubctl target for USB power-cycling |
| `AIRSCAN_DB`, `AIRSCAN_DATA`, `AIRSCAN_KEEP_DAYS` | `~/air-scanner/data/…`, 14 | storage |
| `AIRSCAN_HTTP_PORT` | 8080 | web |
| `AIRSCAN_FW_DIR` | `./firmware` | espflash |
| `AIRSCAN_API`, `AIRSCAN_FB`, `AIRSCAN_TFT_OUT`, `AIRSCAN_TFT_WAIT` | `http://127.0.0.1:8080`, fb1, –, 3 | tft. `AIRSCAN_TFT_OUT=png:/tmp/f` renders PNGs without hardware. |
| `AIRSCAN_HCI` | 0 | ble_scan |
| `AIRSCAN_HOSTS` | – | web: extra host names the page may be opened under, comma-separated |
| `AIRSCAN_RADIO_REGION` | from the location | radio: `us` or `eu` FM band and channels |
| `AIRSCAN_AUDIO_DEVICE`, `AIRSCAN_AUDIO_PORT` | headphone jack, 8091 | playing on the Pi; the local port sound goes to the web server on |
| `AIRSCAN_RTL433`, `AIRSCAN_NRSC5`, `AIRSCAN_SATDUMP` | found on the PATH | other programs to use |
| `AIRSCAN_METEOR_RATE`, `AIRSCAN_METEOR_PIPELINE`, `AIRSCAN_SATDUMP_MAX` | 250000, `meteor_m2-x_lrpt`, 8 | satellite recordings: sample rate, SatDump pipeline, most pictures kept per pass |
| `AIRSCAN_IMAGES_KEEP_DAYS`, `AIRSCAN_BASEBAND_KEEP` | 90, 3 | how long pictures and how many raw recordings are kept |
| `AIRSCAN_SPI`, `AIRSCAN_SPI_READY` | `/dev/spidev1.0`, 26 | SPI device and GPIO of the board's ready line |
| `AIRSCAN_CHANNELS_URL`, `AIRSCAN_FMLIST_URL` | this project's `data` branch | where the US channel and FM station lists come from |
| `AIRSCAN_TFT_BL_GPIO`, `AIRSCAN_REDRAWS`, `AIRSCAN_SYSFS_ROOT` | 18, `/dev/shm/airscan-redraws`, – | touchscreen: backlight pin, redraw times, fake tree for tests |

## Levels and frequency grid

- **Grid:** each band has its own grid from its `f_lo`: `STEP = 0.3125 MHz` (80 MS/s / 256 bins) for the ESP-SDR
  bands, 5–25 kHz for the sub-GHz bands. Receivers with a host FFT pick a matching FFT size.
- **Levels:** relative dB at a fixed manual gain (`10·log10` of FFT power, in 8-bit sample units). Comparable over time,
  not between receivers.
- **Approximate dBm:** for bands swept by a receiver with its own Wi-Fi modem (the C5), `web.dbm_cal()` derives an offset from the C5 modem's noise floor.
  - It refreshes every 10 min from the last 30 min.
  - It's exposed as `bands[b].dbm_offset` in `/api/meta`.
  - The page then shows **dBm≈** per 0.31 MHz bin.
  - See [identification.md](identification.md#dbm-calibration).
