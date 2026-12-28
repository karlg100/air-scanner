# Hardware

## Shopping list

Everything is off the shelf. These links are what an Amazon search turned up on 12 Dec 2026. They aren't affiliate
links, and prices and listings change, so any equivalent part works.

### Receivers, and the bands each one covers

| Receiver | Tunes | Bands it can sweep | Also does | Where |
| --- | --- | --- | --- | --- |
| **Seeed Studio XIAO ESP32-C5** (the main receiver) | 2200–2650 and 5150–5900 MHz | **Wi-Fi 2.4 GHz**, **Wi-Fi 5 GHz** (all UNII-1…4 channels), **n41** up to 2650 MHz (partial) | Its own Wi-Fi radio surveys networks (SSIDs, channels, clients, dBm) and its 802.15.4 radio surveys **Zigbee / Thread**: the "radio ✓" confirmations and the dBm calibration. Native USB-C. | [Amazon](https://www.amazon.com/clp/B0GWQ8K461) · [pre-soldered](https://www.amazon.com/clp/B0GWPZR8C6) · [3-pack](https://www.amazon.com/Studio-ESP32-C5-Development-Bluetooth-Projects/dp/B0HMR2FVG6) |
| ESP32 dev board with CH340 (optional) | 1850–2850 MHz | **Wi-Fi 2.4 GHz**, **DECT** (EU + US), **n41** (all of it) | Raw captures decoded for Wi-Fi, BLE, Zigbee and DECT. Any original ESP32 (ESP32-WROOM-32) with a USB-serial chip works. | [Amazon (AITRIP 3-pack)](https://www.amazon.com/AITRIP-Development-Microcontroller-Integrated-Amplifiers/dp/B0B19KRPRC) |
| RTL-SDR dongle (optional): Nooelec NESDR SMArt v5 | about 24–1766 MHz (RTL2832U + R820T2/R860, 0.5 ppm TCXO) | **433 MHz ISM**, **868 MHz ISM** (EU), **915 MHz ISM** (US), **1090 MHz ADS-B**; focus mode anywhere in its range. **Not 2.4 or 5 GHz, DECT or n41.** | rtl_433 decodes sensors, remotes and meters on the ISM bands ("decoded ✓"). Also 0.1–28.8 MHz (HF) by direct sampling, which the plugin switches in below 24 MHz (see below). Any RTL2832U + R820T2 dongle works. | [Amazon](https://www.amazon.com/dp/B01HA642SW) |
| The Pi's own Bluetooth (built in) | 2.4 GHz | (not a sweeping receiver) | Passive **BLE** scan: devices, makers, RSSI | – |

### Everything else

| Part | Notes | Where |
| --- | --- | --- |
| **Raspberry Pi 5 (4 GB)** (recommended) | Much better USB power budget and decode speed than a Pi 3 | [Amazon](https://www.amazon.com/Raspberry-Pi-4GB-Board-Only/dp/B0HRMW8Q7L) |
| Raspberry Pi 3 Model B (reference build) | What the project was built on. Works, but see [Power](#power). | [Amazon](https://www.amazon.com/Raspberry-Pi-3-Model-B/dp/B082QN6L1N) |
| Official Pi 5 27 W USB-C supply | For a Pi 5 | [Amazon](https://www.amazon.com/Official-Type-C-Supply-Raspberry-Length/dp/B0D2XRWQZL) |
| Official Pi 12.5 W micro-USB supply | For a Pi 3. Don't use a phone charger. | [Amazon](https://www.amazon.com/Raspberry-Pi-12-5W-Micro-Supply/dp/B0HSFM2X44) |
| Adafruit PiTFT Plus 3.5" 480×320 (optional) | The touchscreen. Fits the 40-pin header on a Pi 2/3/4/5. | [Amazon](https://www.amazon.com/480x320-Touchscreen-Raspberry-Pi-assembled/dp/B01MZ2PMNS) · [alternative listing](https://www.amazon.com/PiTFT-Plus-480x320-Touchscreen-Raspberry/dp/B017PDWNKE) |
| Powered USB hub (recommended on a Pi 3) | Keeps the receivers from browning out | [Amazon (Plugable 7-port)](https://www.amazon.com/Plugable-Charging-Adapter-Support-Android/dp/B005P2BY5I) |
| Antennas | The C5 needs a dual-band (2.4 + 5 GHz) U.FL antenna. An RTL-SDR kit's telescopic dipole covers the sub-GHz bands (about 17 cm per arm for 433 MHz, 8 cm for 915, 7 cm for 1090). | |
| microSD card, 32 GB high-endurance | The database writes constantly. A high-endurance card lasts much longer. | [Amazon (SanDisk High Endurance)](https://www.amazon.com/SanDisk-Endurance-microSDHC-Adapter-Monitoring/dp/B07P14QHB7) |
| USB cables | USB-C data cable for the C5; micro-USB data cable for most ESP32 boards. Charge-only cables won't work. | |

**Which bands with which receivers:**

| Band | ESP32-C5 | ESP32 (CH340) | RTL-SDR |
| --- | --- | --- | --- |
| Wi-Fi 2.4 GHz (2398–2486) | yes | yes | – |
| Wi-Fi 5 GHz (5150–5895) | yes | – | – |
| DECT (1876–1934) | – | yes | – |
| Cellular n41 (2496–2696) | partial (to 2650) | yes | – |
| 433 MHz ISM | – | – | yes |
| 868 MHz ISM (EU) | – | – | yes |
| 915 MHz ISM (US) | – | – | yes |
| 1090 MHz ADS-B | – | – | yes |
| The catalogue below (opt-in) | – | – | yes |

**The band catalogue (RTL-SDR and other wide-range I/Q receivers).** These bands are opt-in. Every band adds tunings
to the receiver's cycle, so none is assigned automatically; tap the ones you want in the receiver's hardware panel,
where they're grouped. US allocations unless marked EU.

| Group | Bands |
| --- | --- |
| Survey | Whole-range survey, 24–1766 MHz at 100 kHz, every 10 minutes (like `rtl_power`): where anything transmits |
| Sensors, remotes and meters | 315 MHz (key fobs, tyre sensors, garage doors), 345 MHz (Honeywell/2GIG alarm sensors), plus 433 / 868 (EU) / 915 MHz |
| Phones and cellular | Pagers 929–932, LTE 700 downlinks (bands 12/17, 13, 14 FirstNet), 850 MHz downlinks (band 5), 800 MHz trunked radio, UHF business/public safety 450–470 |
| Aviation | Airband voice and ACARS 118–137, plus ADS-B 1090 |
| Maritime and weather | Marine VHF and AIS 156–162, NOAA Weather Radio 162.40–162.55, weather satellites 137–138, radiosondes 400–406 |
| Amateur and personal radio | CB 27 MHz, 2 m, 70 cm, FRS/GMRS, MURS/VHF business, PMR446 (EU) |
| Broadcast | FM 88–108, VHF TV (ch 7–13), UHF TV (ch 14–36), DAB (EU) |
| Satellites and navigation | GPS L1 / Galileo E1 (needs an active antenna via the bias tee), Inmarsat, Iridium |

rtl_433 also listens on 315 and 345 MHz when those bands are assigned. On 915 MHz it rotates over four 1 MHz windows
(915.0, 912.6, 917.4, 910.6), because Itron ERT meters hop across 910–920 MHz.

A minimal build is a Pi, a supply, a card and one XIAO ESP32-C5.
On a Pi 5, the PiTFT needs its overlay (`pitft35-resistive`) and works the same way, but it hasn't been tested there.

## Receivers

Every receiver is run by a plugin ([plugins.md](plugins.md)), and they're plug and play. The two ESP-SDR boards keep
the ids `sdr24` and `sdr5` they've always had; other receivers get ids such as `rtl0`.

| | Original ESP32 (`sdr24`) | Seeed XIAO ESP32-C5 (`sdr5`) |
| --- | --- | --- |
| Connection | CH340 USB-serial, `/dev/ttyUSB0`, 230400 baud | Native USB-Serial/JTAG (`303a:1001`), `/dev/ttyACM0` or `ttyACM1` |
| Tunes | 1850–2850 MHz | 2200–2650 MHz and 5150–5900 MHz |
| Analog filter | up to 67 MHz | 11–48 MHz |
| Crystal (spurs at n×) | 40 MHz | 48 MHz |
| Raw I/Q rates | 80, 40, 16 MS/s | 80, 40, 20, 10, 8, 4 MS/s |
| Gain | 0–81, default 60 | 0–80, default 65 (below about 50 the 5 GHz floor sits on the quantisation floor; nothing clips at 80) |
| Throughput | ~550 FFT/s; a capture takes ~1.4 s | ~2,600 FFT/s; a capture takes ~70 ms |
| Firmware | `firmware/esp32-230k` (ESP-SDR 3ab3b65 at 230400 baud) | `firmware/esp32c5` (fork branch `air-scanner-modem`: SDR plus modem layer) |

Both chips' on-chip FFTs are **mirrored about the LO**; `espsdr.spec_run` flips them (verified against raw I/Q). Each
chip also makes **self-spurs** at its LO and at crystal harmonics; the classifier labels those "receiver's own spur".

Raw captures are **snapshots**: about 16 k samples each, roughly 0.8 ms at 20 MS/s, with gaps between captures. Steady
or repeating signals show clearly. Very rare short bursts can be missed.

The ESP32-C5 can also **record without gaps** (firmware with `REC` in its `CAPS`; best with PSRAM, as on Seeed's XIAO ESP32-C5: newer firmware, not tried on such a board yet, also works without, with about 25 KB of memory instead of 8 MB).
It drops the silence itself, because USB carries only about 1 MB/s, half a million samples a second:

Four extra wires to the Pi's second SPI bus carry such recordings (at 5 GHz, and with shielded wires at 2.4 GHz too) almost four times as fast as USB (3.9 MB/s measured): see [esp32-spi.md](esp32-spi.md).

| Rate | Everything, silence included | Only signals |
| --- | --- | --- |
| 4, 8, 10 MS/s | about 4 million samples (0.5 s at 8 MS/s), no gaps | as long as you like while signals fill less than about 1/16 of the time at 8 MS/s; 8 MB of memory takes up the peaks. A signal on the air 27% of the time fills it in about 2.3 s; with 4-bit samples 5 s of it lost nothing |
| 2, 1 MS/s (firmware with `REC1M`, not measured yet) | over SPI meant to go on without end: 2 MS/s with 4-bit samples, 1 MS/s with 8-bit ones. Clean over the middle 64% of the rate | as long as you like |
| 20 MS/s | 3072 of every 8192 samples (38%), evenly spread, for at least 0.25 s: enough for [a still from analog video](user-guide.md#stills-from-analog-video) | nearly without gaps: 2,000 of 60 million samples lost on a home's 5 GHz band |

## RTL-SDR dongles (`rtl0`, …)

| | RTL2832U + R820T2 (Nooelec NESDR Smart, RTL-SDR Blog V3) |
| --- | --- |
| Plugin | `rtlsdr` (ctypes over librtlsdr: `sudo apt install librtlsdr0`) |
| Tunes | about 24–1766 MHz (other tuners: E4000 52–2200 with a gap, FC0012/13 to ~1 GHz) |
| Sample rates | 2.4 MS/s for sweeps (each tuning covers ~1.9 MHz), 1.024 MS/s and 250 kS/s for narrow I/Q captures |
| Spectrum | computed on the Pi from raw I/Q (no on-chip FFT); 512–2048-point FFTs, 5–25 kHz bins to match each band |
| Gain | manual, the tuner's own steps (0–49.6 dB on an R820T2); default 30 dB |
| Firmware | none: librtlsdr drives the chip directly |
| Extras | frequency correction (ppm), bias tee (5 V on the antenna, for an LNA) on dongles that have one |

- **The kernel's TV driver** (`dvb_usb_rtl28xxu`) grabs these dongles first. `scripts/install.sh` blacklists it
  (`system/modprobe.d/airscan-rtlsdr.conf`); unplug and replug afterwards. Until then the hardware card says so.
- **Permissions:** `system/udev/90-airscan-sdr.rules` lets the `plugdev` group open it, and install.sh adds your user.
- **Bands it gives:** 433 MHz ISM, 868 MHz ISM (EU), 915 MHz ISM (US) and 1090 MHz ADS-B. Each new receiver gets
  the bands nobody else sweeps; move them in the hardware panel. A 26 MHz band (915) takes about 15 tunings.
- **What's identified:** the generic classifier finds signals in any band (width, duty cycle, steady or bursty) and
  names them from the band's list of expected signals (433.92 MHz remotes, Z-Wave, LoRaWAN channels, ADS-B). **Capture
  I/Q** works as on the ESP32s.
- **Radio stations:** with the FM band assigned, every `radio_every_s` (90 s) the dongle records 2 MHz of it for `radio_s` (12 s), at
  a gain it finds itself, and every station in there is read: RDS always, HD Radio with `scripts/install-nrsc5.sh`. A Pi 5 or
  a PC is needed; a Pi 3 or 4 leaves this off. A weak station (up to
  about 11 dB below what its name and song need) is shown by its call sign first, sometimes only after a few rounds. Its name and text
  are put together from their repeats: every third turn stays on one such station for a minute, and stops when you want the receiver.
  Call signs are checked against the FCC's list of stations on each channel, which the scanner downloads once a month. An antenna away from the computer and its screen helps more than gain does.
- **rtl_433 decoding:** every `listen_every_s` (60 s) the dongle stops sweeping for `listen_s` (10 s) and listens on
  433.92, 868.3 or 915 MHz (one assigned band per turn), streaming its I/Q into rtl_433. Every sensor, remote or meter
  rtl_433 recognises (250+ protocols) is stored with its readings; the matching detection becomes **decoded ✓** and
  the band's "Decoded" list shows the devices. install.sh installs the packaged `rtl-433` and builds a current one with
  `scripts/build-rtl433.sh` (`tools/rtl_433`), which is used first because it knows more devices. Other decoders can plug in
  the same way ([plugins.md](plugins.md#listeners)).
- **Aircraft:** while 1090 MHz is assigned to it, the dongle receives aircraft for `air_s` (4 s) every `air_every_s` (30 s), and on 978 MHz for
  `uat_s` (3 s) every `uat_every_s` (120 s; set `uat_s` to 0 outside the US); see
  [the user guide](user-guide.md#aircraft).
- **USB reset:** the card's **USB reset** re-enumerates the dongle (it has no reset line of its own).

### Which dongle

They all use the same RTL2832U chip and the same 8-bit samples. What differs is the tuner in front of it, how they
reach HF, and the extras. The plugin reads the model from the USB descriptor and shows it on the hardware card.

| | HF (below 24 MHz) | Tuner range | Bias tee | Notes |
| --- | --- | --- | --- | --- |
| **Nooelec NESDR SMArt v5** | Direct sampling (Q branch), 0.1–28.8 MHz: **on automatically** | R820T2, 24–1766 MHz | none | 0.5 ppm TCXO, aluminium case. v1–v4 SMArts have no HF; the v5 has a logo on the back and its USB descriptor says "NESDR SMArt v5" |
| Nooelec NESDR SMArTee | none | R820T2, 25–1750 MHz | always on (can't be switched off) | For powering an LNA; never use a DC-shorted antenna |
| Nooelec NESDR SMArt XTR / SMArTee XTR | none | E4000, 55–2300 MHz, gap near 1100–1250 | none / always on | Goes higher (to 2.3 GHz), weaker below 500 MHz, not recommended for ADS-B |
| RTL-SDR Blog V3 | Direct sampling, 0.5–28.8 MHz: on automatically | R820T2, 24–1766 MHz | switchable | Same idea as the SMArt v5 |
| **RTL-SDR Blog V4** | **Built-in upconverter**, 0.5–28.8 MHz: switched in automatically | R828D, 24–1766 MHz | switchable | The best HF of these: tuner gain applies on HF, input filtering, notches for AM and FM broadcast. Needs a librtlsdr with V4 support (the RTL-SDR Blog build, or osmocom from 2024 on); the card says if the installed one can't switch HF in |

**Direct sampling vs the V4's upconverter.** Direct sampling feeds the antenna straight into the RTL chip's ADC. It
needs no extra hardware, but it has no gain control and no filtering. Strong stations between 14.4 and 28.8 MHz also
show up mirrored below 14.4 MHz, and it needs a long wire or a proper HF antenna (the stock whip hears little).
The V4 mixes HF up into the tuner's range, so it gets the tuner's gain, filtering and lower noise. Setting:
**HF by direct sampling** (Automatic / On / Off) on the dongle's hardware card. An external upconverter such as the
Ham It Up is set with **Upconverter offset** instead.

## Power

**This is the biggest practical issue with the Pi 3.**
- **Under-voltage:** with the PiTFT, both ESP32s and Wi-Fi, the Pi 3 reports under-voltage (`vcgencmd get_throttled`
  0x50005 or 0x70000).
- **C5 brownouts:** the C5 then browns out. A flash stops half-written, or the board re-enumerates about twice a second.
- **Ganged USB power:** all four USB-A sockets on the Pi 3B share one power switch. A software USB power-cycle
  (`uhubctl -l 1-1 -p 2-5 -a cycle`) hits every device at once.

The scanner's auto-recovery therefore never power-cycles while another receiver is working, and it gives up after 3 tries.

**Fixes, in order:**
1. A proper 5.1 V / 2.5 A+ supply.
2. A powered USB hub for the receivers.
3. Moving to a Pi 5.

**Mitigations that work today:** touchscreen backlight off (MORE → Screen off) and the original ESP32 switched off (its
ON/OFF pill).

**Radio noise from the PiTFT:** an SDR beside the display hears it. On a Pi 5 with an RTL-SDR, each redraw was a 0.1 s burst
from below 433 to above 434.7 MHz, and the lit backlight raised the noise near 434.3 MHz by about 5 dB. The scanner stops
redraws while rtl_433 listens below 450 MHz. For the best reception there, switch the screen off: that ends both.

## Flashing ESP-SDR

Plug a board into the Pi. It appears in the web hardware bar (and on the touchscreen) as **New ESP32?**. Choose
Identify, then Flash ESP-SDR. **[flashing.md](flashing.md)** covers that and the alternatives:
- `scripts/flash.py` on the Pi;
- `scripts/flash-esptool.sh` on a Mac or Linux laptop;
- `tools/chunk_flash.sh` for boards that brown out;
- troubleshooting.

To flash the exact build the original ESP32 runs, by hand:
```sh
cd ~/air-scanner/firmware/esp32-230k
~/venv/bin/esptool --port /dev/ttyUSB0 -b 230400 write-flash --flash-mode dio --flash-freq 40m \
  --flash-size detect 0x1000 bootloader.bin 0x8000 partition-table.bin 0x10000 esp_sdr.bin
```
A backup of the original ESP32's flash is at `~/espsdr-fw/backup-<mac>.bin` on the Pi.

### Prebuilt firmware (`firmware/`)

| Folder | Build |
| --- | --- |
| `esp32` | ESP-SDR `air-scanner-230k` (b680b11), UART 230400 for CH340 boards |
| `esp32-230k` | ESP-SDR 3ab3b65 at 230400 (the build the original ESP32 runs; flat layout for the manual command above) |
| `esp32c5` | `air-scanner-modem`: SDR + SNIFF, CAPSNIFF, SURVEY, ZSURVEY. Native USB, plus UART at 2 Mbaud on pins 11/12. |
| `esp32c3`, `esp32c6`, `esp32s3` | ESP-SDR `air-scanner-230k` (b680b11) |

To rebuild them, run `scripts/build-firmware.sh`. See **[building-firmware.md](building-firmware.md)**.

## USB quirks (ESP32-C5 USB-Serial/JTAG)
- **DTR/RTS:** open the port with DTR/RTS **asserted**. Driving them low resets the chip into download mode.
  `espsdr.ESPSDR` does this for native-USB ports.
- **Resets:** use esptool `--after watchdog-reset`. An RTS reset can leave the chip "waiting for download".
- **Device name:** the node can switch between `ttyACM0` and `ttyACM1` after a reset; the scanner finds it again.
- **Command lines** to the firmware are limited to 127 characters (`modem.survey` splits long channel lists).

## Original ESP32 on a CH340 (Pi 3)
- **Byte loss:** the Pi 3 with a CH340 loses about 50 % of bytes at 460 kbaud or more, hence the 230400-baud build.
- **No reset on open:** opening the port doesn't reset the board, so the client pulses EN through RTS on connect.
- **`tools/hold_reset.py`** holds the board in reset (EN low), so it draws no power and stays silent without being unplugged.

## When a receiver stops answering
- **USB power-cycle:** if a receiver disappears for 60 s, the supervisor power-cycles USB. It won't do this while
  another receiver is working (ganged power), and it stops after 3 tries.
- **Restart:** if the board is present but won't answer (`no SYNC echo`) for 6 reconnects in a row (about
  3 minutes), its scanner worker exits and the supervisor starts a fresh one.
  - That is what cured the 22 Nov – 12 Dec outage: ~1,600 in-process reconnects failed, and a fresh process connected
    first time.
  - The decoder workers also close the inherited serial port now, so a reconnect really closes the tty.
- **By hand:** **Restart its scanner** or **Reset board** on its hardware card; or `sudo systemctl restart airscan-rx`
  (all receivers), then `journalctl -u airscan-rx -f`.
  If it still fails, `tools/c5_log.py` (C5) or a 115200-baud read after an EN reset (ESP32) shows whether the chip boots.

## Other hardware
- **Adafruit PiTFT Plus 3.5":** 480×320, resistive (STMPE610).
  - Display: `fb_hx8357d` on `/dev/fb1`. Touch: `stmpe-ts`.
  - Configuration is described in [install.md](install.md#4-system-configuration-what-installsh-puts-in-place).
- **AirPcap (cace:0102):** ZD1211B + AL2230, 802.11b/g only, no RSSI or I/Q. Works in monitor mode with `zd1211rw`.
  Not used by the scanner.
