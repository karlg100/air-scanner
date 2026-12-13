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

![Web UI overview: 2.4 GHz spectrum, waterfall and channel occupancy](docs/images/overview.png)

<table>
<tr>
<td width="50%"><img src="docs/images/on-the-air.png" alt="What's on the air: I/Q captures, identified signals, decoded packets, Bluetooth devices"><br><sub>What's on the air: signals identified, confirmed by the radio or decoded from raw I/Q</sub></td>
<td width="50%"><img src="docs/images/fullscreen-5ghz.png" alt="Full-screen 5 GHz waterfall with history"><br><sub>Full-screen 5 GHz waterfall, scrollable back through 14 days</sub></td>
</tr>
<tr>
<td><img src="docs/images/iq-capture.png" alt="I/Q capture analysis"><br><sub>I/Q capture on a selected range: spectrogram, bursts, modulation, decoded frames, SigMF download</sub></td>
<td><img src="docs/images/wifi5.png" alt="5 GHz Wi-Fi band"><br><sub>5 GHz Wi-Fi with UNII sub-bands, DFS channels and dBm≈ levels</sub></td>
</tr>
<tr>
<td><img src="docs/images/touchscreen.png" alt="PiTFT touchscreen UI"><br><sub>The 480×320 PiTFT touchscreen</sub></td>
<td><img src="docs/images/phone.png" alt="Web UI on a phone" width="60%"><br><sub>The same page on a phone</sub></td>
</tr>
</table>

<sub>Neighbouring networks' names and MAC addresses in these screenshots are replaced with placeholders.</sub>

## What it does

| Area | Summary |
| --- | --- |
| Receivers | **Plug-and-play plugins** ([docs/plugins.md](docs/plugins.md)): ESP-SDR boards (original ESP32 1.85–2.85 GHz on a CH340; Seeed XIAO ESP32-C5 2.2–2.65 + 5.15–5.9 GHz on native USB) and RTL-SDR dongles (24–1766 MHz). Each plugin manages its own discovery, firmware, resets and settings. Each band is assigned to one receiver from the web page. |
| AI assistants | An MCP server ([docs/mcp.md](docs/mcp.md)): Claude or any MCP client can query everything and do anything the web page can, over SSH or `http://…:8080/mcp` (with optional API tokens, full or read-only, made on the web page). |
| Bands | Wi-Fi 2.4 GHz, Wi-Fi 5 GHz (UNII-1…4, DFS marked), DECT (EU + US 6.0), cellular n41; with an RTL-SDR, 433/868/915 MHz ISM and 1090 MHz ADS-B; plugins can add more. Plus *focus mode* on any range. |
| Levels | Relative dB at fixed gain; **approximate dBm** on C5-swept bands, calibrated from the C5 modem's noise floor. |
| Identification | Spectral classifier (Wi-Fi channels and widths, BLE, Bluetooth hopping, Zigbee/Thread, DECT, LTE/NR blocks, microwave ovens, receiver spurs). |
| Decoders | 802.11 (OFDM L-SIG/HT/VHT/HE, legacy MAC, 802.11b DSSS), BLE advertising, IEEE 802.15.4, DECT, LTE/NR numerology. All numpy-only. |
| Radio confirmation | The C5's own Wi-Fi receiver surveys every channel (SSIDs, BSSIDs, real channel widths, BSS colour, clients, dBm). Its 802.15.4 receiver surveys Zigbee/Thread PANs. Detections the radio confirms are marked **radio ✓**. |
| I/Q capture | Select a range and choose *Capture I/Q*: bursts are measured, classified and decoded, and the samples are saved as SigMF. |
| History | SQLite with 14-day retention. Waterfall scrolls back through history, event tags, Pi Wi-Fi link tracking, "quiet Pi radio" mode. |
| Hardware | Status chips, per-receiver settings, flashing new ESP32 boards from the web page, receiver on/off, USB power-cycle recovery. |

## Hardware

