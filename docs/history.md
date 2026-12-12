> **Build log, kept verbatim.** This is the original chronological README from 18–20 Nov 2026. Paths such as `src/`
> refer to the old Mac folder layout. The current documentation is in [README.md](../README.md) and the rest of `docs/`.

# ESP Air Scanner — build log (Nov 2026)

> The original development log, kept as written. For current documentation start at the [README](../README.md); paths like `src/` and `~/air-scanner` below refer to the deployment at the time.


2.4 GHz spectrum scanner: Raspberry Pi 3 (`karlg@air-scanner.local`) + an original ESP32
(CH340 USB-serial) running ESP-SDR, which exposes the ESP32 radio's raw I/Q / on-chip FFT.

**Web UI:** http://air-scanner.local:8080 — live spectrum, waterfall (15 min – 7 days), per-channel noise floor for 1/6/11.

## How it works
- `scanner.py` (systemd `airscan-capture`): tunes LO 2425 and 2450 MHz (both in the gaps between
  channels 1/6/11), runs the on-chip FFT (80 MS/s, 256 bins = 0.3125 MHz) for 400 ms mean + 400 ms
  max-hold at each, stitches 2398–2486 MHz. One sweep ≈ 2 s, ~875 FFTs. Stored in
  `~/air-scanner/data/airscan.db` (SQLite, 14-day retention, ~40 MB/day).
- Per channel it records floor (10th percentile of the centre 16 MHz), average level, and peak.
- `web.py` (systemd `airscan-web`): serves `index.html` and JSON (`/api/meta`, `/api/latest`,
  `/api/waterfall?seconds=&rows=&kind=max|mean`, `/api/metrics?seconds=&buckets=`).
- Levels are **relative dB at fixed manual gain 60** (not dBm). Change with `AIRSCAN_GAIN` in the unit file.

## Quirks found (and handled)
1. **Pi 3 + CH340 drops ~50% of bytes at ≥460 kbaud** (1 M and 2 M both). Stock ESP-SDR only runs
   at 1 M/2 M, so `firmware/esp32-230k/` is ESP-SDR rev 3ab3b65 rebuilt with
   `CONFIG_ESP_SDR_UART_BAUD=230400`. Zero CRC errors at that rate. The Pi also logs undervoltage
   (`vcgencmd get_throttled` = 0x50000): a proper 2.5 A supply is recommended.
2. **ESP32 on-chip spectrum is mirrored about the LO** (the FFT runs on (I,−Q)). `espsdr.spec_run`
   reverses it; verified against raw I/Q FFT (correlation 0.84 flipped vs ~0 as delivered).
3. `SYNC` nonce must be decimal. Opening the CH340 port does **not** reset the board, so the client
   pulses EN via RTS on connect.
4. Original ESP32 = snapshot captures with gaps (~0.15% of airtime analysed). Steady/periodic noise
   shows clearly; very short rare bursts can be missed. An ESP32-S3/C6 would allow continuous capture.
5. The Pi's own Wi-Fi (wlan0 on SCN-IoT, ch 6) is a strong local source. Wiring eth0 would remove it.

## Reflash
```
cd ~/air-scanner/firmware/esp32-230k
~/venv/bin/esptool --port /dev/ttyUSB0 -b 230400 write-flash --flash-mode dio --flash-freq 40m \
  --flash-size detect 0x1000 bootloader.bin 0x8000 partition-table.bin 0x10000 esp_sdr.bin
```
Original ESP32 flash backup: `~/espsdr-fw/backup-30c9223913c8.bin` on the Pi.

## AirPcap (cace:0102)
ZD1211B + AL2230, 802.11b/g only, no RSSI in radiotap, no IQ. Works in monitor mode via
`zd1211rw` (udev rule `/etc/udev/rules.d/90-airpcap.rules`, firmware-zd1211; carl9170 blacklisted).
Not used by the scanner.

## Access
SSH key for Claude: `.ssh/id_ed25519` in this folder (delete it, or the line in the Pi's
`~/.ssh/authorized_keys`, to revoke).

## Extra bands (added 2026-11-18)
Every 5th Wi-Fi sweep (~every 12 s) the scanner also sweeps:
- **DECT** 1876–1934 MHz (LO 1905, filter 60 MHz): EU DECT 1880–1900, US DECT 6.0 1920–1930.
- **Cellular band 41** 2496–2690 MHz (LOs 2521/2571/2621/2671, filter 50 MHz).
Stored in `band_sweeps`; floor metrics use codes 101 (EU DECT), 102 (US DECT 6.0), 141 (n41).
ESP32 self-spurs (the LO and 40 MHz crystal harmonics) are interpolated out in these bands only.
Caveat: the lowest n41 step (around 2500–2545 MHz) reads higher than the rest, likely strong Wi-Fi
bleeding through; treat that segment with suspicion.

## Quiet Pi radio
Web UI "Quiet Pi radio" (or `curl -X POST 'http://<pi>:8080/api/quiet?minutes=15'`, 1–240) runs
`radio.sh off N` via sudo: it schedules a transient systemd timer (`airscan-radio-on`) to turn the
radios back on, then rfkill-blocks Wi-Fi and Bluetooth. Capture continues; periods are logged in the
`quiet` table and shaded on the charts. `airscan-radio-guard.service` unblocks both radios at every
boot in case the Pi restarts mid-quiet. Tested: 1-minute quiet, radios back + Wi-Fi reconnected
within ~4 s, 24 sweeps recorded during the quiet minute.

## Pi Wi-Fi link tracking
`scanner.py` polls `iw dev wlan0 link` / `rfkill` every 10 s and logs every change of state, AP or
channel to the `pi_link` table (`/api/pilink?seconds=`). AP names come from `ap_names.json`
(BSSID octets 2–5 → UniFi AP name). The UI shows the current link in the header, tags the Pi's
channel on the Wi-Fi spectrum, and draws "Pi → ch N · AP" rules on the Wi-Fi waterfall and the
noise-floor chart. Today's earlier link history was backfilled from UniFi client events.
Observed: when the Pi roamed onto ch 6 at 11:50 the ch 6 floor rose ~10 dB — its own traffic.

## Channel width
UI selector 20 / 40+ / 40− MHz changes the channel highlight (40+ = primary + N+4, 40− = primary + N−4;
dashed bracket when the secondary falls outside 1–13). Noise-floor metrics stay per 20 MHz channel.
DECT is split into US DECT 6.0 and EU DECT toggles.

