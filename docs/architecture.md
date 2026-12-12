# Architecture

## Processes

```
 ESP32 (CH340, /dev/ttyUSB0) ──serial──► scanner.py  [airscan-capture,  AIRSCAN_DEVICE=sdr24] ─┐
 ESP32-C5 (native USB, ttyACM*) ──USB──► scanner.py  [airscan-capture5, AIRSCAN_DEVICE=sdr5 ] ─┤   each with a
                                              │  decoder worker process (nice 10)              │   decode pool
 Pi Bluetooth hci0 ──raw HCI──► ble_scan.py [airscan-ble, root] ───────────────────────────────┤
                                                                                                ▼
                                                                         SQLite  data/airscan.db  (WAL)
                                                                                                ▲
 browser ◄──HTTP :8080──► web.py [airscan-web] ─────────────────────────────────────────────────┘
                              │  classify.py, iqanalyse/modem summaries, espflash.py (flashing), radio.sh (sudo)
 PiTFT /dev/fb1 ◄── tft.py [airscan-tft] ──HTTP──► web.py
```

- **Scanners write; the web server mostly reads.** Settings go the other way through the `meta` table: the web page
  writes a key such as `sdr5_cfg` and the scanner picks it up on its next cycle. The same path carries band
  assignment, focus mode, receiver on/off and I/Q capture requests.
- **Decoding never blocks sweeping.** Raw captures, labelled CAPSNIFF runs and I/Q dwell analysis are submitted to a
  `ProcessPoolExecutor(max_workers=1)` running at nice 10. That worker writes its results to the database itself.
- **The touchscreen UI** is a client of the web API, like the browser.
- **Receive-only:**
  - the ESP32s run ESP-SDR (receive-only firmware);
  - the C5's Wi-Fi and 802.15.4 receivers are used in promiscuous mode, which sends no ACKs, probes or beacon requests;
  - the BLE scan is passive.

## Scanner cycle (`scanner.py`)

1. Check the receiver is enabled (`meta.rx_enabled`) and has bands assigned (`meta.band_assign`). If it has neither,
   idle and release the port.
2. Connect if needed. `espsdr.ESPSDR` handles SYNC, INFO and CAPS. For native USB it opens the port with DTR/RTS asserted.
   Apply settings from `meta.<sdr|sdr5>_cfg`.
3. Run any queued **I/Q dwell** (`meta.iq_req`) for this receiver.
4. **Focus mode** (`meta.scan_cfg.mode == "focus"`): sweep only that range, then repeat.
5. **Sweep:**
   - 2.4 and 5 GHz every cycle; DECT and n41 every `extra_every` cycles.
   - Plans come from `bands.plan()`:
     - ESP32 2.4 GHz: LOs 2425 and 2450 MHz.
     - C5 2.4 GHz: 2415, 2445 and 2475 MHz.
     - C5 5 GHz: 19 LOs, 5170–5890 MHz in 40 MHz steps.
   - Each LO runs an on-chip mean SPEC and a peak-hold SPEC, mirror-corrected and stitched onto the 0.3125 MHz grid.
   - Stored in `sweeps` (2.4 GHz) or `band_sweeps` (other bands), with per-channel `metrics`.
6. **Modem layer** (C5 firmware with `SURVEY`/`CAPSNIFF`/`ZSURVEY` in CAPS):
   - Wi-Fi survey every `survey_every_s`.
   - 802.15.4 survey every `zsurvey_every_s` while 2.4 GHz is assigned to the C5.
   - Otherwise a labelled CAPSNIFF run every `label_every` cycles.
7. **Raw I/Q captures** for the decoders:
   - The ESP32 rotates through `RAW_JOBS`.
   - The C5 takes `raw_every` captures per cycle: busy 5 GHz channels first, plus 2.4 GHz and n41 jobs.
   - Captures are skipped while the decoder has work pending.
