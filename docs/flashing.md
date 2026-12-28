# Flashing ESP-SDR

Every receiver runs ESP-SDR, a receive-only firmware. The repository ships prebuilt images in `firmware/<chip>/`, and
each [release](https://github.com/karlg100/air-scanner/releases) attaches them as zip files. There are four ways to put
an image on a board. Pick the first one that fits:

| Method | Where it runs | Best for |
| --- | --- | --- |
| [Web page](#1-from-the-web-page) | the Pi, from any browser | normal use: plug in a board, tap twice |
| [`scripts/flash.py`](#2-scriptsflashpy-on-the-pi) | the Pi (or any Linux box), command line | the same flasher without the page; scripting |
| [`scripts/flash-esptool.sh`](#3-scriptsflash-esptoolsh-on-a-mac-linux-or-wsl) | macOS, Linux, WSL | flashing a board on a laptop before plugging it into the Pi |
| [`tools/chunk_flash.sh`](#4-recovery-tools-chunk_flashsh) | the Pi | a C5 that browns out halfway through a write |

## Which image?

| Board | Folder | Firmware |
| --- | --- | --- |
| Seeed XIAO ESP32-C5 (native USB) | `esp32c5` | `air-scanner-modem`: SDR plus the modem layer (SNIFF, CAPSNIFF, SURVEY, ZSURVEY). **Use this for the 5 GHz receiver.** |
| Original ESP32 on a CH340/CP210x bridge | `esp32` | `air-scanner-230k`: UART at 230400 baud, which a Pi 3 with a CH340 can keep up with |
| Original ESP32, the exact build `sdr24` runs | `esp32-230k` | flat layout (no `flash_args`); only for the manual command in [hardware.md](hardware.md#flashing-esp-sdr) |
| ESP32-C3, -C6, -S3 | `esp32c3`, `esp32c6`, `esp32s3` | `air-scanner-230k`. Untested as scanners, but they flash and answer SYNC. |

Each folder holds `esp_sdr.bin`, `bootloader/bootloader.bin`, `partition_table/partition-table.bin`, `flash_args` (the
offsets and flash settings from the build) and `VERSION` (branch, commit and build date). To make new images, see
[building-firmware.md](building-firmware.md).

## 1. From the web page

1. Plug the board into the Pi. Within a few seconds the hardware bar shows **New ESP32?** (the touchscreen shows the
   same prompt).
2. Choose **Identify**. esptool reads the chip, MAC and flash size, then a gentle SYNC/INFO probe checks whether
   ESP-SDR is already running.
3. Choose **Flash ESP-SDR**, then tap again to confirm. A progress bar appears on both screens.
4. When it finishes, the board answers as `ESP32SDR` or `C5SDR` and becomes a receiver by itself: the supervisor
   starts a scanner for it and gives it the bands it hears that nobody else sweeps (*Bands to scan* changes that).

What happens underneath (the `esp_sdr` plugin, run by the supervisor; the board's scanner is stopped for the job and
started again afterwards, the other receivers keep scanning):
- **Native USB (C3/C5/C6/S3):** 64 KB pieces, each verified and retried up to 5 times, written without esptool's stub,
  then a watchdog reset (a second one if the board stays quiet).
- **CH340/CP210x boards:** an ordinary esptool write at 460800 baud with a hard reset.
- **Logs** go to `~/air-scanner/logs/esp-<serial>-identify.log` and `-flash.log`. A failed flash stays on screen until
  dismissed.
- **Ignore** hides the prompt for that board for good (stored in `meta.esp_ignored`).

A board that's already a receiver has **Re-flash ESP-SDR** and **Reset board** on its own card.

## 2. `scripts/flash.py` on the Pi

The same code as the web page (`espflash.py`), from the command line. It needs a checkout of this repository:

```sh
git clone https://github.com/karlg100/air-scanner.git ~/air-scanner-src && cd ~/air-scanner-src
~/venv/bin/python scripts/flash.py list                        # boards that look like an ESP32
~/venv/bin/python scripts/flash.py identify --port /dev/ttyACM0
~/venv/bin/python scripts/flash.py flash --port /dev/ttyACM0   # asks before writing
```

| Option | Meaning |
| --- | --- |
| `--port P` | the board to use. Without it, the only candidate is used, or the command lists them and stops. |
| `--yes` | don't ask before flashing |
| `--stop-services` | if the supervisor (`airscan-rx`) has the board open, stop it for the flash and start it again afterwards (sudo; every receiver pauses meanwhile; the web page's button doesn't need this) |
| `--fw-dir DIR` | another firmware folder, e.g. one you just built |

Example: reflash the C5 receiver in place with a fresh build.

```sh
~/venv/bin/python scripts/flash.py flash --port /dev/ttyACM0 --stop-services --fw-dir ~/air-scanner-src/firmware
```

## 3. `scripts/flash-esptool.sh` on a Mac, Linux or WSL

Plain esptool. No Pi needed.

```sh
pip install esptool                      # esptool 5 or newer
scripts/flash-esptool.sh /dev/cu.usbmodem1101          # macOS, chip detected automatically
scripts/flash-esptool.sh /dev/ttyUSB0 esp32            # Linux, chip given
```

- **Port names:**
  - macOS: `ls /dev/cu.*` (native USB shows as `usbmodem…`, a CH340 as `wchusbserial…` or `usbserial…`).
  - Linux: `ls /dev/ttyACM* /dev/ttyUSB*`.
  - Windows: use WSL with [usbipd](https://learn.microsoft.com/windows/wsl/connect-usb), or run esptool directly
    with the offsets from `flash_args`.
- **Flags:** the script uses `firmware/<chip>/flash_args`, so offsets and flash settings always match the build.
  Native-USB chips are written with `--no-stub` and finish with a watchdog reset. The original ESP32 gets 460800 baud
  and a hard reset.
- **If the chip can't be detected,** hold **BOOT** while plugging the board in, then run the script again.

## 4. Recovery: `tools/chunk_flash.sh`

For a C5 on weak USB power (a Pi 3 with everything plugged in) that drops off the bus halfway through a write. It writes
the bootloader, the partition table and then the app in 64 KB pieces, retrying each up to 5 times and finding the board
again if it re-enumerates.

```sh
# switch the C5 off on its hardware card first (its scanner lets go of the port), or: sudo systemctl stop airscan-rx
~/air-scanner/tools/chunk_flash.sh            # optional argument: another app .bin
~/venv/bin/python -m esptool --chip esp32c5 --port /dev/ttyACM0 --after watchdog-reset run
# switch it back on (or: sudo systemctl start airscan-rx)
```

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Failed to connect` / `No serial data received` | Hold **BOOT**, tap **RESET** (or plug in while holding BOOT), release BOOT, retry. |
| C5 stuck "waiting for download" after a flash | Reset with `esptool --after watchdog-reset run`, not RTS. A failed stub start can need a power-cycle (unplug). |
| Flash stops at random percentages; the port vanishes and comes back | Brown-out. Use a powered hub or a better supply ([hardware.md](hardware.md#power)), switch the other receiver off, or use `chunk_flash.sh`. |
| Board flashed but the scanner says `no SYNC echo` | Wrong image for the link: a CH340 board needs the 230400-baud `esp32` build. Check the boot log: `tools/c5_log.py PORT` (C5) or 115200 baud after a reset (ESP32). |
| `Permission denied` on the port | Add yourself to `dialout` (`sudo usermod -aG dialout $USER`, then log in again). |
| Port busy | A receiver's scanner has it. Flash from the web page, switch the receiver off on its card, or use `--stop-services`. |
