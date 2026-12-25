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
3. `sudo apt update && sudo apt full-upgrade`

## 2. Packages

```sh
sudo apt install -y git python3-venv python3-numpy python3-pygame python3-evdev python3-serial \
                    uhubctl iw rfkill bluez librtlsdr0 rtl-433   # the last two: RTL-SDR dongles and rtl_433 decoding (install.sh adds them)
python3 -m venv ~/venv
~/venv/bin/pip install -r requirements.txt     # numpy, pyserial, esptool
```

Which interpreter runs what:
- **`~/venv`:** the scanner, the web server and the flasher.
- **System `python3`:** the touchscreen app (pygame and evdev from apt) and the BLE scanner (standard library only, runs as root).

## 3. Application

```sh
git clone https://github.com/karlg100/air-scanner.git ~/air-scanner-src
~/air-scanner-src/scripts/install.sh            # add --no-tft if there's no touchscreen; copies the app to ~/air-scanner, installs units and system config
```

`scripts/install.sh` is idempotent. It:
- copies the application files and `firmware/` to `~/air-scanner` (data and logs are left alone);
- leaves any existing `ap_names.json` / `ap_radios.json` alone. Neither is needed: your access points are found
  automatically and you name them on the web page ([user-guide.md](user-guide.md#your-networks));
- builds a current rtl_433 into `~/air-scanner/tools` (`scripts/build-rtl433.sh`, about a minute, once per version). `deploy.sh`
  doesn't; run that script on the Pi yourself after an update that changes it;
- installs `systemd/*.service` into `/etc/systemd/system` and rewrites `/home/pi` and `User=pi` to the current user;
  replaces the two capture services from before plugins (`airscan-capture`, `airscan-capture5`) with `airscan-rx`;
- installs the files under `system/`: the touch-driver module, persistent journald, the hardware watchdog, udev rules
  (receivers for `plugdev`, AirPcap) and the RTL-SDR TV-driver blacklist; adds the user to `dialout` and `plugdev`;
- adds the PiTFT overlay to `/boot/firmware/config.txt` if it isn't there (a reboot is needed);
- sets the boot target to `multi-user` (no desktop competing for the screen or RAM);
- enables the services.

There's one service for all receivers: `airscan-rx` finds whatever is plugged in (ESP-SDR boards, RTL-SDR dongles,
anything a plugin supports) and runs a scanner for each. Nothing to choose per receiver.

| Service | Runs | Notes |
| --- | --- | --- |
| `airscan-web` | `web.py` on :8080 | always |
| `airscan-rx` | `rxd.py`, plus one `scanner.py` worker per receiver | every receiver: plug and play ([plugins.md](plugins.md)) |
| `airscan-tft` | `tft.py` | PiTFT touchscreen |
| `airscan-ble` | `ble_scan.py` (root) | passive BLE scan on hci0 |
| `airscan-radio-guard` | `radio.sh on` at boot | turns Wi-Fi/Bluetooth back on if the Pi rebooted during "quiet Pi radio" |

**Passwordless sudo:** the web page restarts services, power-cycles USB (`uhubctl`) and runs `radio.sh` through `sudo`. On
Raspberry Pi OS the first user already has NOPASSWD sudo. With another user, add a sudoers rule for those commands.

## 4. System configuration (what install.sh puts in place)

| File | Purpose |
| --- | --- |
| `system/boot/config.txt.snippet` → `/boot/firmware/config.txt` | `dtoverlay=pitft35-resistive,rotate=90,speed=32000000,fps=30`. Display `fb_hx8357d` on `/dev/fb1`. |
| `system/modules-load.d/airscan-touch.conf` | loads `stmpe-ts` (the touch controller doesn't auto-load) |
| `system/journald.conf.d/airscan-persistent.conf` | logs survive reboots (150 MB, 1 month); `journalctl -b -1` shows the previous boot |
| `system/system.conf.d/airscan-watchdog.conf` | systemd drives the BCM2835 hardware watchdog: a frozen Pi reboots in ~15 s |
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

From a checkout on another machine:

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
