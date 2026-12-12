# Tools (`tools/`)

Bench tests and debugging helpers. Most talk straight to a receiver, so **stop that receiver's capture service first**
(`sudo systemctl stop airscan-capture5`), or for the C5 create `/tmp/airscan-flash.lock`. Run them on the Pi from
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
| **Measurements** | |
| `c5_gain.py PORT` | Floor, mean and peak against gain at several LOs (how the C5's gain of 65 was chosen) |
| `c5_mirror.py`, `c5_mirror2.py` | Is the on-chip FFT mirrored? (Correlates SPEC with the PSD of raw I/Q.) |
| `w5_shape.py` | 5 GHz response across each 40 MHz tuning, from stored sweeps |
| `compare_rx.py` | ESP32 vs C5 sweep throughput, from stored sweeps |
| `dbm_cal_test.py` | Prototype of the dBm calibration (noise floor and beacon methods) |
| **Decoder development** | |
| `iq_grab.py` | Grab raw captures to `data/iq/` (stop airscan-capture first) |
| `time_analysis.py` | Time the decoders on stored captures |
| **UI** | |
| `api_snapshot.py OUT.json` | Save every API response the page needs into one file, for rendering the page elsewhere |
| `snapshot_server.py SNAP.json [--port N]` | Serve `index.html` against a snapshot, so the page runs on a laptop |
| `screenshots.py SNAP.json --out DIR` | Make the README screenshots, with neighbours' names and MACs anonymised ([development.md](development.md#screenshots)) |
| `tft_esp_test.py` | Render the touchscreen's new-board dialogs without hardware |
| **experiments/** | Early one-off scripts (`t_ext.py`: first DECT/n41 look; `t_mirror3.py`: mirror test), kept for reference |

Flashing and firmware-build scripts are in `scripts/`; see [flashing.md](flashing.md) and
[building-firmware.md](building-firmware.md).

Paths: some older tools hard-code `/home/karlg/air-scanner`. Adjust them on another install.
