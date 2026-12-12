# ESP Air Scanner

A home RF monitor built from a Raspberry Pi and cheap ESP32 chips running
[ESP-SDR](https://github.com/karlg100/esp-sdr) (receive-only spectrum firmware). It sweeps 2.4 GHz and 5 GHz Wi-Fi,
DECT and cellular band 41, keeps 14 days of history, and works out what is on the air. It does that with three tools:
- a spectral classifier;
- packet decoders that run on raw I/Q;
- the ESP32-C5's own Wi-Fi and 802.15.4 receivers.

Everything is listen-only.

- **Web UI:** `http://air-scanner.local:8080`, with:
  - live spectrum, waterfall and noise-floor trends per band;
  - "What's on the air" and the networks the radio hears;
  - I/Q capture on any range;
  - hardware status and settings.
- **Touchscreen UI** on an Adafruit PiTFT 3.5" fitted to the Pi.

## What it does

| Area | Summary |
| --- | --- |
| Receivers | Original ESP32 (1.85–2.85 GHz, CH340 USB-serial) and Seeed XIAO ESP32-C5 (2.2–2.65 + 5.15–5.9 GHz, native USB). Each band is assigned to one receiver from the web page. |
| Bands | Wi-Fi 2.4 GHz, Wi-Fi 5 GHz (UNII-1…4, DFS marked), DECT (EU + US 6.0), cellular n41, plus *focus mode* on any range. 0.3125 MHz bins. |
| Levels | Relative dB at fixed gain; **approximate dBm** on C5-swept bands, calibrated from the C5 modem's noise floor. |
| Identification | Spectral classifier (Wi-Fi channels and widths, BLE, Bluetooth hopping, Zigbee/Thread, DECT, LTE/NR blocks, microwave ovens, receiver spurs). |
| Decoders | 802.11 (OFDM L-SIG/HT/VHT/HE, legacy MAC, 802.11b DSSS), BLE advertising, IEEE 802.15.4, DECT, LTE/NR numerology. All numpy-only. |
| Radio confirmation | The C5's own Wi-Fi receiver surveys every channel (SSIDs, BSSIDs, real channel widths, BSS colour, clients, dBm). Its 802.15.4 receiver surveys Zigbee/Thread PANs. Detections the radio confirms are marked **radio ✓**. |
| I/Q capture | Select a range and choose *Capture I/Q*: bursts are measured, classified and decoded, and the samples are saved as SigMF. |
| History | SQLite with 14-day retention. Waterfall scrolls back through history, event tags, Pi Wi-Fi link tracking, "quiet Pi radio" mode. |
| Hardware | Status chips, per-receiver settings, flashing new ESP32 boards from the web page, receiver on/off, USB power-cycle recovery. |

## Quick start (existing Pi)

```sh
ssh karlg@air-scanner.local
systemctl status airscan-web airscan-capture5 airscan-tft airscan-ble   # what's running
journalctl -u airscan-capture5 -f                                        # live scanner log
```

To deploy changes from a checkout of this repo: `scripts/deploy.sh karlg@air-scanner.local` (see [docs/install.md](docs/install.md#deploying-changes)).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/install.md](docs/install.md) | Building a Pi from scratch, system configuration, services, deploying changes |
| [docs/user-guide.md](docs/user-guide.md) | Using the web page and touchscreen: bands, channels, full screen and history, events, I/Q capture, settings |
| [docs/hardware.md](docs/hardware.md) | Receivers, power, flashing ESP-SDR, firmware builds, USB quirks |
| [docs/architecture.md](docs/architecture.md) | Processes, file map, data flow, database tables, configuration keys, environment variables |
| [docs/identification.md](docs/identification.md) | Classifier, packet decoders, modem layer (Wi-Fi + 802.15.4 surveys), dBm calibration, I/Q analysis, confidence tiers |
| [docs/api.md](docs/api.md) | HTTP API reference |
| [docs/tools.md](docs/tools.md) | Developer and bench-test scripts in `tools/` |
| [docs/findings.md](docs/findings.md) | What has been seen on the air so far |
| [CHANGELOG.md](CHANGELOG.md) | Dated summary of changes |
| [docs/history.md](docs/history.md) | The original build log, kept verbatim |

Firmware source lives in the ESP-SDR fork: github.com/karlg100/esp-sdr. The branches are:
- `air-scanner-modem`: what the C5 runs.
- `air-scanner-230k`: the original ESP32 at 230400 baud.
- `modem-layer`: the clean branch for upstream.

The firmware's own protocol reference is `docs/modem.md` in that repo.

## Repository layout

```
*.py, index.html, radio.sh, ap_*.json   the application (deployed flat to ~/air-scanner on the Pi)
firmware/<chip>/                         prebuilt ESP-SDR images used by the web page's flasher
systemd/                                 service units
system/                                  Pi system configuration (journald, watchdog, touch driver, PiTFT, AirPcap)
scripts/                                 install.sh (new Pi), deploy.sh (push a checkout to the Pi)
tools/                                   bench tests and debugging helpers
docs/                                    documentation
```

Not in the repository:
- `data/`: SQLite database, I/Q sessions, touchscreen state.
- `logs/`: flasher logs.
- SSH keys.