## PiTFT touchscreen (Adafruit PiTFT Plus 3.5", 480x320, resistive)
- `/boot/firmware/config.txt`: `dtoverlay=pitft35-resistive,rotate=90,speed=32000000,fps=30` (backup: config.txt.bak-airscan).
  Display = `fb_hx8357d` on /dev/fb1. Touch = `stmpe-ts` (doesn't auto-load: `/etc/modules-load.d/airscan-touch.conf`).
- Boot target switched to `multi-user` (console) so no desktop fights for the screen / RAM.
- `tft.py` (systemd `airscan-tft`, system python3 with pygame + evdev) renders offscreen and writes RGB565 to /dev/fb1.
  Data comes from the local API. State in `data/tft_state.json`, touch calibration in `data/touch_calib.json`
  (5-point affine; recalibrate from More → Calibrate touch, or hold the top bar 3 s).
- Buttons: VIEW (Split/Spectrum/Waterfall/Floor) · BAND (Wi-Fi/DECT/n41/Focus) · CHANNELS (1–13, presets, 20/40±)
  · ZOOM (drag to select a range → Zoom / Scan only / Cancel; tap = 4x zoom; press again to reset) · DETECT (Peak/Avg)
  · MORE (time range, quiet radio 15 m/1 h, full scan, screen off, calibrate, reset zoom).
- Test without hardware: `AIRSCAN_TFT_OUT=png:/tmp/f AIRSCAN_API=http://pi:8080 python3 tft.py` renders PNGs.

## Focus mode (scan only a chosen range)
`POST /api/scan?mode=focus&lo=&hi=` (1850–2850 MHz, 0.5–300 MHz wide) or `?mode=full`. Set from the web page
(drag across any spectrum/waterfall → "Scan only this range") or the touchscreen. The scanner then sweeps only
that range, picking the finest resolution that fits:
≤10 MHz → 16 MS/s, 1024 bins (15.6 kHz); ≤30 MHz → 40 MS/s, 1024 bins (39 kHz); wider → 80 MS/s, 512 bins
(156 kHz) with an LO every 50 MHz. Wi-Fi/DECT/n41 sweeps pause. Data: band `focus`, metric code 900.
The on-chip spectrum mirror fix was re-verified at 16, 40 and 80 MS/s with an off-centre signal
(corr +0.66/+0.80/+0.81 corrected vs −0.35/−0.44/+0.20 uncorrected). ESP32 spurs (LO, n×40 MHz) are
notched ±0.3 MHz.

## Power
With the PiTFT fitted the Pi is *continuously* undervolted (throttled=0x50005) and sweeps occasionally fail
(serial link errors). Use a proper 5.1 V / 2.5 A Pi supply.

## Identifying what's on the air (added 2026-11-18)
Three independent sources, shown together in the web "What's on the air" panel and the touchscreen INFO view:

1. **Spectral classifier** (`classify.py`, `/api/classify?band=&seconds=`): fingerprints from the stored sweeps —
   BLE advertising (narrow bursts at 2402/2426/2480), Bluetooth hopping (1 MHz bursts landing on many slots),
   Zigbee/Thread (2 MHz bursts on 2405+5k), Wi-Fi channels (greedy fit of 802.11 OFDM mask templates), band-wide
   packet traffic, continuous carriers / wideband signals, possible microwave ovens, ESP32 spurs, DECT carriers,
   cellular blocks. Labelled high/likely/possible. Limitation: overlapping Wi-Fi channels can't be told apart
   from spectrum shape at 312 kHz resolution in a crowded band — use the raw OFDM check.
2. **Raw I/Q confirmation** (`rawiq.py`, run by the scanner every 3rd sweep, `/api/rawcap`): rotates through
   BLE adv ch 37/38/39 (16 MS/s, LO +3 MHz) and Wi-Fi channels (40 MS/s, 24 MHz filter).
   - OFDM: cyclic-prefix correlation (lag 3.2 us and 12.8 us for 802.11ax) + short-training-field repetition;
     estimates each burst's centre frequency so overlap from a neighbouring channel is reported as such.
   - BLE: GFSK demod, access address 0x8E89BED6, de-whitening, CRC-24 → advertiser address + AD data.
   Verified on air: OFDM on ch 1/6/11 (11ax on 11); CRC-valid BLE packets matching devices the BLE scanner sees.
3. **Passive BLE scan** (`ble_scan.py`, root service `airscan-ble`, raw HCI, listen-only, `/api/ble`): names,
   manufacturer IDs, Apple/Google/Microsoft/Tile/HomeKit types, RSSI. Note: phones/AirTags rotate random addresses.
Click a frequency on any web spectrum (or tap the touchscreen spectrum) to see what's identified there; hover a
signal in the list to outline it on the charts.

## Web page layout (2026-11-18)
- **One-line sticky bar:** time range (15m–7d), the time-zoom chip (orange, shows the zoomed period; click ✕ for live), Peak/Avg, channel and band chips, presets (US · EU · All · None), and channel width (20 · 40+ · 40−). On narrow windows it scrolls sideways instead of wrapping.
- **Compact waterfalls:** every waterfall (Wi-Fi, DECT, n41, focus) sits compressed and expands to full height while the mouse rests on it. Touch screens always show them at full height.
- **Sticky waterfalls for every band:** each band's waterfall freezes under the bar, with a compact live spectrum above it, while that band's "What's on the air" list scrolls beneath.
- **Full screen (⛶ on each band's spectrum card):** the spectrum and waterfall fill the window and "What's on the air" becomes a side column. Esc or "Exit full screen" returns. The URL becomes `#full-wifi` / `#full-dect` / `#full-n41` / `#full-focus`, so a bookmark opens straight into it (handy for a dedicated monitor).

## ESP32 disconnect warning
- **Health record:** `scanner.py` keeps the receiver's health in `meta["sdr"]`:
  - `state`: ok / disconnected / error
  - `since`, plus the last error
  - whether `/dev/ttyUSB0` exists
  - the last USB power-cycle
- **Web status:** `/api/meta` returns it as `sdr`. It also adds:
  - `stalled` if nothing has been recorded for 90 s
  - the Pi's power flags from `vcgencmd get_throttled`
- **Web page:** shows a dialog when it goes bad. The dialog explains what happened, warns about undervoltage, and has a "Power-cycle USB & reconnect" button (`POST /api/sdr/recover`). Dismissing it leaves a red "ESP32 offline" pill in the header that reopens it.
- **Touchscreen:** the same dialog pops up with Dismiss and Power-cycle USB buttons. A red ESP32 OFFLINE pill stays in the top bar; tap it to reopen.
- **Auto-recovery:** when the port has been gone for 60 s, the scanner power-cycles the Pi's USB sockets itself (`uhubctl -l 1-1 -p 2-5 -a cycle`), at most every 10 min. It checks every few seconds for the ESP32 to come back. If a power-cycle doesn't bring it back, it's the cable or connector. On the Pi 3B all four USB-A sockets share one power switch, so the keyboard blips too.
- **First outage, 18 Nov 14:40:** the ESP32 dropped off USB while the Pi was reporting undervoltage. A software power-cycle didn't bring it back; it reconnected at 14:58 after a physical reseat.

## Event tags
Tag moments like "powered down HDMI wireless adapter" or "turned off the flood lights" so you can see what changed on the charts.
- **Adding on the web page:**
  - **⚑ Event** in the bar tags "now".
  - Clicking a waterfall's time axis tags that moment. Dragging on the time axis still zooms.
  - Right-clicking any waterfall or noise-floor chart tags the time under the cursor.
  - The pop-up lets you adjust the time to the second and suggests your recent tags. Enter saves.
- **Display:** each tag is a violet ⚑ line on every waterfall (all bands) and noise-floor chart. Hover a tag for details; click it to edit or delete.
- **Event tags card:** lists the tags in the current window. Hovering a row replays the spectrum around that moment; clicking a row edits it.
- **Touchscreen:** MORE → Mark event drops a "Marked on touchscreen HH:MM:SS" tag to rename later on the web. Tags show as violet lines on its waterfall and floor views.
- **Storage:** SQLite table `events` (id, ts, text, created, source).
- **API:**
  - `GET /api/events?seconds=…` or `t0`/`t1`: lists tags, plus recent texts.
  - `POST /api/events` with a JSON body: `{text, ts}` to add, `{id, text?, ts?}` to edit.
  - `POST /api/events/delete` with `{id}`.

## Hardware status and settings
- **Hardware bar:** each device on the Pi is a chip showing ok / warn / bad / off / not connected.
  - **2.4 GHz SDR:** the ESP32 receiver.
  - **5 GHz SDR:** the ESP32-C5; it appears automatically when an Espressif `303a:*` USB device is plugged in.
  - **Bluetooth:** hci0, used for the passive scan.
  - **Pi Wi-Fi.**
  - **Touchscreen.**
  - **Power:** undervoltage.
  - **AirPcap:** listed when plugged in.
  - **Other USB devices.**
- **Sticky-bar dot:** a dot at the end of the sticky bar shows the worst state, and pulses red. Clicking it jumps to the problem device.
- **Device pop-up (click a chip):** details, settings and actions:
  - **2.4 GHz SDR:**
    - Settings: gain (0–the firmware's reported max, 81 on this ESP32), dwell per tuning, DECT + n41 cadence, raw-capture cadence.
    - Settings are saved in `meta["sdr_cfg"]` and applied on the next sweep. They survive restarts.
    - A gain change adds a "system" event tag, because every level shifts.
    - Actions: power-cycle USB, restart the capture service.
  - **Bluetooth:** passive scan on/off (`systemctl enable/disable --now airscan-ble`), restart.
  - **Pi Wi-Fi:** quiet 15 min / radio on now.
  - **Touchscreen:** restart app, screen on/off.
- **API:** `GET /api/hw`, `POST /api/hw/config {device,key,value}`, `POST /api/hw/action {device,action}`.

## Known channels
- **DECT:** a fixed 1.728 MHz grid.
  - EU: ch 0–9 at 1897.344 − n×1.728 MHz.
  - US DECT 6.0: 5 carriers at 1921.536 + n×1.728 MHz.
  - The classifier snaps to the grid. The DECT charts show numbered ticks.
- **n41 (2496–2690 MHz, TDD):**
  - There are no fixed channels; operators place 5–100 MHz carriers (5G NR uses 30 kHz subcarriers).
  - The classifier reports a detected block's edges and the nearest standard width. Wider than 20 MHz is labelled 5G NR.


## Sticky bar: band pills and channels for the band in view (2026-11-18)
- **Band pills:** **2.4 GHz · DECT · n41** show or hide each band. At least one band stays on.
  - The band you're looking at gets a ring. It's whichever band block has the most area on screen, or the full-screen band.
- **Channel pills follow that band:**
  - **2.4 GHz:** Wi-Fi channels 1–13, the presets US · EU · All · None, and channel width (one cycling button: 20 / 40+ / 40− MHz).
  - **DECT:** US and EU region pills, EU channels 0–9 and US carriers 1–5. Each channel pill highlights its 1.728 MHz slot.
  - **n41:** carriers you add, plus carriers the classifier detects.
- **Adding an n41 carrier (+ Carrier):**
  - Accepts an NR-ARFCN (499200–537999 → N × 5 kHz), an LTE EARFCN (39650–41589 → 2496 + 0.1 × (N − 39650) MHz) or MHz, plus a width.
  - T-Mobile's n41 carrier placement varies by market. No published per-market list was found, so read the ARFCN off your phone: Android cell-info app such as CellMapper, or iPhone Field Test via `*3001#12345#*`.
  - Right-click a carrier pill you added to remove it.
- **Peak/Avg:** now one toggle button.
- **⚑:** tags an event.

## Packet decoders (raw I/Q)
All decoders use numpy only. Modules in `src/`:
- **`phy80211.py`:** 802.11.
  - **OFDM:** L-SIG with parity check, giving rate and length.
    - Format: legacy / HT / HE.
    - HT-SIG (MCS, 20/40, LDPC, SGI; CRC-8).
    - HE-SIG-A (MCS, BSS colour, UL/DL; CRC-4).
    - Legacy BPSK/QPSK/16-QAM frames are decoded through the MAC header (frame type, addresses, beacon/probe SSID, FCS).
  - **802.11b DSSS:** Barker despread, PLCP header with CRC-16, and the 1 Mbps MAC.
  - **Sample rates:** works at 16/20/40 MS/s. At 16 MS/s the outer ±26 tones are treated as erasures.
- **`phy154.py`:** IEEE 802.15.4 O-QPSK (Zigbee / Thread / Matter). Preamble + SFD, PHR, symbol correlation, CRC-16 FCS. MAC header gives PAN, addresses and stack guess (6LoWPAN → Thread, NWK → Zigbee).
- **`phydect.py`:** DECT.
  - GFSK 1.152 Mb/s on all 15 EU+US carriers.
  - RFP/PP sync words, A-field R-CRC, and the RFPI (base-station identity) from Nt tails.
- **`burstclass.py`:**
  - Time-frequency burst inventory: Bluetooth, 802.15.4-like, Wi-Fi-like, saturated (likely this Pi), receiver overload.
  - LTE/NR cyclic-prefix numerology test: 15 kHz versus 30 kHz.
- **Verification:**
  - Synthetic packets decode down to roughly 6–10 dB SNR.
  - On real captures: ACK/RTS/null frames with valid FCS, HT-SIG CRC-valid MCS 7 frames, and an 802.11b null frame from this Pi to the 2nd Floor AP.
- **Undecodable packets:** the strongest packets (the Pi itself, inches away) clip the ESP32's 8-bit samples. So every other Wi-Fi/IoT capture runs at gain − 18 (`AIRSCAN_RAW_GAIN_DROP`).
- **Raw-capture rotation (`scanner.py` `RAW_JOBS`):** BLE 37/38/39 · Wi-Fi ch 1/6/11 + one rotating channel · 802.15.4 groups · DECT EU/US (40 MS/s) and n41 16 MHz slices.
  - Captures are decoded in a separate low-priority worker process, about 1–3 s each on the Pi 3 (DECT about 9 s). Sweeps never wait.
- **Web API:** `/api/rawcap` → `decoded` holds:
  - Wi-Fi formats, rates, BSS colours, frame types, addresses (UniFi AP names via `ap_names.json`, Pi OUIs) and SSIDs.
  - 802.15.4 PANs; DECT RFPIs; n41 verdicts; burst inventory per band.
- **Cross-check:** spectral detections are checked against decoder evidence (`cross_check`).
  - Wi-Fi channels with decoded headers become "high".
  - "Zigbee/Thread ch N?" guesses become "decoded" when frames are found. They're downgraded to "unconfirmed" after six or more captures of that channel with no 802.15.4 frame.
- **Developer tools:** `tools/iq_grab.py` grabs raw captures for development (stop airscan-capture first). `tools/time_analysis.py` times the decoders on the Pi.
- **First real batch, 18 Nov:**
  - The "DECT" and "n41" energy was receiver overload from a nearby 2.4 GHz transmitter, not DECT or cellular.
  - No 802.15.4 frames yet.
  - A continuous ~4 MHz-wide signal around 2413–2417 MHz was seen once (unidentified).

## Phones and tablets (2026-11-18)
- **Sticky bar:**
  - **Under 1080 px wide:** two rows. Row 1 holds time range / Peak / ⚑ / hardware dot. Row 2 holds band pills plus that band's channels; it scrolls sideways, and the band pills stay pinned at its left.
  - **Short landscape screens (height ≤ 500 px):** one scrolling row instead.
- **Phones (≤ 640 px):**
  - Hardware chips form one horizontally scrolling row.
  - The full-screen button shrinks to an icon.
  - Frequency-axis labels thin out to fit.
- **Touch (`pointer: coarse`):**
  - Larger tap targets.
  - Inputs at 16 px, so iOS doesn't zoom on focus.
- **Gestures on charts:**
  - Charts allow vertical page scrolling (`touch-action: pan-y pinch-zoom`); a horizontal drag still selects a frequency range.
  - A tap shows the same readout a mouse hover gives (value, spectrum replay at that time, signal details), and it stays until you tap elsewhere.
  - Tapping a waterfall filters "What's on the air" without jumping the page.
- **Waterfall heights:** on touch devices they fit the screen height and refit after rotation.
- **Full screen on narrow screens (≤ 860 px):** stacks spectrum + waterfall to fill the first screen, with the signal list scrolling below.
- **iPhone layout:** safe-area insets keep content clear of the notch in landscape (`viewport-fit=cover`). There's also a home-screen title and theme colour.
- **Testing:** done in Playwright with iPhone 14 / 15 Pro Max / SE and iPad (portrait and landscape) emulation. A real-device check on iOS Safari is still worthwhile.

## Flashing a new ESP32 from the web page or touchscreen (2026-11-19)
Plug an ESP32 board into the Pi and it appears in the hardware bar as **New ESP32?**.
- **Detection:**
  - Espressif native USB (303a:*), or a CH340/CH9102, CP210x or FTDI USB-serial bridge.
  - The scanner's own port is never touched.
- **Where it appears:**
  - **Web page:** its panel opens once automatically.
  - **Touchscreen:** pops up "New ESP32 detected".
- **Identify:**
  - Runs `esptool flash-id` to get the chip, MAC and flash size.
  - Then probes gently for ESP-SDR (SYNC/INFO without toggling DTR/RTS, so native-USB boards aren't reset).
- **Flash ESP-SDR:**
  - Needs a second tap (web) or "Erase & flash" (touchscreen) to confirm.
  - Writes `firmware/<chip>/` with the offsets from that build's `flash_args`, at 460800 baud with auto-reset. A progress bar shows on both screens.
  - Afterwards it checks that ESP-SDR answers.
  - If esptool can't connect, hold BOOT while plugging the board in.
- **Ignore this board:** stops the prompts (stored in `meta["esp_ignored"]`).
- **Firmware builds:**
  - Built from the ESP-SDR branch `air-scanner-230k` (IDF 25fe69f).
  - **esp32:** UART at 230400, for CH340 boards on the Pi 3.
  - **esp32c5:** native USB (also UART 2 Mbaud on pins 11/12).
  - **esp32c6, esp32c3, esp32s3.**
- **Code:** `src/espflash.py`; API via `/api/hw` (devices `esp:<key>`) and `/api/hw/action {device, action: identify|flash|ignore|unignore, confirm}`.
- **Still to do:** the scanner doesn't use a second receiver yet. 5 GHz sweeps and bands come next, once the C5 is here to test against.

### ESP32-C5 first flash (2026-11-20)
- The first flash from the web page stopped part-way: the C5 dropped off USB while writing, leaving ESP-SDR incomplete ("invalid segment length 0xffffffff … No bootable app partitions"), so it boot-looped.
- Cause: the Pi 3 is under-voltage (throttled=0x50005), and the C5 browns out under load on the Pi's USB power.
- Flashing native-USB boards now writes 64 KB pieces, each verified and retried up to 5 times, without esptool's stub (a failed stub start wedges the C5 until it's power-cycled). After an RTS reset the C5 can sit in "waiting for download", so the flasher uses a watchdog reset instead.
- A failed flash stays visible ("Last flash · FAILED …") even after Check again. Full esptool output goes to logs/esp-<serial>-{identify,flash}.log.
- Probing native USB leaves DTR/RTS asserted. Dropping them resets the C5, and with DTR low it boots into download mode.
- With ESP-SDR fully written, the C5 still re-enumerates about every 0.5 s on the Pi's USB. That's consistent with a brownout when its radio starts. It needs a powered USB hub, or a proper 5.1 V / 2.5 A+ supply for the Pi.
- Debug helpers: tools/c5_log.py (read the boot log without resetting), tools/c5_catch.py, tools/chunk_flash.sh (manual piece-by-piece flash).
- Later on 2026-11-20: with the touchscreen backlight off and the 2.4 GHz ESP32 held in reset (`systemd-run --unit=esp32-hold-reset … tools/hold_reset.py /dev/ttyUSB0`), the C5 stopped dropping off USB.
  - A diagnostic build showed Wi-Fi starting cleanly, with reset reason power-on.
  - The C5 build reports itself as `C5SDR 6 burst 16380`, not `ESP32SDR`. The probe now accepts both.
  - The web page's Flash button then flashed it end to end, with one piece retried after a USB transfer error. ESP-SDR answered, gain is 0–80, and FREQ 5180 was accepted.
  - To bring the 2.4 GHz scanner back: `sudo systemctl stop esp32-hold-reset; sudo systemctl start airscan-capture airscan-tft`. Expect brownouts to return until the Pi has a proper supply or the C5 is on a powered hub.

## 5 GHz and per-receiver band assignment (2026-11-20)
- **bands.py** is the one place that defines bands (2.4 GHz, 5 GHz 5150–5895, DECT, n41), receivers and sweep plans.
  - **ESP32 (sdr24):** receives 1850–2850 MHz, 67 MHz filter, 40 MHz crystal.
  - **ESP32-C5 (sdr5):** receives 2200–2650 and 5150–5900 MHz (ESP-SDR's measured ranges), 48 MHz filter, 48 MHz crystal.
  - `support()` says yes / partial / no per band. On the C5, n41 is partial: up to 2650 MHz, and the rest is filled flat at the floor.
- **scanner.py runs once per receiver.** `airscan-capture` is the ESP32; `airscan-capture5` is the C5 (AIRSCAN_DEVICE=sdr5, finds the first Espressif native-USB tty).
  - Each sweeps the bands assigned to it in meta `band_assign`. 2.4/5 GHz go every cycle; DECT/n41 every N cycles, or every cycle if they're all it has.
  - With nothing assigned it idles and releases the port.
  - Per-receiver meta: `sdr`/`sdr5` (state), `sdr_cfg`/`sdr5_cfg` (settings), `gain`/`sdr5_gain`.
  - It won't open a C5 while espflash holds /tmp/airscan-flash.lock.
- **C5 measurements:**
  - Its on-chip spectrum is mirrored like the ESP32's: correlation with raw I/Q is 0.71–0.77 flipped vs about 0.5 unflipped (tools/c5_mirror2.py).
  - The response is flat to ±0.6 dB across each 40 MHz tuning (tools/w5_shape.py).
  - Gain 65 by default. Below about 50 the 5 GHz floor sits on the quantisation floor; at 80 nothing clips (tools/c5_gain.py).
  - 5 GHz uses 19 tunings, 5170…5890 MHz on channel edges, about 10.4 s per sweep at 250 ms dwell. 2.4 GHz on the C5 uses 3 tunings, about 1.6 s.
- **5 GHz classifier** (classify.py, band "wifi5"):
  - Per 20 MHz channel, the peak-hold is compared with the quietest channels' peak-hold. Noise peak-hold sits about 9 dB above its average, so comparing with the average floor called everything busy.
  - Busy neighbours that fit a 160/80/40 MHz block, with similar levels apart from the primary, become one wide channel.
  - The primary is the slice that stays up in the quietest sweeps, because beacons only go out on the primary.
  - Spill-over into a weak neighbour is folded into the strong channel. DFS and UNII sub-bands are labelled.
  - Detections are matched to UniFi AP radios from ap_radios.json (snapshot 2026-11-20: Basement 36/80, Outdoor AP 108/80, 2nd Floor 149/80; refresh it if channels change).
  - Contiguous unidentified bursts are merged.
- **Web page:**
  - "5 GHz" band pill and section: spectrum with UNII/DFS shading and channel ticks, waterfall, "What's on the air", per-channel floor trend.
  - Channel pills are grouped U1/U2A/U2C/U3/U4, with DFS dashed. Presets: Busy (from the classifier), APs, None. The width button cycles 20/40/80/160 for 5 GHz.
  - Hardware panel: each receiver has **Bands to scan** pills. Tapping one moves the band to that receiver, and an event tag is added because levels aren't comparable across receivers. Bands a chip can't receive are greyed and struck through, and partial ones are marked ½.
- **Touchscreen:** "Wi-Fi 5" is in the BAND menu, with the three AP channels marked.
- **State on 2026-11-20 07:45:** the ESP32 is held in reset (esp32-hold-reset) and airscan-capture is stopped because of the Pi's power. The C5 sweeps 2.4 + 5 GHz; DECT and n41 stay assigned to the ESP32 for when it's back.
- **First 5 GHz look:**
  - Basement 80 MHz on 36–48 (very strong) and 2nd Floor 80 MHz on 149–161. The primaries 36 and 149 match UniFi.
  - Outdoor AP: only its primary, 108, is visible, weakly.
  - Weak activity on channels 60/64.
  - A narrow, roughly 4 MHz-wide bursty signal at about 5820 MHz (cf. the ~4 MHz signal seen at 2413–2417 MHz on 18 Nov).

### Packet decoders on the C5, and receiver on/off (2026-11-20 afternoon)
- **Raw captures on the C5:** `raw_every` on the C5 means captures per sweep cycle (default 3, max 10), about 70 ms each over native USB at 20 MS/s, 802.11's own rate.
  - Busy 5 GHz channels (from the last sweep) go round-robin, with every 4th capture on a different quiet channel. 2.4 GHz BLE / Wi-Fi / 802.15.4 jobs run when 2.4 GHz is assigned to the C5, and n41 slices when n41 is.
  - Captures are skipped while the decoder process (1 worker, nice 10) has 2 pending. The Pi 3's decoding (~0.7 s median) is now the limit, not the capture.
  - Sweep cadence is unchanged (about 12.5 s per 2.4 + 5 GHz pass).
  - Rows are rawcap kind `wifi5` (target = channel). /api/rawcap → decoded.wifi5. The page shows "Decoded from raw captures" in the 5 GHz section.
  - `cross_check5` upgrades 5 GHz detections to "high" when headers were decoded there. It adds formats, the widest announced width (relabelling the width if packets prove it wider) and BSS colours.
- **802.11ac (VHT-SIG-A)** decoding in phy80211: symbol 1 BPSK, symbol 2 QBPSK, CRC-8. It reads bandwidth, MCS, NSTS, SGI, LDPC, group ID (MU-MIMO) and partial AID. Tested against a synthetic packet at 20/40/80 MS/s, with no regressions in HT/HE/legacy.
- **First 4 hours of C5 decoding** (2,700 captures):
  - 5 GHz headers: 11a legacy 237, 11ax 58, 11n 23, 11ac 9.
  - BSS colour #29 = Basement (36–48, announcing 80 MHz). #31 = Outdoor AP (104/108, 80 MHz).
  - **#20 = a network that isn't ours, on 116–128 at 80 MHz** (likely a neighbour).
- **Receiver on/off:** meta `rx_enabled` = {sdr24|sdr5: false}. A disabled receiver idles, releases its port and never power-cycles USB. Its state is "disabled", so there are no offline dialogs on the web page or touchscreen, and its bands stay assigned.
  - Web: the ON/OFF pill on each receiver chip in the hardware bar, plus a Receiver toggle in its panel.
  - Touchscreen: MORE → "ESP32: ON/OFF" and "ESP32-C5: ON/OFF".
  - Each change adds an event tag.
- **Auto-recovery fix:** after the 09:34 reboot, the ESP32's service (with the board unplugged) power-cycled the ganged USB ports every 10 min, which knocked the C5 off each time. Now it never power-cycles while another receiver has swept in the last 2 minutes, and it gives up after 3 tries until the board reappears. The ESP32 is disabled for now.

### Modem layer: the C5's own Wi-Fi receiver (2026-11-20, firmware branch air-scanner-modem)
- **New firmware command:** `SNIFF <channel> <ms>` (channels 1–14 and 36–177, 50–10000 ms). It's in github.com/karlg100/esp-sdr, branch air-scanner-modem, file main/families/c5_c6_c61/wifi_sniff.c.
  - It hands the radio to the Wi-Fi stack: stop/start reloads the PHY's stock receive setup, with no transmit calibration.
  - It listens in promiscuous mode, which is receive-only.
  - It aggregates on the chip:
    - Per BSS, from beacons: SSID, DS channel, HT secondary, VHT width and centres, HE, BSS colour.
    - Per transmitter: frames, bytes, RSSI, retries, PHY formats, colour and bandwidth from the SIG fields.
  - Then it forces the SDR's receive-only recalibration.
  - Tables live on the heap, because static memory must stay below the RF dump bank (sram_guard.ld).
- **Bench test:**
  - Handover takes about 5 ms each way. The SDR floor is unchanged afterwards and CAP16 still works.
  - It works on DFS channels (passive).
  - Channel 6 gave about 1,000 frames/s, with SSIDs (IoT, TheInternet, SCN-IoT, Verizon_HQ96TC, Fios-8KFkT, printers).
  - **Limitation:** the C5 receives 20/40 MHz only, so data in 80 MHz HE PPDUs isn't decoded. Beacons, management, control and 20 MHz frames are.
- **Correction:** UniFi moved the APs during the day: Basement 36 → 56/80 (52–64), 2nd Floor 149 → 128/80 (116–128). The colour-#20 "neighbour" network on 116–128 was the 2nd Floor's TheInternet BSS. ap_radios.json is stale; beacons from the sniffer should replace it.
- tools/c5_sniff_test.py is the bench test. The C5 on the Pi now runs this firmware (firmware/esp32c5 updated).
- **Next:**
  - Scanner schedule: about 1.5 s of sniffing per cycle, busy and AP channels first, with all channels rotated.
  - Store the results, and add a "confirmed by radio" tier in the classifier and UI (AP names via ap_names.json).
  - SNIFF154 for Zigbee/Thread.
- **CAPSNIFF experiment (13:45):** raw I/Q while the modem decodes. `CAPSNIFF <ch> <captures> <rate> [samples]` sets up listening (stock PHY, hardware AGC), then takes stock dump-engine captures with none of the SDR's overrides. Each capture reports `CS i t0 elapsed frames ok during` plus DATA. Frames from 3 ms before to 5 ms after each capture are logged as `F cb_us rx_ts rssi fmt fcs len fc a1 a2`.
  - **The modem keeps decoding during captures:** 0–6 frames delivered within each 0.85 ms capture, and 25–213 between captures.
  - **Bursts match frames by time.** The frame rx timestamp minus (capture start + burst time) clusters at one constant per session, the MAC-clock vs esp_timer offset (about −61 ms; it changes after each Wi-Fi restart, so it's self-calibrated per session from the histogram peak).
    - Ch 6: 9–12 pairs in one 10 µs bin vs about 0.8 by chance. Ch 128: 7 vs 0.18.
    - The matches are physically sensible: the Pi's 11b frames at −20 dBm ↔ "receiver overload" bursts; a Verizon beacon ↔ a wideband burst; ACKs ↔ 12–16 µs bursts; the 2nd Floor AP's data ↔ 15 MHz-wide bursts.
  - Test: tools/capsniff_test.py. The C5 runs firmware commit 0ff4bd2 (SNIFF + CAPSNIFF).
  - **Limits:** each capture is only about 0.82 ms of air (C5 snapshot mode), so tens of matched packets per 25 captures. AGC changes gain within a capture, which is fine for timing and decoding but not for calibrated levels.

### Mode scheduler: survey + labelled captures (2026-11-20 evening, firmware commit "SURVEY")
- **Firmware `SURVEY <ms> <ch,…>`:** one handover, then each channel in turn, with SNIFF's tables per channel. 36 channels at 250 ms take 9.2 s. Channels 12–13 and 169–177 are refused under the US country setting. The line limit is 127 chars, so modem.survey splits the list into two commands. A per-BSS RSSI averaging fix is in the same commit.
- **modem.py:** survey / capsniff / label_bursts.
  - The clock offset comes from the smallest callback latency, refined by a histogram.
  - Fragments the AGC split are merged (gaps under 6 µs). Checksum-failed frames are used for timing.
  - Unclaimed bursts are sorted by shape: Wi-Fi-shaped (not decoded), narrow ~1 MHz (Bluetooth-like), ~2 MHz (802.15.4-like), overload, other.
- **scanner.py (C5):** `modem_jobs` runs a survey every `survey_every_s` (default 120 s, `survey_ms` 250). Otherwise every `label_every` cycles it does a CAPSNIFF of `label_caps` captures (default 8) on a busy channel from the last survey.
  - A labelled run replaces that cycle's plain raw captures, since they share the decoder.
  - Tables: `modem_survey` (per channel per survey) and `modem_label`.
  - The settings are in the C5's hardware panel.
- **web.py:**
  - `/api/modem` returns networks (BSSID, SSID, AP name, channel, width and block from HT/VHT operation, colour, RSSI, clients), channels, and the labelled-burst summary.
  - AP names now match UniFi's per-SSID BSSID variants (octets 2–3, 5 and the low nibble of 4).
  - The 5 GHz classifier gets live AP channels from the survey (ap_radios.json is only a fallback).
  - `cross_check_radio` adds a new top confidence, "radio ✓", for Wi-Fi detections that beacons confirm.
- **Page:** a "Networks heard by the radio" table in the 2.4 and 5 GHz sections, plus a labelled-bursts line.
- **First survey (16:17):** 26 networks.
  - Yours: 2.4 GHz ch 1 Outdoor, ch 6 2nd Floor, ch 11 Basement. 5 GHz ch 56/80 Basement (colours 41/46/53), ch 128/80 2nd Floor (colours 19/20).
  - Neighbours: Verizon (2.4 and 5 GHz ch 64), Fios, printers. A strong hidden 2.4 GHz network on ch 1 at −31 dBm.
- **Labelled runs:** 6–17 matches per 8 captures, e.g. the Pi's own null frames at −21 dBm. The burst-fragment merge was deployed at 16:22.
- **16:24:** the Pi stopped answering on the network (UniFi: associated to 2nd Floor ch 6, −64 dBm, last seen 16:24). Cause unknown. A hang under load, or power, is suspected. Needs a power cycle.
- dBm calibration: done; see the next section.

## Approximate dBm on the sweeps (modem-calibrated)

The ESP-SDR sweeps run at a fixed manual gain and report *relative* dB. For bands swept by the ESP32-C5, the web
server (`web.py: dbm_cal()`, refreshed every 10 min, last 30 min of data) converts them to approximate dBm:

* **Primary — modem noise floor.** The C5's Wi-Fi modem reports a noise-floor estimate in dBm for a 20 MHz channel
  during each survey. The sweep's quiet level (10th percentile of the mean, per 0.3125 MHz bin) is matched to
  `noise_floor − 10·log10(64)`. Offset = that difference.
* **Cross-check — beacons.** For each of your own APs heard by the survey, beacon RSSI spread over ~52 occupied bins
  (`rssi − 10·log10(52)`) is compared with the sweep level on that channel. It runs a few dB off the primary because
  louder transmitters on the same channel (this Pi, neighbours) lift the sweep.

Observed: 2.4 GHz offset −155.4 (beacons −152.5, n=12), 5 GHz −140.6 (beacons −142.7, n=5) at gain 65.
The page then labels levels **dBm≈** (per 0.31 MHz bin, ±5 dB). The offset is only valid for the gain it was
measured at (`sdr5_gain`); bands swept by the original ESP32 stay in relative dB. Details: `/api/meta` →
`bands[b].dbm_cal`.

## Zigbee / Thread survey (C5's own 802.15.4 receiver)

Firmware command `ZSURVEY <ms> <ch,...>` (karlg100/esp-sdr, branch air-scanner-modem) hands the radio to the C5's
IEEE 802.15.4 MAC in promiscuous mode and hops channels 11-26, reporting an energy-detect reading and every frame with
a valid checksum (RSSI, LQI, first 40 bytes). It never transmits: no ACKs, no beacon requests. Then the radio goes back
to the SDR.

* `scanner.py: run_zsurvey()` runs every 5 min while 2.4 GHz is assigned to the C5. It does one pass at 400 ms per
  channel, then listens 2 s on up to 3 channels with frames in the last 6 h, plus one rotating channel to find quiet PANs.
  Results go in the `modem_zsurvey` table. Settings are in the C5's hardware panel.
* `modem.z_networks()` groups frames into PANs (Zigbee vs Thread from the NWK header / MLE port 19788), with device
  addresses, frame types and signal.
* The web page has a "Zigbee / Thread heard by the radio" table under 2.4 GHz.
  - The spectral "Zigbee / Thread ch k?" guesses become **radio ✓** when the radio decoded that channel's PAN.
  - A guess is downgraded to possible when the radio listened ≥10 s on that channel with nothing heard.
  - PANs too sparse for the sweeps to show are added as their own detections.
* Firmware gotchas:
  - The 802.15.4 MAC must be put to sleep before it is disabled, or the Wi-Fi receiver stays deaf until reset.
  - Software coexistence is off.
  - The PHY cert-test library duplicates `ieee802154_*` symbols, so the link allows multiple definitions.
  - Static RAM was trimmed so the C5's sections still end below the RF dump bank: fft_data is on the heap, unused
    Wi-Fi features are dropped, and some IRAM functions are moved to flash.
* First result (20 Nov): Zigbee PAN 0xa541 on ch 25 (2475 MHz) with 11 device addresses, strongest −60 dBm. A Thread
  network (PAN 0x56fc, MLE adverts) was also seen on ch 25 in the bench test.

## How to turn on and use the C5 radio features (quick guide)

**What you need:** an ESP32-C5 running the air-scanner ESP-SDR build (`firmware/esp32c5/esp_sdr.bin`, built from
github.com/karlg100/esp-sdr branch `air-scanner-modem`; firmware protocol documented in that repo's `docs/modem.md`).
The scanner checks the firmware's `CAPS`. Older C5 firmware simply skips these features.

1. **Flash it.** Plug the C5 into the Pi. In the web page's hardware bar, open the new board, tap **Identify**, then
   **Flash ESP-SDR** twice to confirm. Or from the Pi: `tools/chunk_flash.sh` (stop `airscan-capture5` first). Check
   with `tools/c5_cmds.py /dev/ttyACM0 "CAPS|CAPS"`: the list must include `SURVEY CAPSNIFF ZSURVEY`.
2. **Give the C5 the bands.** Hardware bar → ESP32-C5 SDR → *Bands to scan*: turn on **2.4 GHz** and/or **5 GHz**.
   - Wi-Fi surveys and labelled captures run when either band is assigned.
   - Zigbee/Thread surveys need **2.4 GHz** on the C5.
3. **Settings** are in the same panel (0 turns a feature off):

   | Setting | Default | What it does |
   | --- | --- | --- |
   | Radio survey every (s) | 120 | Wi-Fi survey of 2.4 GHz ch 1–11 and 5 GHz ch 36–165 (~9 s) |
   | Survey time per channel (ms) | 250 | Dwell per Wi-Fi channel |
   | Labelled captures per run / every N sweeps | 8 / 2 | Raw I/Q while the modem decodes, matched to senders |
   | Zigbee / Thread survey every (s) | 300 | 802.15.4 pass over channels 11–26 |
   | Zigbee survey time per channel (ms) | 400 | Dwell per 802.15.4 channel |
   | Extra listen on active Zigbee channels (ms) | 2000 | Extra dwell on up to 3 recently active channels, plus 1 rotating channel |

4. **Where results show up:**
   - **2.4 GHz / 5 GHz sections → "Networks heard by the radio":** SSID, your AP's name, channel/width, dBm, BSS colour, clients.
   - **2.4 GHz section → "Zigbee / Thread heard by the radio":** PAN ID, stack, channel, signal, LQI, device addresses (hover the count to see them), and frames per channel.
   - **"Signals identified":** detections confirmed by the radio carry a purple **radio ✓**, the highest confidence. Spectral Zigbee guesses the 802.15.4 radio could not hear drop to *possible*.
   - **Levels:** charts for C5-swept bands read **dBm≈** (calibrated from the modem's noise floor).
   - **API:** `/api/modem?seconds=N` returns `networks`, `channels`, `labels`, `zigbee`. `/api/meta` → `bands[b].dbm_cal`.
5. **Check it's running:** `journalctl -u airscan-capture5 -f` shows `survey: … networks heard` and
   `802.15.4 survey: … frames` lines.
6. **Turn it off:** set the intervals to 0, or switch the C5 off with its ON/OFF pill.

Everything is receive-only. The C5 never transmits, joins, ACKs or sends beacon requests.

**Pi reliability:**
- Logs persist across reboots (`journalctl -b -1` shows the previous boot).
- The hardware watchdog reboots a frozen Pi in about 15 s.
- The settings live in `/etc/systemd/journald.conf.d/airscan-persistent.conf` and `/etc/systemd/system.conf.d/airscan-watchdog.conf`.

## Scrolling back through the waterfall in full screen

In full screen (⛶ on any band), a shuttle bar sits above the waterfall:
- ⏮ jumps to the oldest data (14 days back).
- ⏪ / ⏩ step one screen.
- ◀ / ▶ step a quarter screen.
- The slider scrubs. It covers the last 24 h, or 48 screens for longer ranges.
- **● Live** returns to now.

**The waterfall itself scrolls.** Grab it and pull up to go back in time, or down to come forward; it follows your
finger or mouse. A mainly sideways drag still selects a frequency range. The mouse wheel or trackpad scrolls it the same
way, faster with Shift. In full screen the page loads one extra screen of history above and below the view, so the
picture moves immediately. The next stretch is fetched about a quarter second after you stop. The keys are ← → (quarter
screen), PgUp/PgDn (one screen), Home (oldest) and End (live).

The window keeps its length, so the spacing between rows stays the same. Dragging on the waterfall still zooms into a
time span, and the shuttle then steps by that span. Everything that follows the time window moves with it: the trend,
"What's on the air", the detection outlines and the events. The spectrum at the top stays live.

## Capture I/Q on a selected range

Drag across a range on any spectrum or waterfall, then pick **Capture I/Q** (the purple button).
- **Capture:** the receiver for that band dwells on the range for up to 20 s. It keeps up to 24 raw captures that contain
  activity, plus 2 quiet ones as a noise reference. Each capture is ~16 k samples: 0.8 ms at 20 MS/s.
- **Tuning:** narrow ranges are tuned beside the LO, so its DC spur stays out of them. The sample rate is at least 16 MS/s,
  with the analog filter opened to match, so signals just outside the selection don't alias in.
- **Analysis** runs on the Pi (`iqanalyse.py`, ~10–15 s). For every burst inside the selection it measures:
  - duration, SNR, and occupied bandwidth and centre;
  - envelope: constant suggests the FSK/GFSK/MSK family, noise-like suggests OFDM or QAM;
  - FSK levels, deviation and symbol rate;
  - linear chirps;
  - OFDM cyclic-prefix signatures for Wi-Fi, Wi-Fi 6 and LTE/NR.
- **Wider signals:** a burst wider than the selection is measured whole. For example, "Wi-Fi ch 13 spilling into the
  selection".
- **Grouping and decoders:** bursts are grouped and named. The protocol decoders that apply are then run (802.11, BLE
  advertising, 802.15.4, DECT); only decodes that overlap the selection count.
- **Results** appear in an "I/Q captures" box at the top of that band's "What's on the air" (the side column in full
  screen). Click one to see:
  - a spectrogram of the busiest capture;
  - a per-capture spectrum strip;
  - the burst groups and decoded packets;
  - **SigMF downloads** (`.sigmf-meta` + `.sigmf-data`, int8 I/Q, detected bursts annotated) for inspectrum, Universal
    Radio Hacker, GNU Radio or SDR++.
- **Files and API:** the newest 40 sessions are kept in `data/iqdwell/`. API: `POST /api/iq?lo=&hi=[&n=&seconds=]`,
  `GET /api/iq`, `GET /api/iq/result?id=`, `GET /api/iq/file?id=&ext=sigmf-data|sigmf-meta`.
- **First test (20 Nov):**
  - 2473.8–2476.2 MHz: decoded an 802.15.4 frame on Zigbee ch 25 and measured the O-QPSK bursts (±572 kHz, ~1.93 Mchip/s, 2.1 MHz wide). Wi-Fi ch 13 bursts spilling in from 2472 MHz were labelled as such.
  - 2479–2481 MHz: 16 BLE advertising packets decoded on ch 39; GFSK ±248 kHz at ~1.1 Mbaud.

## Finding: two evening-only 5.8 GHz links (20 Nov)

The two ~2.5 MHz bumps at the top of the 5 GHz band switch on and off with the time of day (15-min buckets of the sweeps):

| Signal | On (20 Nov) |
| --- | --- |
| ~5766 MHz | 18:15–19:15 and 20:45–22:00 |
| ~5730 MHz | from about 21:00, still on at 22:10 |

**I/Q dwell on 5728–5733 MHz:**
- **Modulation:** digital GFSK at exactly 1.5 Mbaud with a constant envelope. Each packet is a long 0101… preamble, a sync pattern, then data.
- **Two transmitters take turns.** The strong one (~35 dB SNR) sends 100.2 µs packets. The weaker one (~20 dB) answers with 89.0 µs packets 461.8 µs later.
- **They alternate between two channels,** about 5730.3 and 5732.3 MHz.
- **Packet contents repeat bit for bit, on both channels.** That points to an idle or keep-alive stream, such as silent audio.

This fits a two-way proprietary wireless link, most likely audio: a soundbar's wireless subwoofer or rear speakers, wireless
headphones, or a wireless speaker kit. It is not Wi-Fi.

The 5766 MHz signal had just switched off when the dwell ran, so it hasn't been captured yet.
