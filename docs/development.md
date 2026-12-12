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

Add a dated section to [CHANGELOG.md](../CHANGELOG.md) before tagging.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main` and `dev`, on pull requests and on `v*` tags, with Python 3.11 and
3.13 (Pi OS trixie ships 3.13). It runs:

| Step | Checks |
| --- | --- |
| compileall | every `.py` file in the repo compiles |
| pyflakes | no undefined names or other real errors (style warnings are ignored) |
| shellcheck | `scripts/*.sh`, `tools/*.sh` and `radio.sh` at warning level |
| pytest | the unit tests in `tests/` |
| systemd | every unit has an `ExecStart` |

## Tests

```sh
pip install -r requirements.txt pytest
pytest -q tests
```

The tests need only numpy, and no hardware:

| File | Covers |
| --- | --- |
| `test_bands.py` | band grids, which receiver supports which band, sweep plans, the C5's 19 LOs, band assignment |
| `test_iqanalyse.py` | synthetic Bluetooth, chirp and OFDM bursts classify correctly; pure noise gives no bursts; SigMF round trip |
| `test_phy154.py` | a synthetic 802.15.4 frame at 8 MS/s decodes with a valid FCS; MAC header parsing |
| `test_modem.py` | grouping Zigbee/Thread PANs from survey results |
| `test_repo.py` | markdown links resolve, the page's script parses (`node --check`), no secrets are committed, firmware folders are complete |

New decoders should come with a synthetic-signal test like the ones in `test_iqanalyse.py` and `test_phy154.py`.

## Running the page without a Pi

`tools/api_snapshot.py` saves every API response the page needs into one JSON file. `tools/snapshot_server.py` serves
`index.html` against that file, so you can work on the UI on a laptop:

```sh
# on the Pi
~/venv/bin/python ~/air-scanner/tools/api_snapshot.py /tmp/snap.json
# on the laptop
scp karlg@air-scanner.local:/tmp/snap.json tools/snap.json
python tools/snapshot_server.py tools/snap.json --port 8099    # then open http://localhost:8099
```

`tools/snap.json` is in `.gitignore`: a snapshot contains your neighbours' network names.

## Screenshots

The images in `docs/images/` are made by `tools/screenshots.py`, from a snapshot:

```sh
pip install playwright pygame && playwright install chromium
python tools/screenshots.py tools/snap.json --out docs/images
```

- **Clock:** it freezes the browser clock at the snapshot's time, so "last 1 h" windows match the data.
- **Privacy:** it replaces every SSID with Network-A, -B… and every MAC address with a made-up `02:00:00:…` address,
  and blurs the Bluetooth device list. `--raw` turns that off, for local use only.
- **Touchscreen:** the touchscreen image comes from `tft.py` itself, rendered off-screen (`SDL_VIDEODRIVER=dummy`,
  `AIRSCAN_TFT_OUT=png:`).

Before committing new screenshots, check them for anything you don't want public.

## Code layout

[architecture.md](architecture.md) covers the processes, modules, database tables, configuration keys and environment
variables. [tools.md](tools.md) lists the bench-test scripts.
