# How-to recipes

Short answers to common jobs. Commands run on the Pi unless they say otherwise. For background, see the
[user guide](user-guide.md) and [hardware notes](hardware.md).

- [Add a new receiver](#add-a-new-receiver)
- [Move a band to the other receiver](#move-a-band-to-the-other-receiver)
- [Run with only an ESP32-C5](#run-with-only-an-esp32-c5)
- [Find out what a signal is](#find-out-what-a-signal-is)
- [Capture and download I/Q](#capture-and-download-iq)
- [Find which device is transmitting](#find-which-device-is-transmitting)
- [Tag an event and look back at it later](#tag-an-event-and-look-back-at-it-later)
- [Keep the Pi's own radios out of the picture](#keep-the-pis-own-radios-out-of-the-picture)
- [Update the Pi to the latest code](#update-the-pi-to-the-latest-code)
- [Back up or move the database](#back-up-or-move-the-database)
- [Check the logs after something went wrong](#check-the-logs-after-something-went-wrong)
- [A receiver shows "not responding"](#a-receiver-shows-not-responding)
- [Watch 433 MHz sensors or aircraft with an RTL-SDR](#watch-433-mhz-sensors-or-aircraft-with-an-rtl-sdr)
- [Recalibrate the touchscreen](#recalibrate-the-touchscreen)

## Add a new receiver

1. Plug it in. Within a few seconds it shows up in the hardware bar.
   - An ESP32 that doesn't run ESP-SDR yet shows as **New ESP-SDR board?**: flash it from there ([flashing.md](flashing.md)).
   - An RTL-SDR needs librtlsdr (`sudo apt install librtlsdr0`) and the TV driver blacklisted (`scripts/install.sh`
     does both); its card says if either is missing.
2. It starts scanning by itself, with the bands it hears that nobody else sweeps. Use **Bands to scan** on its card
   to change that. A band belongs to one receiver at a time.
3. A kind of hardware nobody has written a plugin for yet: see [plugins.md](plugins.md#writing-a-plugin).

## Move a band to the other receiver

In the hardware panel, tap the band's pill under the receiver that should own it. It moves straight away; the other
receiver drops it at the end of its current sweep. The assignment is stored in the database (`meta.band_assign`), so it
survives restarts.

## Run with only an ESP32-C5

The C5 covers 2.2–2.65 GHz and 5.15–5.9 GHz, so give it **Wi-Fi 2.4** and **Wi-Fi 5**. Switch the original ESP32 off
with its **ON/OFF** pill (or unplug it: nothing else to do). DECT (1.88–1.93 GHz) and
n41 (2.5–2.69 GHz, partly) need the original ESP32.

## Find out what a signal is

1. Click the frequency on any spectrum or waterfall. **What's on the air** scrolls to what's there; hovering a row
   highlights it on the spectrum.
2. Read the confidence tag:
   - **radio ✓**: the C5's own receiver heard frames that confirm it;
   - **decoded ✓**: a packet decoder parsed it from raw I/Q;
   - **likely** / **possible**: the spectral shape and timing fit.
3. For more detail, capture I/Q on it (next recipe).

[identification.md](identification.md) explains every class and decoder.

## Capture and download I/Q

1. Drag across a range on a spectrum or waterfall, then choose **Capture I/Q**. The receiver that owns the band takes
   a burst of
   short captures (a few dozen) at the best sample rate for the width you selected.
2. The result appears under **I/Q captures**. Open it to see:
   - a spectrogram of the busiest capture;
   - one average spectrum per capture;
   - a table of what was found (bursts, modulation, decoded frames).
3. The **.sigmf-meta** and **.sigmf-data** links save the samples (int8 I/Q) with metadata, for inspectrum, URH,
   GNU Radio, SDR++ or numpy.

With an ESP32-C5, **Record without gaps** beside it records 5 seconds on end and leaves the silence out. In its SigMF file each stretch of signal
is a capture segment, and `core:global_index` says where in the recording it starts.

The newest 40 made on the web page are kept in `data/iqdwell/`, and separately the newest 20 made by programs (MCP or the API).
Captures made by a program never replace yours.

## Find which device is transmitting

- **Wi-Fi:**
  - **Networks** in the side panel lists SSID, BSSID, channel, width and clients with dBm;
  - for raw captures, the decoded **address heard** table lists transmitter and receiver MACs;
  - your access points carry the names you gave them under **Your networks**; neighbours show as neighbours, or by the
    label you gave them.
- **Bluetooth:** **Bluetooth devices**, under Networks, lists what the Pi's own adapter heard, with manufacturer and best RSSI.
  Phones and AirTags rotate addresses every ~15 minutes, so the counts over long windows run high.
- **Zigbee/Thread:** the 802.15.4 survey lists PAN IDs, frame counts, addresses and the strongest level per PAN.
- **Getting closer:** walk the Pi (or a laptop running the page) towards the source and watch the dBm≈ figure.

## Tag an event and look back at it later

Click a waterfall's time axis to add a tag (for example "microwave on"). Drag along the time axis to zoom to
that period. The mouse wheel, dragging the waterfall, the slider and the arrow keys all scroll back through up to 14 days.

## Keep the Pi's own radios out of the picture

The Pi's Wi-Fi is a strong transmitter centimetres from the receivers.
- **Best:** use Ethernet.
- **Otherwise:** **Quiet the Pi's radio** in the Receivers dialog turns Wi-Fi and Bluetooth off for a set time (from `radio.sh`). If the
  Pi reboots in the meantime, `airscan-radio-guard` turns them back on at boot.
- **Telling its packets apart:** link tracking marks the Pi's own channel. In I/Q captures, its packets show as
  "saturated" bursts.

## Update the Pi to the latest code

On the Pi:

```sh
~/air-scanner/install.sh                # the latest release; --rollback undoes it
```

An older install doesn't have that file yet. Use the command in [install.md](install.md#2-install) once. For development, from a
laptop with a checkout: `git pull && scripts/deploy.sh pi@air-scanner.local`.

`install.sh` is safe to rerun. It never touches `data/` or `logs/`. If a release includes new firmware, reflash the
receivers ([flashing.md](flashing.md)).

## Back up or move the database

```sh
sqlite3 ~/air-scanner/data/airscan.db ".backup /tmp/airscan-backup.db"   # safe while running
scp pi@air-scanner.local:/tmp/airscan-backup.db .
```

To move to a new Pi, stop the services on both, copy `data/` across, then start them. If the new Pi has been scanning
already, merge instead, which keeps both histories and the new Pi's settings (`merge-db.py` is in this repository's `scripts/`):

```sh
sudo systemctl stop airscan-rx airscan-ble airscan-web
~/venv/bin/python merge-db.py /path/to/old-airscan.db
sudo systemctl start airscan-web airscan-rx airscan-ble
```
 History is kept for
`AIRSCAN_KEEP_DAYS` (default 14 days, about 1.8 GB with both Wi-Fi bands).

## Check the logs after something went wrong

```sh
journalctl -u airscan-rx --since "1 hour ago"           # all receivers; lines are tagged [sdr5], [rtl0], …
journalctl -u airscan-web -b                            # the web server since boot
journalctl -b -1 -p warning                             # the previous boot (e.g. after a watchdog reboot)
vcgencmd get_throttled                                  # 0x0 is good; 0x50005 or 0x70000 mean under-voltage
```

The journal is persistent, and the hardware watchdog reboots a frozen Pi in about 15 seconds
([install.md](install.md#4-system-configuration-what-installsh-puts-in-place)).

## A receiver shows "not responding"

The scanner recovers on its own:
- if the board **vanished from USB**, it power-cycles USB, but not while the other receiver is working;
- if the board is **present but silent**, the service restarts itself after 6 failed reconnects.

If that doesn't help:

```sh
sudo systemctl restart airscan-rx           # or "Restart its scanner" on the receiver's card
journalctl -u airscan-rx -f
```

If it still fails, unplug the board and plug it back in. Then check the power (`vcgencmd get_throttled`), and the boot
log with `tools/c5_log.py`. [hardware.md](hardware.md#when-a-receiver-stops-answering) has the details.

## Watch 433 MHz sensors or aircraft with an RTL-SDR

1. Plug in the dongle with an antenna for the band (the telescopic dipole that comes with most kits: about 17 cm per
   arm for 433 MHz, 8 cm for 915 MHz, 7 cm for 1090 MHz).
2. It appears as `rtl0` and takes the 433, 868, 915 and 1090 MHz bands. Each gets its own panel on the page. Use the
   band chips at the top to show or hide them.
3. **What's on the air** lists what the classifier sees: 433.92 MHz remotes and sensors, Z-Wave, LoRaWAN channels,
   aircraft on 1090 MHz, and unidentified signals with their width and duty cycle. Sensors that rtl_433 decodes show as
   **decoded ✓** with their name, ID and readings (temperature, humidity, battery, …), and the band's **Decoded** list
   shows every device heard. Raise **rtl_433 listen time** on the dongle's card to catch more of them.
4. Drag across a signal and choose **Capture I/Q** to measure its bursts and save the samples as SigMF for rtl_433,
   inspectrum or URH.
5. If signals look a few kHz off, set **Frequency correction (ppm)** on the dongle's card.

## Recalibrate the touchscreen

On the touchscreen: **MORE → Calibrate touch**, or hold the top bar for 3 seconds, then tap the crosses. The
calibration is stored in `data/touch_calib.json`.