| Part | Tunes | Bands | Buy |
| --- | --- | --- | --- |
| Raspberry Pi 5 4 GB (recommended), or a Pi 3 Model B (the reference build) | – | – (its Bluetooth: passive BLE scan) | [Pi 5](https://www.amazon.com/Raspberry-Pi-4GB-Board-Only/dp/B0HRMW8Q7L) · [Pi 3](https://www.amazon.com/Raspberry-Pi-3-Model-B/dp/B082QN6L1N) |
| Official power supply | – | – | [Pi 5 27 W](https://www.amazon.com/Official-Type-C-Supply-Raspberry-Length/dp/B0D2XRWQZL) · [Pi 3 12.5 W](https://www.amazon.com/Raspberry-Pi-12-5W-Micro-Supply/dp/B0HSFM2X44) |
| Seeed Studio XIAO ESP32-C5: the main receiver | 2200–2650 and 5150–5900 MHz | Wi-Fi 2.4 GHz, Wi-Fi 5 GHz, n41 (to 2650 MHz); its own radio also surveys Wi-Fi networks and Zigbee/Thread | [Amazon](https://www.amazon.com/clp/B0GWQ8K461) · [pre-soldered](https://www.amazon.com/clp/B0GWPZR8C6) · [3-pack](https://www.amazon.com/Studio-ESP32-C5-Development-Bluetooth-Projects/dp/B0HMR2FVG6) |
| ESP32 CH340 dev board (optional) | 1850–2850 MHz | Wi-Fi 2.4 GHz, DECT, n41 | [Amazon](https://www.amazon.com/AITRIP-Development-Microcontroller-Integrated-Amplifiers/dp/B0B19KRPRC) |
| RTL-SDR dongle (optional): Nooelec NESDR SMArt v5 | about 24–1766 MHz | 433, 868 and 915 MHz ISM (with rtl_433 decoding), 1090 MHz ADS-B; not 2.4/5 GHz | [Amazon](https://www.amazon.com/dp/B01HA642SW) |
| Adafruit PiTFT Plus 3.5" touchscreen (optional) | – | – | [Amazon](https://www.amazon.com/480x320-Touchscreen-Raspberry-Pi-assembled/dp/B01MZ2PMNS) |
| Powered USB hub (recommended on a Pi 3) | – | – | [Amazon](https://www.amazon.com/Plugable-Charging-Adapter-Support-Android/dp/B005P2BY5I) |
| 32 GB high-endurance microSD | – | [Amazon](https://www.amazon.com/SanDisk-Endurance-microSDHC-Adapter-Monitoring/dp/B07P14QHB7) |

These links come from a search on 12 Dec 2026. They aren't affiliate links, and any equivalent part works. Notes on
each part, and a band-by-receiver table, are in [docs/hardware.md](docs/hardware.md#shopping-list).

## Getting started

1. **Install** Raspberry Pi OS Lite, clone this repo and run `scripts/install.sh` ([docs/install.md](docs/install.md)).
2. **Flash** the receivers from the web page, or with `scripts/flash.py` / `scripts/flash-esptool.sh`
   ([docs/flashing.md](docs/flashing.md)). Prebuilt images are in `firmware/` and attached to each
   [release](https://github.com/karlg100/air-scanner/releases).
3. **Open** `http://air-scanner.local:8080` and assign bands to receivers ([docs/user-guide.md](docs/user-guide.md)).

## Quick start (existing Pi)

```sh
ssh pi@air-scanner.local
systemctl status airscan-web airscan-rx airscan-tft airscan-ble   # what's running
journalctl -u airscan-rx -f                                          # live receiver log, tagged [sdr24], [sdr5], [rtl0], …
```

To deploy changes from a checkout of this repo: `scripts/deploy.sh pi@air-scanner.local` (see [docs/install.md](docs/install.md#deploying-changes)).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/install.md](docs/install.md) | Building a Pi from scratch, system configuration, services, deploying changes |
| [docs/user-guide.md](docs/user-guide.md) | Using the web page and touchscreen: bands, channels, full screen and history, events, I/Q capture, settings |
| [docs/hardware.md](docs/hardware.md) | Shopping list, receivers (ESP-SDR, RTL-SDR), power, USB quirks, recovery |
| [docs/plugins.md](docs/plugins.md) | Receiver plugins: how hardware is discovered and managed, the interface, writing your own |
| [docs/flashing.md](docs/flashing.md) | Flashing ESP-SDR: web page, `scripts/flash.py`, `scripts/flash-esptool.sh`, recovery, troubleshooting |
| [docs/building-firmware.md](docs/building-firmware.md) | Building the firmware images (`scripts/build-firmware.sh`, branches, ESP-IDF pin) |
| [docs/howto.md](docs/howto.md) | Recipes: add a receiver, move bands, capture I/Q, find a device, update, back up, troubleshoot |
| [docs/architecture.md](docs/architecture.md) | Processes, file map, data flow, database tables, configuration keys, environment variables |
| [docs/identification.md](docs/identification.md) | Classifier, packet decoders, modem layer (Wi-Fi + 802.15.4 surveys), dBm calibration, I/Q analysis, confidence tiers |
| [docs/mcp.md](docs/mcp.md) | AI assistants: the MCP server (Claude Desktop, Claude Code), its tools, security |
| [docs/api.md](docs/api.md) | HTTP API reference |
| [docs/tools.md](docs/tools.md) | Developer and bench-test scripts in `tools/` |
| [docs/development.md](docs/development.md) | Branches, releases, CI, tests, running the page without a Pi, screenshots |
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
*.py, index.html, radio.sh, ap_*.json   the application (deployed to ~/air-scanner on the Pi)
receivers/                               receiver plugins: esp_sdr, rtlsdr, sim, and the interface they implement
plugins/                                 your own drop-in plugins (optional)
firmware/<chip>/                         prebuilt ESP-SDR images used by the web page's flasher
systemd/                                 service units
system/                                  Pi system configuration (journald, watchdog, touch driver, PiTFT, AirPcap)
scripts/                                 install.sh, deploy.sh, flash.py, flash-esptool.sh, build-firmware.sh
tools/                                   bench tests, debugging helpers, screenshot tooling
tests/                                   unit tests (pytest), run by CI
.github/workflows/                       CI and releases
docs/                                    documentation
```

Not in the repository:
- `data/`: SQLite database, I/Q sessions, touchscreen state.
- `logs/`: flasher logs.
- SSH keys.

## License

ESP Air Scanner is free software under the [GNU General Public License v3.0](LICENSE): you can use, study, share and
change it, and if you distribute a modified version you share its source under the same licence. The firmware images
in `firmware/` are builds of ESP-SDR, also GPL-3.0; [firmware/README.md](firmware/README.md) links the exact source of
each one.

