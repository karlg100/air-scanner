# Development

## Branches and releases

- **`main`** is what runs on the Pi. Every commit on `main` should be deployable.
- **`dev`** is where new work goes. Merge it into `main` (or open a pull request from `dev` to `main`) once it has been
  tested on the Pi.
- **Releases** are tags `vMAJOR.MINOR.PATCH` on `main`. Pushing a tag runs CI. If the tests pass, the workflow creates a
  GitHub release with generated notes, and attaches each `firmware/esp32*` folder as `esp-sdr-<chip>.zip`.

```sh
git checkout dev && git pull
# … work, commit …
git push                                   # CI runs on dev
git checkout main && git merge --ff-only dev && git push
git tag -a v1.1.0 -m "v1.1.0" && git push origin v1.1.0
```

`install.sh` installs the latest release that isn't marked as a pre-release, so a new release reaches users as soon as it's published.

Add a dated section to [CHANGELOG.md](../CHANGELOG.md) before tagging.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main` and `dev`, on pull requests and on `v*` tags, with Python 3.11 and
3.13 (Pi OS trixie ships 3.13). It runs:

| Step | Checks |
| --- | --- |
| compileall | every `.py` file in the repo compiles |
| pyflakes | no undefined names or other real errors (style warnings are ignored) |
| shellcheck | `install.sh`, `scripts/*.sh`, `tools/*.sh` and `radio.sh` at warning level |
| pytest | the unit tests in `tests/` |
| systemd | every unit has an `ExecStart` |
| installer | `tests/installer.sh` on fresh x86 and ARM machines: install, update, a broken update, roll back, uninstall |

`.github/workflows/channels.yml` rebuilds the police, fire and EMS channel list ([channel-list.md](channel-list.md)) at
09:17 UTC on the 3rd of each month and replaces the one commit on the `data` branch. GitHub runs schedules only from the
default branch, so changes to it take effect once they're on `main`. **Actions → Channel list → Run workflow** starts it by
hand. GitHub turns schedules off in a public repository after 60 days without activity; the same page turns it back on.

## Tests

```sh
pip install -r requirements.txt pytest
pytest -q tests
```

The tests need the packages in `requirements.txt`, a C compiler for the fake librtlsdr, and no hardware. Those that need
`rtl_433` or its test recording are skipped without them. The main files:

| File | Covers |
| --- | --- |
| `test_bands.py` | band grids, which receiver supports which band, sweep plans, the C5's 19 LOs, band assignment |
| `test_iqanalyse.py` | synthetic Bluetooth, chirp and OFDM bursts classify correctly; pure noise gives no bursts; SigMF round trip |
| `test_phy154.py` | a synthetic 802.15.4 frame at 8 MS/s decodes with a valid FCS; MAC header parsing |
| `test_datamodes.py` | the data decoders (APRS, AIS, SAME, RS41, POCSAG, FLEX, LoRa) on simulated transmissions in noise, and their listeners |
| `test_modem.py` | grouping Zigbee/Thread PANs from survey results |
| `test_repo.py` | markdown links resolve, the page's scripts parse (`node --check`), no secrets or site-specific files are committed, firmware folders are complete, `deploy.sh` restarts every service that uses a changed module |
| `test_plugins.py` | plugin registry, host-side spectra, the generic sweep plan, the simulated receiver, the generic classifier, a drop-in plugin adding a band, classifier and decoder |
| `test_rtlsdr.py` | the RTL-SDR plugin's ctypes binding against a fake librtlsdr (`fake_librtlsdr.c`, compiled during the test) |
| `test_supervisor.py` | end to end: the supervisor with two emulated ESP-SDR boards (`esp_emulator.py`, on pseudo-terminals) and a fake RTL-SDR; ids, band assignment, sweeps at the right frequencies, the command queue |
| `test_catalogue.py` | the band catalogue, 902–928 MHz detectors, the rtl_433 rotation |
| `test_channels.py` | Police & Fire: the FCC list builder, finding agencies, ranges, activity (all data invented) |
| `test_follow.py` | follow mode against a simulated band: voices with tones, a digital channel, noise |
| `test_walkies.py` | walkie-talkie channels, CTCSS and DCS codes, scanning by code, recordings and their limits, the page's requests |
| `test_timeshare.py` | time shares: every job gets its part, no catching up, the record of what was done, the settings, the scanner following them |
| `test_audio.py`, `test_imaging.py` | demodulators, weather fax and SSTV from synthetic signals |
| `test_decoded.py` | decoded data: storing, grouping, history, and the names it gives signals |
| `test_digital.py` | P25 and DMR calls made by `radio_tx.py`: error correction, speech codec, weak signals, encryption, call log |
| `test_unknowns.py`, `test_unknowns_mcp.py` | unknown signals: cases, captures, decoding, learned classifiers; the whole route over MCP against a simulated scanner |
| `test_mcp.py` | the MCP server over HTTP and stdio, against a simulated scanner |

New decoders should come with a synthetic-signal test like the ones in `test_iqanalyse.py` and `test_phy154.py`.

## Running without hardware

The simulated receiver plugin makes the whole system run on a laptop: supervisor, workers, web page.

```sh
export AIRSCAN_DB=/tmp/airscan.db AIRSCAN_SIM=1 AIRSCAN_DRIVERS=sim
python3 rxd.py &          # finds "Simulated receiver 0" (sim0), gives it the sub-GHz bands, starts a worker
python3 web.py            # http://localhost:8080
```

`tests/esp_emulator.py` can add emulated ESP-SDR boards to that (see `tests/test_supervisor.py` for the environment
variables), and `tests/fake_librtlsdr.c` a fake RTL-SDR.

## Running the page without a Pi

`tools/demo_db.py` makes a database of made-up sweeps, networks, sensors and events from three receivers. With `--live` it
keeps adding sweeps, so the page behaves as on a running scanner:

```sh
python tools/demo_db.py /tmp/demo/airscan.db --live &          # takes a few seconds before it's ready
AIRSCAN_DB=/tmp/demo/airscan.db AIRSCAN_HTTP_PORT=8099 python web.py     # then open http://localhost:8099
```

The page is `index.html` and the files in `ui/`: edit one and reload.

## Screenshots

`tools/screenshots.py` makes the page's images in `docs/images/` from that demo database, so nobody's real networks are in them:

```sh
pip install playwright && playwright install chromium
python tools/screenshots.py --out docs/images
```

The touchscreen's image comes from `tft.py` itself, rendered off-screen (`SDL_VIDEODRIVER=dummy`, `AIRSCAN_TFT_OUT=png:`,
`AIRSCAN_API=http://localhost:8099/`).

## Code layout

[architecture.md](architecture.md) covers the processes, modules, database tables, configuration keys and environment
variables. [tools.md](tools.md) lists the bench-test scripts.
