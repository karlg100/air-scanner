# Hardware

## Receivers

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

## Flashing ESP-SDR

Plug a board into the Pi. It appears in the web hardware bar (and on the touchscreen) as **New ESP32?**.
- **Detection:** Espressif native USB (`303a:*`), or a CH340/CH9102, CP210x or FTDI bridge. The scanners' own ports are
  never touched.
- **Identify:** `esptool flash-id` reads the chip, MAC and flash size. A gentle ESP-SDR probe follows: SYNC/INFO
  without toggling DTR/RTS, accepting `ESP32SDR` or `C5SDR` replies.
- **Flash ESP-SDR** (second tap to confirm):
  - writes `firmware/<chip>/` using that build's `flash_args`, with a progress bar on both screens;
  - native-USB boards get 64 KB pieces, each verified and retried up to 5 times, without esptool's stub (a failed stub
    start wedges the C5 until it's power-cycled);
  - it finishes with a watchdog reset, plus a second one if the board doesn't answer (the first boot after a chunked
    flash often stays silent);
  - logs go to `logs/esp-<serial>-{identify,flash}.log`, and a failed flash stays visible.
- **Ignore** stops the prompts for that board (`meta.esp_ignored`).
- **Manual flashing:**
  - C5: `tools/chunk_flash.sh [app.bin]`. Stop `airscan-capture5` first, or `touch /tmp/airscan-flash.lock`.
  - Original ESP32:
    ```sh
    cd ~/air-scanner/firmware/esp32-230k
    ~/venv/bin/esptool --port /dev/ttyUSB0 -b 230400 write-flash --flash-mode dio --flash-freq 40m \
      --flash-size detect 0x1000 bootloader.bin 0x8000 partition-table.bin 0x10000 esp_sdr.bin
    ```
  - A backup of the original ESP32's flash is at `~/espsdr-fw/backup-30c9223913c8.bin` on the Pi.

### Prebuilt firmware (`firmware/`)

| Folder | Build |
| --- | --- |
| `esp32` | ESP-SDR `air-scanner-230k` (b680b11), UART 230400 for CH340 boards |
| `esp32-230k` | ESP-SDR 3ab3b65 at 230400 (the build the original ESP32 runs; flat layout for the manual command above) |
| `esp32c5` | `air-scanner-modem`: SDR + SNIFF, CAPSNIFF, SURVEY, ZSURVEY. Native USB, plus UART at 2 Mbaud on pins 11/12. |
| `esp32c3`, `esp32c6`, `esp32s3` | ESP-SDR `air-scanner-230k` (b680b11) |

**Building firmware:** from the fork, using ESP-IDF at the commit pinned in `firmware-targets.json` (25fe69f):
```sh
idf.py -B build-esp32c5 -DIDF_TARGET=esp32c5 build
```
Copy `build-<chip>/esp_sdr.bin`, `bootloader/bootloader.bin`, `partition_table/partition-table.bin` and `flash_args`
into `firmware/<chip>/`, and update `VERSION`.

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
- **USB power-cycle:** if the port disappears for 60 s, the scanner power-cycles USB. It won't do this while the other
  receiver is working (ganged power), and it stops after 3 tries.
- **Restart:** if the port is present but the board won't answer (`no SYNC echo`) for 6 reconnects in a row (about
  3 minutes), the scanner exits and systemd restarts it.
  - That is what cured the 22 Nov – 12 Dec outage: ~1,600 in-process reconnects failed, and a fresh process connected
    first time.
  - The decoder workers also close the inherited serial port now, so a reconnect really closes the tty.
- **By hand:** `sudo systemctl restart airscan-capture` (or `airscan-capture5`), then `journalctl -u airscan-capture -f`.
  If it still fails, `tools/c5_log.py` (C5) or a 115200-baud read after an EN reset (ESP32) shows whether the chip boots.

## Other hardware
- **Adafruit PiTFT Plus 3.5":** 480×320, resistive (STMPE610).
  - Display: `fb_hx8357d` on `/dev/fb1`. Touch: `stmpe-ts`.
  - Configuration is described in [install.md](install.md#4-system-configuration-what-installsh-puts-in-place).
- **AirPcap (cace:0102):** ZD1211B + AL2230, 802.11b/g only, no RSSI or I/Q. Works in monitor mode with `zd1211rw`.
  Not used by the scanner.
