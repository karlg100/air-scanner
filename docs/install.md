# Installing and deploying

The reference install is a Raspberry Pi 3 Model B with:
- Raspberry Pi OS Lite (Debian 13 "trixie", 64-bit), hostname `air-scanner`, user `pi` (any user works);
- Python 3.13;
- an Adafruit PiTFT Plus 3.5" (resistive);
- an ESP32-C5 (and optionally an original ESP32) on USB.

A Pi 5 works the same way (tested with NVMe boot); it has more headroom for decoding and a much better USB power budget.

## 1. Base system

1. Flash Raspberry Pi OS Lite. Set the hostname, user and Wi-Fi (or Ethernet, which is better: the Pi's own Wi-Fi is a
   strong transmitter right next to the receivers) in the imager.
2. Use a proper 5.1 V / 2.5 A (Pi 3) or 5 V / 5 A (Pi 5) supply. The Pi 3 on a weak supply browns out the ESP32-C5;
   see [hardware.md](hardware.md#power).

## 2. Install

On the Pi, as your normal user (not root):

```sh
curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash
```

It takes a few minutes on a Pi 5 and longer on a Pi 3, most of it building rtl_433. At the end it checks that the scanner
runs and prints the page's address. It asks for your password if `sudo` needs one. To read the script first, open
[install.sh](../install.sh).

Options go after `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash -s -- --tft
```

| Option | Does |
| --- | --- |
| `--tft` | sets up the Adafruit PiTFT 3.5" touchscreen. The Pi then starts without a desktop, and needs one reboot |
| `--no-tft` | no touchscreen. This is the default for a new install, and it's remembered |
| `--hd-radio` | also builds nrsc5, which decodes HD Radio |
| `--version vX.Y.Z` | installs that release instead of the latest |
| `--branch dev` | installs a development branch |
| `--source DIR` | installs from a checkout on this machine |
| `--force` | goes on when that version is already installed, or while someone is listening or recording |

## 3. Update, go back, remove

Run the same command again to update. Or use the copy on the Pi:

```sh
~/air-scanner/install.sh                # update to the latest release
~/air-scanner/install.sh --status       # installed version, latest release, what's running
~/air-scanner/install.sh --rollback     # the version from before the last update
~/air-scanner/install.sh --uninstall    # remove it; recordings, history and settings stay
~/air-scanner/install.sh --uninstall --purge     # delete those too (asks first)
```

- **An update keeps** everything in `data/` and `logs/`, your `ap_names.json` and `ap_radios.json`, your own plugins, and which
  services you turned off. It doesn't start while someone is listening, following or recording.
- **If the new version doesn't run,** or a receiver that worked before doesn't sweep again within three minutes, the old one is put back. The program files of the last three versions are in
  `~/air-scanner-backups`. The database isn't copied, because it can be several gigabytes. To be safe before a big update, see
  [howto.md](howto.md#back-up-or-move-the-database).
- **Firmware:** an update brings new images but doesn't flash the receivers. The Hardware panel offers that ([flashing.md](flashing.md)).

**Why not a container?** The scanner needs USB receivers that come and go, SPI and GPIO pins, the Bluetooth adapter, the screen, USB power
switching, udev rules and a kernel driver kept away from RTL-SDR dongles. A container would have to run privileged, and the host would still need a script.

### What the installer does

`install.sh` downloads the release and runs its `scripts/install.sh`, which you can also run from a checkout. That script:
- installs the packages: `python3-venv python3-serial uhubctl iw rfkill bluez librtlsdr0 rtl-433`, and for the touchscreen
  `python3-numpy python3-pygame python3-evdev`;
- makes `~/venv` with the packages in `requirements.txt`. The scanner, web server and flasher run in it. The touchscreen app and the
  Bluetooth scan use the system's `python3`;
- builds a current rtl_433 into `~/air-scanner/tools` (`scripts/build-rtl433.sh`, once per version);
- copies the program and `firmware/` to `~/air-scanner`, and removes program files that the new version no longer has;
- installs `systemd/*.service` into `/etc/systemd/system`, rewritten for your user, and enables the new ones. It replaces the two capture
  services from before plugins (`airscan-capture`, `airscan-capture5`) with `airscan-rx`;
- installs the files in [System configuration](#4-system-configuration-what-installsh-puts-in-place), and adds you to `dialout` and `plugdev`.

There's one service for all receivers: `airscan-rx` finds whatever is plugged in (ESP-SDR boards, RTL-SDR dongles,
anything a plugin supports) and runs a scanner for each. Nothing to choose per receiver.

| Service | Runs | Notes |
| --- | --- | --- |
| `airscan-web` | `web.py` on :8080 | always |
| `airscan-rx` | `rxd.py`, plus one `scanner.py` worker per receiver | every receiver: plug and play ([plugins.md](plugins.md)) |
| `airscan-tft` | `tft.py` | PiTFT touchscreen |
| `airscan-ble` | `ble_scan.py` | passive BLE scan on hci0 |
| `airscan-radio-guard` | `radio.sh on` at boot | turns Wi-Fi/Bluetooth back on if the Pi rebooted during "quiet Pi radio" |

**Sudo rule:** the web page restarts two services, power-cycles USB (`uhubctl`) and runs `radio.sh` through `sudo`, and can't type a
password. Raspberry Pi OS asks for one since April 2026, so the installer allows your user exactly those commands in
`/etc/sudoers.d/airscan`. `radio.sh` runs from a copy in `/usr/local/lib/air-scanner` that only root can change. The Bluetooth scan
runs as your user with raw network rights, not as root. The page has no login, so don't open port 8080 to the internet.

## 4. System configuration (what install.sh puts in place)

| File | Purpose |
| --- | --- |
| `system/boot/config.txt.snippet` → `/boot/firmware/config.txt` | with `--tft`: `dtoverlay=pitft35-resistive,rotate=90,speed=32000000,fps=30`. Display `fb_hx8357d` on `/dev/fb1`. |
| `system/modules-load.d/airscan-touch.conf` | with `--tft`: loads `stmpe-ts` (the touch controller doesn't auto-load) |
| `system/journald.conf.d/airscan-persistent.conf` | logs survive reboots (150 MB, 1 month); `journalctl -b -1` shows the previous boot |
| `system/system.conf.d/airscan-watchdog.conf` | systemd drives the BCM2835 hardware watchdog: a frozen Pi reboots in ~15 s |
| `system/udev/90-airscan-sdr.rules`, `system/modprobe.d/airscan-rtlsdr.conf` | let `plugdev` open the receivers; keep the TV driver off RTL-SDR dongles |
| `/etc/sudoers.d/airscan` | the commands the web page may run as root |
| `system/udev/90-airpcap.rules` | optional: binds an AirPcap (cace:0102) to `zd1211rw`. Not used by the scanner. |

The touchscreen is calibrated from the touchscreen itself: MORE → Calibrate touch, or hold the top bar for 3 s.
The calibration is stored in `data/touch_calib.json`.

## 5. First run

1. Plug in the ESP32-C5 (and any other receivers). If it doesn't run ESP-SDR yet, it appears in the web page's hardware
   bar as **New ESP-SDR board?**: choose Identify, then Flash ESP-SDR (see [flashing.md](flashing.md)). Once it runs
   ESP-SDR it becomes a receiver on its own.
2. In the hardware panel, assign bands to receivers (*Bands to scan* pills). By default:
   - Wi-Fi 2.4, DECT and n41 go to the ESP32;
   - Wi-Fi 5 goes to the C5.
   With only a C5, move 2.4 GHz to it.
3. Open `http://air-scanner.local:8080`.

## Deploying changes

For development, from a checkout on another machine (it copies files only: no packages, units or backup):

```sh
scripts/deploy.sh pi@air-scanner.local          # rsync the app to ~/air-scanner and restart what changed
scripts/deploy.sh pi@air-scanner.local --no-restart
```

`deploy.sh` never touches `data/` or `logs/` and never deletes files on the Pi. It restarts:
- `airscan-web` when `index.html`, `ui/`, `web.py` or a module it uses changed;
- `airscan-rx` when scanner-side modules, `receivers/` or `plugins/` changed;
- `airscan-tft` when `tft.py` or `screenctl.py` changed;
- `airscan-ble` when `ble_scan.py` changed.

The page caches nothing (`Cache-Control: no-store`), so a browser reload picks up changes to it.

## A Pi 5 on NVMe: if the drive drops out

Signs: the Pi answers pings, but SSH closes at once and the page says "unable to open database file"; the screen may show
ext4 errors. The log just stops, because there was nothing left to write to. Only a power cycle brings it back. It happened
here after 21 hours with an EDILOCA EN680E behind a PCIe switch (a two-slot adapter). Turning off PCIe and NVMe power saving
is the usual fix: add this to the end of the one line in `/boot/firmware/cmdline.txt`, then reboot:

```
nvme_core.default_ps_max_latency_us=0 pcie_aspm=off
```

If it still happens, reseat the drive and its ribbon cable, then try another drive.

## Data and backups

Everything recorded lives in `~/air-scanner/data/`:

| Path | Contents |
| --- | --- |
| `airscan.db` | sweeps, metrics, decodes, surveys, events, settings. About 1.8 GB at 14 days with 2.4 + 5 GHz. |
| `iqdwell/` | the newest 40 I/Q captures made on the web page and the newest 20 made by programs (SigMF + analysis JSON) |
| `iq/` | old bench captures from 18 Nov (numpy) |
| `tft_state.json`, `touch_calib.json` | touchscreen state and calibration |

Retention is set by `AIRSCAN_KEEP_DAYS` (default 14). To copy the database while it's in use:
`sqlite3 airscan.db ".backup /path/backup.db"`, or stop the services first.
