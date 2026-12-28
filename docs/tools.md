# Tools (`tools/`)

Bench tests and debugging helpers. Most talk straight to a receiver, so **switch that receiver off on its hardware
card first** (its scanner lets go of the port), or `sudo systemctl stop airscan-rx`. Run them on the Pi from
`~/air-scanner` with `~/venv/bin/python tools/<name>`.

| Tool | What it does |
| --- | --- |
| **Receiver access** | |
| `c5_talk.py PORT` | SYNC / INFO / CAPS on a C5 without resetting it |
| `c5_cmds.py PORT 'CMD\|END' …` | Send firmware commands in turn and summarise each reply, e.g. `"ZSURVEY 400 25\|ZSURVEYEND"` |
| `c5_listen.py` | Open the C5's USB-Serial/JTAG without resetting it and print what it says |
| `c5_log.py PORT [secs]` | Read a C5's boot log without resetting it, then SYNC/INFO |
| `c5_boot.py` | Reset a C5 into normal boot and print its output |
| `c5_catch.py` | Grab output from a board that keeps re-enumerating (reopens `/dev/ttyACM*` as soon as it appears) |
| `hold_reset.py PORT` | Hold a CH340/CP210x ESP32 in reset (EN low) for as long as it runs, e.g. under `systemd-run --unit=esp32-hold-reset` |
| `chunk_flash.sh [APP]` | Flash ESP-SDR onto a C5 in 64 KB verified pieces (for boards that brown out mid-write) |
| **Firmware feature tests** | |
| `c5_sniff_test.py` | SNIFF: SDR before, sniff 2.4 + 5 GHz channels, SDR after |
| `capsniff_test.py` | CAPSNIFF: raw I/Q while the modem decodes; burst ↔ frame timing |
| `modem_test.py PORT` | One full SURVEY through `modem.survey`, printing networks per channel |
| `zsurvey_test.py PORT [ms]` | ZSURVEY on channels 11–26, then checks that Wi-Fi SURVEY still works afterwards |
| `record_test.py PORT` | The C5's gap-free recorder on the board, step by step (USB, SPI, stress, wide) |
| `hop_test.py PORT F1 F2` | Two-frequency recording on a C5, tried on a link that uses two 5 GHz frequencies in turn |
| `spi_capture_test.py PORT` | An original ESP32's SPI wires ([esp32-spi.md](esp32-spi.md)) |
| **Measurements** | |
| `c5_gain.py PORT` | Floor, mean and peak against gain at several LOs (how the C5's gain of 65 was chosen) |
| `c5_mirror.py`, `c5_mirror2.py` | Is the on-chip FFT mirrored? (Correlates SPEC with the PSD of raw I/Q.) |
| `w5_shape.py` | 5 GHz response across each 40 MHz tuning, from stored sweeps |
| `lightning_check.py` | Replay a raw recording through the lightning detector, with and without simulated flashes ([lightning.md](lightning.md)) |
| `fm_check.py FILE …` | A raw FM recording: is it gap-free, how strong are its stations, what does RDS say |
| `air24_check.py FILE` | Bluetooth and Zigbee in a 2.4 GHz recording without gaps, on another computer |
| `compare_rx.py` | ESP32 vs C5 sweep throughput, from stored sweeps |
| `dbm_cal_test.py` | Prototype of the dBm calibration (noise floor and beacon methods) |
| **Decoder development** | |
| `iq_grab.py` | Grab raw captures to `data/iq/` (switch the ESP32 off on its card first) |
| `time_analysis.py` | Time the decoders on stored captures |
| **UI** | |
| `demo_db.py DB [--hours N] [--live]` | A database of made-up sweeps and networks, to run the page without a Pi ([development.md](development.md#running-the-page-without-a-pi)) |
| `screenshots.py --out DIR` | Make the README's screenshots of the page from that demo database |
| `tft_esp_test.py` | Render the touchscreen's new-board dialogs without hardware |
| **experiments/** | Early one-off scripts (`t_ext.py`: first DECT/n41 look; `t_mirror3.py`: mirror test), kept for reference |

Flashing and firmware-build scripts are in `scripts/`; see [flashing.md](flashing.md) and
[building-firmware.md](building-firmware.md).


