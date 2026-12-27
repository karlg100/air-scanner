# HTTP API

The server is `web.py` on port 8080. Every response is JSON with `Cache-Control: no-store`, except `/` and the I/Q file downloads.

**Time windows:** endpoints that take a window accept either `seconds=N` (ending now) or `t0=…&t1=…` (Unix seconds).
Each endpoint clamps the window to its own limits.

**Bands:** `band` is one of `wifi`, `wifi5`, `dect`, `n41`, `ism433`, `ism868`, `ism915`, `adsb`, `focus`, or a band a plugin added.

## Reading

| Endpoint | Parameters | Returns |
| --- | --- | --- |
| `POST /mcp` | JSON-RPC (MCP); `Authorization: Bearer <token>` once any token exists | The MCP server for AI assistants: every capability of this API as tools ([mcp.md](mcp.md)) |
| `GET /api/meta` | – | Bands with grid, `last_ts`, `dbm_offset`/`dbm_cal`; receivers (name, chip, ranges, driver); band assignment; receiver health (`sdr`, `sdr5`, and `rx` for plugin receivers); gains; scan mode; Pi power flags |
| `GET /api/latest` | `band` | Latest spectrum (mean and peak) for a band |
| `GET /api/spectrum_at` | `band`, `t0`, `t1` | Spectrum averaged over a time span (hover replay) |
| `GET /api/waterfall` | `band`, window (default 1 h), `rows` (≤2000), `kind=max\|mean`; optional `f0`, `f1` (MHz) and `cols` (at most this many columns, keeping the strongest of those merged) | `{t0, t1, rows: [[t_start, t_end, base64 uint8 row], …]}`, plus `f_lo` and `step` of the columns when any of the optional ones is given |
| `GET /api/metrics` | window (default 24 h), `buckets` (≤2000), `ch` (comma-separated series, default all) | Per-channel floor, level and peak over time |
| `GET /api/classify` | `band`, `seconds` (20–1800, default 120) | Detections from the spectral classifier, cross-checked with decoders and the radio |
| `GET /api/classify_timeline` | `band`, window | Detections per time slice (waterfall outlines, "What's on the air") |
| `GET /api/rawcap` | window (default 15 min) | Decoder results from raw captures, summarised per band; `decoded.devices` lists what listeners (rtl_433) decoded per band |
| `GET /api/modem` | window (default 30 min) | C5 radio survey: `networks` (each with `owner`, `owner_why`, `ap_id`, `ap_name`, `ssid_name`), `owners` (`aps`, `ssids`, `pi`: who owns what), `channels`, `labels`, `zigbee` (the 802.15.4 survey always looks back 6 h) |
| `GET /api/ble` | window (default 5 min) | Passive BLE scan summary |
| `GET /api/pilink` | `seconds` | Pi Wi-Fi link history |
| `GET /api/quiet` | `seconds` | Quiet-radio periods |
| `GET /api/events` | window (default 24 h) | Event tags, plus recent texts for suggestions |
| `GET /api/scan` | – | Current scan mode |
| `GET /api/time` | – | How each receiver divides its time: `on` (shares are set), `jobs` with `id`, `share` in percent, `turn_s`, `ready` and `used` (in the last hour, or since the shares were set: `pct`, `turns`, `every_s`, `longest_s`), `bands` with how many rounds of sweeps each waits (`every`), and `extra`: time that went to you and to unknown signals |
| `GET /api/bands` | – | The band catalogue for the band dialog: every band a receiver can hear (group, region, range, `support` and `cost` per receiver, measured or estimated seconds per sweep, `assigned`, `custom`, `last_sweep`), plus `receivers` with their cycle times, `antenna` and `antenna_cm`, and `antennas`: each preset's good and usable ranges in MHz, or the lengths a telescopic one can be set to |
| `GET /api/overview` | `seconds` (60–86400, default 900) | One summary card per band in use: receiver and state, last sweep, interval, sweep time, floor, peak over floor, busy %, a 96-point peak spectrum (`spark`), detections by confidence and the top four, decoded devices |
| `GET /api/audio` | – | What's playing: request (station, mode, receiver, Pi or browser, end time), worker state (`playing`, `level_db`, `squelch_open`), listening browsers |
| `GET /api/audio/receivers` | `mhz` | Receivers that can play that frequency (streaming receivers that tune it) |
| `GET /api/media` | – | The Media page: `heard` (type, label, mhz, mode, decoder, band, first/last, times, live, receivers), `places` (every band/channel that can carry sound, pictures or video, with the receivers that tune it and the bands that sweep it), recent pictures. Detections from `/api/classify` and the timelines carry a `media` field |
| `GET /api/channels` | – | The Police & Fire page: `selected` channels (when last heard, times, sweeping band, playable), `location`, `data` (the downloaded list), `ranges` |
| `GET /api/channels/near` | – | Agencies near the location with their channels, nearest first |
| `POST /api/channels/<what>` | JSON | `data` downloads the US list; `location` {`q` or `station`, `miles`, `clear`}; `pick` {`agency`, `state`, `mhz`?, `on`}; `add` {`mhz`, `agency`, `cat`, `modes`, `tone`}; `import` {`csv`}; `remove` {`ids` or `all`}; `set` {`id`, `mute`} or {`id`, `tone`, `gate`} |
| `POST /api/audio/start` {`mode`: `follow`} | JSON | Follow the picked channels: `pi` plays on the Pi, `quiet` only logs, both for `minutes`; otherwise stream it like any session. `POST /api/audio/skip` leaves the current channel for a minute. State and `calls` are in `GET /api/channels` |
| `POST /api/audio/start` {`mode`: `follow`, `what`: `walkies`} | JSON | Scan the walkie-talkie channels; `mhz` and `code` (`67.0`, `DCS 023`) stay on one channel, `record` overrides the setting |
| `GET /api/walkies` | `limit`, `mhz` | The Walkies page: `channels` (group, muted, `codes` scans keep to, `heard_codes`), `groups`, `calls`, `codes`, `following` |
| `POST /api/walkies/set` | JSON | {`group`, `on`}, {`mhz`, `mute`}, {`mhz`, `code`, `on`}, {`add`: MHz, `name`}, {`remove`: MHz} or {`record`} |
| `POST /api/walkies/delete` | JSON | {`ids`} or {`all`}: conversations and their recordings |
| `GET /api/walkies/audio` | `file`, `download?` | A recorded conversation (WAV) |
| `GET /api/pictures` | – | `pictures`: decoded pictures, newest first: id, kind (`wefax`, `sstv`, `satellite`, `video`), mode, mhz, started, lines, state (`receiving`, `done`, `partial`), file. `tries`: the last tries for a picture, newest first (ts, kind, mhz, seconds, got, why when there was none). `sources`: each kind of picture with `state` (`ready`, `weak`: the antenna doesn't suit it, `no`) and `need` |
| `GET /api/picture` | `file` | One picture (PNG) |
| `GET /api/recordings` | – | The schedule (with each one's next start), presets, station settings, upcoming satellite passes, orbit ages |
| `GET /api/baseband` | – | Raw I/Q recordings: file, mhz, fs, seconds, bytes, state (`recording`, `recorded`, `decoding`, `decoded`, `failed`), whether the file is still kept; `satdump` installed or not |
| `GET /api/baseband/file` | `file`, `download?` | A raw recording (8-bit unsigned interleaved I/Q, `cu8`) |
| `POST /api/audio/start` {`mode`: `aircraft`} | JSON | Stay on 1090 MHz and store aircraft every 5 s: for 45 s, extended by `POST /api/audio/keep` {`id`}, or for `minutes` |
| `GET /api/aircraft` | – | For the map: the scanner's position if set, receivers that can stream 1090 MHz, how often they listen, the live session |
| `GET /api/audio/stream` | `id` | The audio: raw 16-bit little-endian mono PCM, `X-Audio-Rate` (31250) header, for as long as you read it |
| `GET /api/tokens` | – | MCP API tokens: `{tokens: [{id, name, hint, scope, created, last_used, last_ip}], required}` (never the tokens themselves) |
| `GET /api/hw` | `force=1` to refresh | Hardware chips (receivers also carry `ranges` `[[lo, hi], …]` MHz and `range_label`, plus "Can scan" and "Bands it can sweep" detail rows): every receiver (`receiver: true`, built from its plugin's status, settings form and actions), devices the plugins found that aren't receivers yet (`candidate: true`, e.g. a new ESP32 to flash; `prompt: true` asks the user), Bluetooth, Pi Wi-Fi, touchscreen, power, USB; each with details, config fields, actions and a running `job` |
| `GET /api/iq` | – | `{request, sessions}`: the current or last I/Q dwell request, and saved sessions (newest first) |
| `GET /api/iq/result` | `id` | The full analysis of one I/Q session |
| `GET /api/iq/demod` | `id`; a burst: `group` and `example` (from the analysis), or `cap`, `start`, `n`; optional `center_mhz`, `bw_khz`, `burst_only=1`, `mode=auto\|ook\|fsk\|fm\|am` | Demodulate a burst to pulses, symbols and bits (see [mcp.md](mcp.md): the `demodulate` tool) |
| `GET /api/iq/samples` | as `/api/iq/demod`, plus `format=pairs\|base64`, `max_samples`, `raw=1` | Raw I/Q of a burst: tuned, filtered and decimated, or as captured |
| `GET /api/iq/picture` | as `/api/iq/demod` without `mode`; `json=1` for base64 with notes | PNG: spectrogram, strength and frequency over time |
| `GET /api/decoded` | window (default 1 h); optional `band`, `kind`, `trail=1` | Aircraft, stations, lightning and sensors that decoders read, one entry each ([decoded.md](decoded.md)) |
| `GET /api/cars` | – | Every car ever heard by its tire sensors, however long ago, and how many hours the scanner listened on each band they were heard on (`listened_h`) |
| `POST /api/cars` | `{"id": "3", "name": "Ours"}` or `{"id": "3", "forget": true}` | Name a car, or delete its log |
| `GET /api/decoded/history` | `kind`, `id`, `model` for a sensor; window (default 24 h) | How one of them changed, such as the songs a station played; for `kind=car`, every visit in its log |
| `GET /api/unknowns` | optional `state`, `band` | Unknown signals and counts per state ([unknown-signals.md](unknown-signals.md)) |
| `GET /api/unknowns/one` | `id` | One, with its captures and what they demodulated to |
| `GET /api/classifiers` | – | Learned classifiers |
| `GET /api/iq/file` | `id`, `ext=sigmf-meta\|sigmf-data` | Download the SigMF files |

## Changing things

| Endpoint | Parameters / body | Effect |
| --- | --- | --- |
| `POST /api/scan` | `mode=full`, or `mode=focus&lo=&hi=` (0.5–300 MHz wide, within a receiver's range) | Focus mode on or off |
| `POST /api/iq` | `lo`, `hi` (MHz), optional `n` (2–60 active captures, default 24), `seconds` (3–120, default 20), `msps` (million samples a second: a lower rate records longer at a time on an ESP32), `gapfree=1` (record `seconds`, 0.1–60, default 5, without a break and leave the silence out; needs an ESP32-C5 with the `REC` firmware), `squelch_db` (with `gapfree`: keep what is this far over the noise, default 6; 0 keeps everything), `by=page` (sent by the web page: counts among the 40 captures kept for it, not the 20 kept for programs) | Queue an I/Q dwell on the receiver that sweeps that band. 400 if one is already running or the range is too wide (about 0.85 × the receiver's filter). |
| `POST /api/video/still` | JSON `{mhz}` | Record a quarter second around `mhz` on an ESP32-C5 and try to make a still picture of analog video. Returns the request, followed like any capture with `GET /api/iq`; the result (`/api/iq/result`) has `still`: `found`, and either `file` (for `/api/picture`), `standard`, `fields`, `snr_db`, `moving`, `covered_pct`, or `why` not |
| `POST /api/quiet` | `minutes` (1–240) | Turn the Pi's Wi-Fi and Bluetooth off for N minutes |
| `POST /api/quiet/end` | – | Turn them back on now |
| `POST /api/events` | JSON `{text, ts}` adds; `{id, text?, ts?}` edits | Event tags |
| `POST /api/events/delete` | JSON `{id}` | Delete a tag |
| `POST /api/netlabel` | JSON `{kind, key, owner?, name?}` | Label a network: `kind` `ap` (key = `ap_id` from `owners.aps`), `ssid` or `bssid`; `owner` `mine`, `neighbour` or `auto`; `name` (`""` clears it) |
| `POST /api/hw/config` | JSON `{device, key, value}` | `enabled` (receiver on/off), `bands` (assignment), `antenna` (a preset), `antenna_cm` (the length a telescopic antenna is set to, or null), or any key in that receiver's settings form (validated against the plugin's min/max; e.g. `gain`, `dwell_ms`, `raw_every`, the C5's survey intervals, the RTL-SDR's `ppm` and `bias_tee`) |
| `POST /api/time` | JSON `{rx, shares?: {job: percent}, turns?: {job: seconds}, every?: {band: rounds}, on?}` | Divide a receiver's time. Jobs left out share the rest in the proportion they had; `on: false` goes back to its own clocks and keeps the numbers. Answers like `GET /api/time` |
| `POST /api/audio/start` {`mode`: `sensors`, `band`} | JSON | Stay on `ism433`, `ism315`, `sec345` or `ism868` and decode it with rtl_433 every 5 s: for 45 s, extended by `POST /api/audio/keep` {`id`}, or for `minutes` |
| `POST /api/audio/start` | JSON `{mhz, mode?, rx?, pi?, minutes?, squelch?, decoder?}` | Start playing a station: `mode` `auto`, `am`, `wfm`, `nfm`, `usb`, `lsb` or `soundlink` (5729.5–5733.5 MHz, [a soundbar's wireless link](soundbar-link.md), needs an ESP32-C5; `channel` 0 plays all its channels, 1… one of those in the state's `channels`). `pi: true` plays on the Pi for `minutes`; otherwise read `/api/audio/stream`. `decoder` `wefax`, `sstv` or `auto` also makes pictures. Refused while a scheduled recording runs (`force: true` overrides) |
| `POST /api/unknowns/capture` | JSON `{id, seconds?, n?, msps?}` | Capture an unknown signal now; then as `POST /api/iq` |
| `POST /api/unknowns/state` | JSON `{id, state: "dismissed"\|"waiting", note?}` | Dismiss one, or queue it for a new capture |
| `POST /api/classifiers/test` | JSON `{rule, case?}` | Try a classifier without saving it |
| `POST /api/classifiers` | JSON `{rule, case?}` | Add a classifier; 400 if it doesn't fit that case's captures |
| `POST /api/classifiers/delete` | JSON `{id}` | Remove one |
| `POST /api/recordings` | JSON `{label?, mhz, mode, decoder?, minutes, daily ("HH:MM" UTC) or at (unix time), rx?, id?}` | Add (or, with `id`, change) a scheduled recording. `mode: "iq"` records raw I/Q |
| `POST /api/recordings/delete` | JSON `{id}` | Remove one |
| `POST /api/recordings/enable` | JSON `{id, enabled}` | Turn one on or off |
| `POST /api/station` | JSON `{lat?, lon?, sats?, min_el?}` | The Pi's location (kept in its database only) and automatic weather-satellite recording |
| `POST /api/pictures/delete` | JSON `{id}` | Delete a picture |
| `POST /api/audio/channel` | JSON `{id?, channel}` | Play another channel of the soundbar's link that is on, without a break (0: all) |
| `POST /api/audio/stop` | JSON `{id?}` | Stop playing |
| `POST /api/listen/now` | `{band: "fm", turns: 10}` | Read every radio station now instead of waiting for its turn (needs the band assigned to a receiver) |
| `POST /api/custom-range` | JSON `{label, lo, hi, step?, receiver?}` | Add your own band (key `u1`, `u2`…), optionally swept by `receiver` from its next cycle. Refused when no receiver here tunes it |
| `POST /api/custom-range/delete` | JSON `{key}` | Remove a custom range and stop sweeping it |
| `POST /api/tokens` | JSON `{name, scope}` | Make an MCP API token; `scope` `full` or `read`. The response has the `token`, shown this once. Refused (403) from another site's page. |
| `POST /api/tokens/revoke` | JSON `{id}` | Revoke a token |
| `POST /api/hw/action` | JSON `{device, action, confirm?}` | For receivers and devices: `identify`, `flash` (needs `confirm`), `reset`, `hard_reset`, `restart` (its scanner worker), `recover` (USB power-cycle), `ignore`/`unignore`, or a plugin's own action. These are queued for the supervisor (`rx_cmd`); progress shows as the device's `job`. Others: `restart` (Bluetooth scan, touchscreen app), `quiet15`, `radio_on`, `backlight`. |
| `POST /api/sdr/recover` | – | Power-cycle USB and reconnect the ESP32 |

## Examples

```sh
curl -s localhost:8080/api/meta | python3 -m json.tool | head
curl -s "localhost:8080/api/classify?band=wifi5&seconds=600"
curl -s -X POST "localhost:8080/api/iq?lo=2474&hi=2476"           # then GET /api/iq until state=done
curl -s -X POST localhost:8080/api/hw/config -H 'Content-Type: application/json' \
     -d '{"device":"sdr5","key":"zsurvey_every_s","value":600}'
```