8. **Housekeeping:** Pi Wi-Fi link polling (every 10 s), pruning beyond `AIRSCAN_KEEP_DAYS`, and receiver recovery.
   - Recovery means a USB power-cycle after 60 s gone.
   - It never runs while another receiver is working (the Pi 3's USB power is ganged), and it stops after 3 tries.

## File map

| File | Role |
| --- | --- |
| `scanner.py` | Capture service (above). Also run-time helpers: `run_survey`, `run_zsurvey`, `run_label`, `run_iq`, `raw_job_run`, `analyse_capture`. |
| `espsdr.py` | ESP-SDR serial client: SYNC/INFO/CAPS, `cmd`, `cap16` (raw I/Q with CRC), `spec_run` (on-chip FFT, mirror-corrected). |
| `bands.py` | The single definition of bands, receivers (tuning ranges, filter, crystal, rate codes), default assignment and sweep plans. |
| `modem.py` | Host side of the C5 modem layer: `survey`, `zsurvey`, `capsniff`; parsing; `label_bursts` (matches I/Q bursts to decoded frames); `z_networks` (802.15.4 PANs). |
| `iqanalyse.py` | "Capture I/Q" analysis: burst measurement, modulation features, guesses, decoders, spectrogram images, SigMF writer. |
| `classify.py` | Spectral classifier for stored sweeps (2.4 GHz, 5 GHz, DECT, n41, focus). |
| `rawiq.py` | OFDM presence check (cyclic prefix and STF) and the BLE advertising decoder. |
| `phy80211.py` | 802.11 decoder: OFDM L-SIG, HT-SIG, VHT-SIG-A, HE-SIG-A, legacy MAC; 802.11b DSSS. |
| `phy154.py` | IEEE 802.15.4 O-QPSK decoder and MAC parser. |
| `phydect.py` | DECT decoder: S-field sync, A-field CRC, RFPI. |
| `burstclass.py` | Burst inventory for raw captures; LTE/NR numerology check. |
| `web.py` | HTTP server and JSON API, plus summaries and cross-checks: decoders, radio (Wi-Fi and 802.15.4), dBm calibration, hardware status and actions, I/Q requests. |
| `index.html` | The whole web UI (one file, no build step, no external libraries). |
| `tft.py` | PiTFT UI: pygame drawn offscreen, written to `/dev/fb1` as RGB565, touch through evdev. |
| `ble_scan.py` | Passive BLE scanner over raw HCI (root). Writes `ble_dev` and `ble_stats`. |
| `espflash.py` | New-board detection, identification (esptool) and ESP-SDR flashing (chunked for native USB). |
| `radio.sh` | Quiet Pi radio: rfkill Wi-Fi and Bluetooth, with a transient systemd timer to turn them back on. |
| `backfill.py` | One-off: compute metrics for old sweeps after adding a tracked channel. |
| `ap_names.json` | Your AP names by BSSID (fuzzy-matched across per-SSID BSSIDs). Site-specific: created from `ap_names.example.json`, not committed. |
| `ap_radios.json` | Fallback snapshot of your APs' channels; live surveys take precedence. Created from `ap_radios.example.json`, not committed. |

## Database (`data/airscan.db`)

| Table | Written by | Contents |
| --- | --- | --- |
| `sweeps(ts, mean, max, ffts)` | scanner | 2.4 GHz spectra (float16 blobs on the band grid) |
| `band_sweeps(band, ts, mean, max)` | scanner | wifi5, dect, n41, focus spectra |
| `metrics(ts, ch, floor, level, peak, …)` | scanner | Per-channel floor, level and peak. Codes: 1–13 Wi-Fi; 1000+ch for 5 GHz; 101/102 DECT EU/US; 141 n41; 900 focus. |
| `rawcap(ts, kind, target, freq, result)` | decoder worker | Raw-capture decode results (JSON) |
| `modem_survey(ts, channel, dwell_ms, result, device)` | scanner | Wi-Fi survey per channel (BSSs, addresses, totals, noise floor) |
| `modem_zsurvey(ts, channel, result, device)` | scanner | 802.15.4 survey per channel (energy detect, frames) |
| `modem_label(ts, channel, result, device)` | decoder worker | Labelled CAPSNIFF results |
| `pi_link(ts, state, freq, channel, …)` | scanner | Changes in the Pi's own Wi-Fi link |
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
| `sdr`, `sdr5` | Receiver health: state (ok / disconnected / error / idle / disabled), since, error, info |
| `sdr_cfg`, `sdr5_cfg` | Receiver settings from the hardware panel (gain, dwell, cadences, modem intervals) |
| `gain`, `sdr5_gain` | Gain in use |
| `scan_cfg` | `{"mode":"full"}` or `{"mode":"focus","lo":…,"hi":…}` |
| `focus_grid` | The frequency grid of the current focus sweep |
| `iq_req` | The current or last I/Q dwell request and its state (queued / capturing / analysing / done / failed) |
| `pi_link_now` | Current Pi Wi-Fi link |
| `esp_ignored` | ESP32 boards the user told the flasher to ignore |

## Environment variables

| Variable | Default | Used by |
| --- | --- | --- |
| `AIRSCAN_DEVICE` | `sdr24` | scanner: which receiver this instance drives (`sdr24` or `sdr5`) |
| `AIRSCAN_PORT` | `/dev/ttyUSB0` (sdr24), auto (sdr5) | scanner |
| `AIRSCAN_BAUD` | 230400 | scanner (CH340 ESP32) |
| `AIRSCAN_GAIN` | 60 (sdr24), 65 (sdr5) | scanner default gain (the panel setting overrides it) |
| `AIRSCAN_DWELL_MS` | 400 (sdr24), 250 (sdr5) | dwell per tuning |
| `AIRSCAN_EXTRA_EVERY`, `AIRSCAN_EXTRA_DWELL_MS` | 5, 300 | DECT/n41 cadence and dwell |
| `AIRSCAN_RAW_EVERY`, `AIRSCAN_RAW_GAIN_DROP` | 3, 18 | raw-capture cadence; gain reduction on every other capture |
| `AIRSCAN_USB_HUB`, `AIRSCAN_USB_PORTS` | `1-1`, `2-5` | uhubctl target for USB power-cycling |
| `AIRSCAN_DB`, `AIRSCAN_DATA`, `AIRSCAN_KEEP_DAYS` | `~/air-scanner/data/…`, 14 | storage |
| `AIRSCAN_HTTP_PORT` | 8080 | web |
| `AIRSCAN_FW_DIR` | `./firmware` | espflash |
| `AIRSCAN_API`, `AIRSCAN_FB`, `AIRSCAN_TFT_OUT`, `AIRSCAN_TFT_WAIT` | `http://127.0.0.1:8080`, fb1, –, 3 | tft. `AIRSCAN_TFT_OUT=png:/tmp/f` renders PNGs without hardware. |
| `AIRSCAN_HCI` | 0 | ble_scan |

## Levels and frequency grid

- **Grid:** every band is on one grid, `STEP = 0.3125 MHz` (80 MS/s / 256 bins), from the band's `f_lo`.
- **Levels:** relative dB at a fixed manual gain (`10·log10` of on-chip FFT power). Comparable over time, not between receivers.
- **Approximate dBm:** for bands the C5 sweeps, `web.dbm_cal()` derives an offset from the C5 modem's noise floor.
  - It refreshes every 10 min from the last 30 min.
  - It's exposed as `bands[b].dbm_offset` in `/api/meta`.
  - The page then shows **dBm≈** per 0.31 MHz bin.
  - See [identification.md](identification.md#dbm-calibration).
