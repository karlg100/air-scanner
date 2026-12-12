# Changelog

The full narrative, with measurements and dead ends, is in [docs/history.md](docs/history.md).

## v1.0.0 — 2026-12-12
First tagged release.
- **Docs:**
  - new guides: flashing (`docs/flashing.md`), building firmware (`docs/building-firmware.md`), how-to recipes
    (`docs/howto.md`) and development (`docs/development.md`);
  - a hardware shopping list with purchase links;
  - README screenshots.
- **Scripts:**
  - `scripts/flash.py`: command-line version of the web flasher;
  - `scripts/flash-esptool.sh`: flash from a Mac or Linux laptop;
  - `scripts/build-firmware.sh`: build the images from the ESP-SDR fork at the pinned ESP-IDF.
- **CI:** GitHub Actions (compile, pyflakes, shellcheck, pytest) on `main`, `dev` and pull requests. Tags `v*`
  publish a release with the firmware zips.
- **Tests:** unit tests for band plans, I/Q analysis, the 802.15.4 decoder, the modem survey and repository hygiene.
- **Fix:** I/Q burst detection no longer reports false bursts in pure noise at wide sample rates (averaging window
  scaled to the selected bandwidth).
- **Tools:** `tools/snapshot_server.py` and `tools/screenshots.py`.

## 2026-12-12
- **Fix: the ESP32 (sdr24) receiver had been silent since 22 Nov.**
  - It logged "no SYNC echo" on about 1,600 reconnects, yet a service restart connected at once.
  - Decoder workers no longer keep the receiver's serial port open (it was inherited through `fork()`).
  - After 6 failed reconnects with the board still on USB, the scanner exits so systemd restarts it with everything closed.
- **Repository:** code put under git (github.com/karlg100/air-scanner), with an install script, a deploy script and a
  complete documentation set.
- **Code review:**
  - scanner docstring brought up to date;
  - dead `_old_raw_job` removed;
  - duplicate BLE company ID fixed;
  - the C5 firmware's `VERSION` corrected (it runs SURVEY and ZSURVEY).
- **Pi README:** the Pi's copy had been cut down to just the newest sections; the full text was restored.

## 2026-11-20
- **ESP32-C5 receiver** (native USB): 5 GHz band, per-receiver band assignment (`bands.py`), one capture service per receiver.
- **Receiver ON/OFF:** no dialogs or USB power-cycling for a switched-off receiver. Safer auto-recovery on the Pi 3's
  ganged USB power.
- **Packet decoders on the C5:** busy 5 GHz channels; 802.11ac VHT-SIG-A.
- **Modem layer firmware** (fork branch `air-scanner-modem`): SNIFF, CAPSNIFF, SURVEY, ZSURVEY.
  - Scheduled Wi-Fi survey and labelled captures.
  - "Networks heard by the radio"; the **radio ✓** confidence tier; live AP channels.
- **dBm≈ calibration** of C5-swept bands from the modem's noise floor.
- **Zigbee/Thread survey:** with the C5's 802.15.4 receiver, the radio ✓ tier for Zigbee, and the PAN table.
- **Full-screen waterfall history:** the shuttle bar, plus grab, wheel and keys to scroll back through 14 days.
- **Capture I/Q on a selected range:** burst measurement, modulation features, decoders, SigMF download.
- **Pi reliability:** persistent journal and hardware watchdog.
- **Upstream PR prepared:** modem layer plus `docs/modem.md`, on fork branch `modem-layer`.

## 2026-11-19
- Detecting, identifying and flashing new ESP32 boards from the web page and touchscreen. Prebuilt firmware for five chips.

## 2026-11-18
- **First build:** Pi 3 + original ESP32 (230400-baud ESP-SDR build).
  - 2.4 GHz sweeps, web UI and SQLite history.
  - DECT and n41 bands, focus mode, quiet Pi radio, Pi Wi-Fi link tracking.
- **PiTFT touchscreen UI.**
- **Identification:** spectral classifier, raw-I/Q confirmation (OFDM and BLE), passive BLE scan.
- **Packet decoders:** 802.11 OFDM/DSSS, 802.15.4, DECT, burst inventory, LTE/NR numerology.
- **Event tags, hardware status bar and settings,** phone and tablet layouts.
