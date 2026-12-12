# Building the firmware images

The images in `firmware/` are built from the ESP-SDR fork,
[github.com/karlg100/esp-sdr](https://github.com/karlg100/esp-sdr). Its branches:

| Branch | Used for | Contents |
| --- | --- | --- |
| `air-scanner-modem` | `firmware/esp32c5` | ESP-SDR plus the modem layer (SNIFF, CAPSNIFF, SURVEY, ZSURVEY). Native USB, plus UART at 2 Mbaud on pins 11/12. |
| `air-scanner-230k` | `firmware/esp32`, `esp32c3`, `esp32c6`, `esp32s3` | ESP-SDR with the UART at 230400 baud (a Pi 3 with a CH340 loses bytes faster than that) |
| `modem-layer` | not used here | the clean modem-layer branch intended for upstream |

The firmware's serial protocol is documented in `docs/modem.md` in the fork.

## One command

```sh
scripts/build-firmware.sh                 # ESP32-C5 (the default)
scripts/build-firmware.sh esp32 esp32c5   # several chips
```

For each chip, the script:
1. clones the fork to `../esp-sdr` if it isn't there (or uses `ESPSDR_DIR`) and fast-forwards the right branch;
2. reads the ESP-IDF commit the fork pins in `firmware-targets.json` (currently `25fe69f9…`);
3. uses `IDF_PATH` if set; otherwise clones ESP-IDF to `~/esp/esp-idf`, checks out that commit and runs
   `install.sh <chip>` (the first run downloads the toolchain and takes a while);
4. runs `idf.py -B build-<chip> -DIDF_TARGET=<chip> build`;
5. copies `esp_sdr.bin`, the bootloader, the partition table and `flash_args` into `firmware/<chip>/` and writes
   `VERSION` (branch, commit, chip and date).

| Variable | Default | Meaning |
| --- | --- | --- |
| `ESPSDR_DIR` | `../esp-sdr` | checkout of the fork |
| `ESPSDR_BRANCH` | per chip, as above | build every chip from this branch instead |
| `IDF_PATH` | `~/esp/esp-idf` (cloned) | an existing ESP-IDF checkout. It's switched to the pinned commit. |
| `JOBS` | CPU count | parallel compile jobs |

Works on Linux and macOS. On the Pi 3 it works, but slowly (about an hour for a first build). A laptop is quicker; copy
the folder over or commit it.

## By hand

```sh
git clone https://github.com/karlg100/esp-sdr.git && cd esp-sdr
git checkout air-scanner-modem
. ~/esp/esp-idf/export.sh                  # ESP-IDF at the commit in firmware-targets.json
idf.py -B build-esp32c5 -DIDF_TARGET=esp32c5 build
cp build-esp32c5/esp_sdr.bin build-esp32c5/flash_args ../air-scanner/firmware/esp32c5/
cp build-esp32c5/bootloader/bootloader.bin ../air-scanner/firmware/esp32c5/bootloader/
cp build-esp32c5/partition_table/partition-table.bin ../air-scanner/firmware/esp32c5/partition_table/
```

Then update `firmware/esp32c5/VERSION`.

## After a build

1. **Flash a test board:** `scripts/flash.py flash --port … --fw-dir firmware` on the Pi, or `scripts/flash-esptool.sh`
   elsewhere ([flashing.md](flashing.md)).
2. **Check it answers:**
   - `tools/c5_talk.py PORT` (SYNC, INFO, CAPS);
   - for the modem layer, `tools/modem_test.py PORT` and `tools/zsurvey_test.py PORT`.
3. **Commit** the folder, with the fork commit in the message. Tagged releases attach every `firmware/esp32*` folder as
   a zip.

Binaries aren't byte-identical between builds (they embed build times), so compare `VERSION` and test on hardware
rather than diffing `.bin` files.
