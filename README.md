# ESP Air Scanner

A home RF monitor built from a Raspberry Pi, cheap ESP32 chips running
[ESP-SDR](https://github.com/karlg100/esp-sdr) (receive-only spectrum firmware) and, optionally, an RTL-SDR dongle. It
sweeps 2.4 GHz and 5 GHz Wi-Fi, DECT and cellular band 41, and with the dongle anything from 24 to 1766 MHz. It keeps
14 days of history, and works out what is on the air. It does that with three tools:
- a spectral classifier;
- packet decoders that run on raw I/Q;
- the ESP32-C5's own Wi-Fi and 802.15.4 receivers.

Everything is listen-only.

- **Web UI:** `http://air-scanner.local:8080`, with:
  - live spectrum, waterfall and noise-floor trends per band;
  - what's on the air, and the networks the radio hears;
  - a frequency map of every band, showing what your receivers and antennas can hear;
  - I/Q capture on any range;
  - everything decoded, by kind: aircraft on a map, radio stations and their songs, lightning, sensors, meters, cars, Bluetooth and Zigbee devices;
  - with an RTL-SDR: listening to stations, police, fire and EMS channels near you, walkie-talkies, and pictures sent by radio;
  - how each receiver divides its time;
  - hardware status and settings.
- **Touchscreen UI** on an Adafruit PiTFT 3.5" fitted to the Pi.

![The scanner page: spectrum, waterfall and the signals found](docs/images/overview.png)

<table>
<tr>
<td width="50%"><img src="docs/images/bands.png" alt="Band dialog: a map of the spectrum with every band, and what each receiver and its antenna hear"><br><sub>Choosing a band on the frequency map, with each receiver's reach and antenna</sub></td>
<td width="50%"><img src="docs/images/antenna.png" alt="Antenna dialog: response curve, length slider and a gallery of antennas"><br><sub>Where an antenna hears best, and which of your bands it suits</sub></td>
</tr>
<tr>
<td><img src="docs/images/iq-capture.png" alt="I/Q capture analysis"><br><sub>I/Q capture on a selected range: spectrogram, bursts, modulation, decoded frames, SigMF download</sub></td>
<td><img src="docs/images/wifi5.png" alt="5 GHz Wi-Fi band"><br><sub>5 GHz Wi-Fi with U-NII sub-bands and DFS channels, on a light theme</sub></td>
</tr>
<tr>
<td><img src="docs/images/decoded.png" alt="Decoded page: a map of aircraft above cards of what was decoded"><br><sub>Everything decoded: aircraft on the map, stations, sensors and more</sub></td>
<td><img src="docs/images/scan-time.png" alt="Scan time dialog: a share of each receiver's time per job"><br><sub>Dividing a receiver's time between its jobs</sub></td>
</tr>
<tr>
<td><img src="docs/images/walkies.png" alt="Walkies page: channels and the conversations heard on them"><br><sub>Walkie-talkie conversations, recorded with their privacy codes</sub></td>
<td><img src="docs/images/pictures.png" alt="Pictures page: weather fax and slow-scan TV"><br><sub>Pictures sent by radio, and what can be received here</sub></td>
</tr>
<tr>
<td><img src="docs/images/touchscreen.png" alt="PiTFT touchscreen UI"><br><sub>The 480×320 PiTFT touchscreen</sub></td>
<td><img src="docs/images/phone.png" alt="Web UI on a phone" width="60%"><br><sub>The same page on a phone</sub></td>
</tr>
</table>

<sub>The screenshots show made-up signals, networks and places.</sub>

## What it does

| Area | Summary |
| --- | --- |
| Receivers | **Plug-and-play plugins** ([docs/plugins.md](docs/plugins.md)): ESP-SDR boards (original ESP32 1.85–2.85 GHz on a CH340; Seeed XIAO ESP32-C5 2.2–2.65 + 5.15–5.9 GHz on native USB) and RTL-SDR dongles (24–1766 MHz). Each plugin manages its own discovery, firmware, resets and settings. Each band is assigned to one receiver from the web page. |
| AI assistants | An MCP server ([docs/mcp.md](docs/mcp.md)): Claude or any MCP client can query everything and do anything the web page can, over SSH or `http://…:8080/mcp` (with optional API tokens, full or read-only, made on the web page). |
| Bands | Wi-Fi 2.4 GHz, Wi-Fi 5 GHz (UNII-1…4, DFS marked), DECT (EU + US 6.0), cellular n41; with an RTL-SDR, 433/868/915 MHz ISM, 1090 MHz ADS-B and a catalogue of opt-in bands (airband, marine, weather, FM, amateur, HF and more); your own ranges; plugins can add more. Plus *focus mode* on any range. |
| Levels | Relative dB at fixed gain; **approximate dBm** on C5-swept bands, calibrated from the C5 modem's noise floor. |
| Identification | Spectral classifier (Wi-Fi channels and widths, BLE, Bluetooth hopping, Zigbee/Thread, DECT, LTE/NR blocks, microwave ovens, receiver spurs). |
| Decoders | 802.11 (OFDM L-SIG/HT/VHT/HE, legacy MAC, 802.11b DSSS), BLE advertising, IEEE 802.15.4, DECT, LTE/NR numerology. All numpy-only. |
| Radio confirmation | The C5's own Wi-Fi receiver surveys every channel (SSIDs, BSSIDs, real channel widths, BSS colour, clients, dBm). Its 802.15.4 receiver surveys Zigbee/Thread PANs. Detections the radio confirms are marked **radio ✓**. |
| Aircraft | With an RTL-SDR: 1090 MHz (ADS-B) and 978 MHz (UAT, US) on an offline map, with callsign, altitude, speed, tail number and airline; airliners' text messages (ACARS); weather for pilots. |
| Radio stations | With an RTL-SDR: call sign, name, song and genre of FM stations from RDS and HD Radio. The FM band and channel spacing follow the scanner's location. |
| Lightning | With an RTL-SDR: flashes heard as impulses near 53 MHz, marked on the waterfall ([docs/lightning.md](docs/lightning.md)). |
| Sensors, meters and cars | With an RTL-SDR: rtl_433 for weather stations, remotes, doorbells and meters; tire pressure sensors grouped into cars, with a decoder for weak ones ([docs/decoded.md](docs/decoded.md)). |
| Other data | With an RTL-SDR: weather alerts (SAME), pagers (POCSAG, FLEX), ships (AIS), amateur packet radio (APRS), weather balloons (RS41) and LoRa. |
| Devices nearby | One list of Bluetooth, Zigbee and Thread devices, joined from the Pi's Bluetooth chip, the C5's 802.15.4 radio and raw samples. |
| Unknown signals | Signals nothing can name are recorded and examined by themselves, and can become learned classifiers ([docs/unknown-signals.md](docs/unknown-signals.md)). |
| Listening and pictures | With an RTL-SDR: AM, FM and SSB audio in the browser or on the Pi's speaker; HF weather fax and SSTV decoded to pictures; a recording schedule; Meteor-M weather-satellite passes predicted and recorded (pictures via SatDump if installed). With an ESP32-C5: a still picture from analog video, and [a soundbar's wireless speaker link](docs/soundbar-link.md) as sound. |
| Police & Fire | With an RTL-SDR: agencies near a ZIP code or town from FCC licences (US; elsewhere by hand or CSV), ranges made for you, and a follow mode that plays or logs whichever channel is talking, with CTCSS tones. Analog and P25 are played; DMR and encrypted calls are logged with talkgroup and radio number. The location stays on the Pi. See [docs/channel-list.md](docs/channel-list.md). |
| Walkie-talkies | With an RTL-SDR: scan FRS/GMRS, MURS and business handheld channels, stop on whoever talks, record each conversation, and read its privacy code (CTCSS or DCS). Listen or scan by channel and code. |
| I/Q capture | Select a range and choose *Capture I/Q*: bursts are measured, classified and decoded, and the samples are saved as SigMF. An ESP32-C5 can also record for seconds without gaps, over USB or faster [over SPI](docs/esp32-spi.md). |
| Scan time | Give each job of a receiver a share of its time from the page, or leave it automatic. |
| History | SQLite with 14-day retention. Waterfall scrolls back through history, event tags, Pi Wi-Fi link tracking, "quiet Pi radio" mode. |
| Hardware | Status chips, per-receiver settings, flashing new ESP32 boards from the web page, receiver on/off, USB power-cycle recovery. |

## Hardware

| Part | Tunes | Bands | Buy |
| --- | --- | --- | --- |
| Raspberry Pi 5 4 GB (recommended), or a Pi 3 Model B (the reference build) | – | – (its Bluetooth: passive BLE scan) | [Pi 5](https://www.amazon.com/Raspberry-Pi-4GB-Board-Only/dp/B0HRMW8Q7L) · [Pi 3](https://www.amazon.com/Raspberry-Pi-3-Model-B/dp/B082QN6L1N) |
| Official power supply | – | – | [Pi 5 27 W](https://www.amazon.com/Official-Type-C-Supply-Raspberry-Length/dp/B0D2XRWQZL) · [Pi 3 12.5 W](https://www.amazon.com/Raspberry-Pi-12-5W-Micro-Supply/dp/B0HSFM2X44) |
| Seeed Studio XIAO ESP32-C5: the main receiver | 2200–2650 and 5150–5900 MHz | Wi-Fi 2.4 GHz, Wi-Fi 5 GHz, n41 (to 2650 MHz); its own radio also surveys Wi-Fi networks and Zigbee/Thread | [Amazon](https://www.amazon.com/clp/B0GWQ8K461) · [pre-soldered](https://www.amazon.com/clp/B0GWPZR8C6) · [3-pack](https://www.amazon.com/Studio-ESP32-C5-Development-Bluetooth-Projects/dp/B0HMR2FVG6) |
| ESP32 CH340 dev board (optional) | 1850–2850 MHz | Wi-Fi 2.4 GHz, DECT, n41 | [Amazon](https://www.amazon.com/AITRIP-Development-Microcontroller-Integrated-Amplifiers/dp/B0B19KRPRC) |
| RTL-SDR dongle (optional): Nooelec NESDR SMArt v5 | about 24–1766 MHz | 433, 868 and 915 MHz ISM (with rtl_433 decoding), 1090 MHz ADS-B; not 2.4/5 GHz | [Amazon](https://www.amazon.com/dp/B01HA642SW) |
| Adafruit PiTFT Plus 3.5" touchscreen (optional) | – | – | [Amazon](https://www.amazon.com/480x320-Touchscreen-Raspberry-Pi-assembled/dp/B01MZ2PMNS) |
| Powered USB hub (recommended on a Pi 3) | – | – | [Amazon](https://www.amazon.com/Plugable-Charging-Adapter-Support-Android/dp/B005P2BY5I) |
| 32 GB high-endurance microSD | – | – | [Amazon](https://www.amazon.com/SanDisk-Endurance-microSDHC-Adapter-Monitoring/dp/B07P14QHB7) |

These links come from a search on 12 Dec 2026. They aren't affiliate links, and any equivalent part works. Notes on
each part, and a band-by-receiver table, are in [docs/hardware.md](docs/hardware.md#shopping-list).

## Getting started

1. **Install** Raspberry Pi OS Lite, then run this on the Pi ([docs/install.md](docs/install.md)):

   ```sh
   curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash
   ```

   Add `-s -- --tft` after `bash` if the Pi has the touchscreen. The same command updates a scanner later and keeps its settings and
   recordings; `~/air-scanner/install.sh --rollback` undoes an update.
2. **Flash** the receivers from the web page, or with `scripts/flash.py` / `scripts/flash-esptool.sh`
   ([docs/flashing.md](docs/flashing.md)). Prebuilt images are in `firmware/` and attached to each
   [release](https://github.com/karlg100/air-scanner/releases).
3. **Open** `http://air-scanner.local:8080` and assign bands to receivers ([docs/user-guide.md](docs/user-guide.md)).

## Quick start (existing Pi)

```sh
ssh pi@air-scanner.local
systemctl status airscan-web airscan-rx airscan-tft airscan-ble   # what's running
journalctl -u airscan-rx -f                                          # live receiver log, tagged [sdr24], [sdr5], [rtl0], …
```

To deploy changes from a checkout of this repo: `scripts/deploy.sh pi@air-scanner.local` (see [docs/install.md](docs/install.md#deploying-changes)).

## AI assistants (MCP)

The scanner has a built-in [MCP](https://modelcontextprotocol.io) server, so an AI agent (Claude, Codex, ChatGPT,
OpenCode, or any MCP client) can read everything the web page shows and do everything it can do. It can watch the
spectrum, look up networks, capture and decode signals, and change receiver settings.

The server runs two ways:

- **Over HTTP:** `http://air-scanner.local:8080/mcp`, served by the web server.
- **Over SSH:** run `mcp_server.py` as a local (stdio) server. This needs no token, because SSH already
  authenticates you.

### What the tools cover

| Area | Tools |
| --- | --- |
| Overview | `get_status`, `get_band_overview` (a summary per band), `list_bands`, `get_hardware` (each receiver's state, frequency range, settings and actions) |
| What's on the air | `whats_on_the_air`, `detection_timeline`, `get_spectrum`, `get_channel_metrics` |
| Networks and devices | `list_wifi_networks` (yours vs neighbours'), `list_zigbee_networks`, `list_bluetooth_devices`, `list_decoded` (everything decoded, by kind), `get_decoded_packets` (802.11, BLE, 802.15.4, DECT, rtl_433 sensors), `get_pi_wifi_link` |
| Signal forensics | `get_scan_mode`, `set_scan_mode` (focus on a range), `capture_iq`, `list_iq_captures`, `get_iq_capture`, `demodulate` (pulses, symbols and bits), `get_iq_samples` (raw I/Q) |
| Unknown signals | `list_unknown_signals`, `get_unknown_signal`, `get_iq_picture`, `capture_unknown_signal`, `resolve_unknown_signal`; `list_classifiers`, `test_classifier`, `save_classifier`, `delete_classifier` |
| Listening and pictures | `list_media`, `play_on_pi_speaker`, `stop_audio`, `read_radio_stations`, `get_video_still`, `list_pictures`, `get_picture`, `list_recordings`, `schedule_recording`, `delete_recording` |
| Police & Fire | `find_safety_agencies`, `watch_safety_agency`, `list_safety_channels`, `follow_safety_channels` |
| Walkie-talkies | `list_walkie_talkies`, `scan_walkie_talkies` |
| Notes | `list_events`, `add_event`, `delete_event` |
| Control | `configure_receiver`, `get_scan_time`, `set_scan_time`, `assign_band`, `add_scan_range` / `delete_scan_range` (your own bands), `hardware_action`, `quiet_pi_radio`, `label_network` |

Tools that change something are marked that way in their metadata, so clients can ask you before running them.
Flashing firmware also needs an explicit `confirm`. The full list is in [docs/mcp.md](docs/mcp.md).

### Connect your assistant

**1. Make a token (optional, recommended).** On the web page, open **AI access** at the end of the Hardware bar and
choose **Create**. A token is either *Full access* or *Read-only*; read-only tokens only see the tools that change
nothing. A token is shown once, so copy it then. Once the first token exists, `/mcp` requires one; while there are
none, it's open to your whole network. Keep the token in an environment variable rather than in the config file:

```sh
export AIRSCAN_TOKEN=airscan_…
```

**2. Add the server to your harness.** The examples use `pi@air-scanner.local`; use your own user and host.

<details open><summary><b>Claude Code</b></summary>

```sh
claude mcp add --transport http air-scanner http://air-scanner.local:8080/mcp \
  --header "Authorization: Bearer $AIRSCAN_TOKEN"
```
</details>

<details><summary><b>Claude Desktop</b></summary>

Settings → Developer → Edit Config. Claude Desktop starts local servers, so bridge to the HTTP endpoint with
[`mcp-remote`](https://www.npmjs.com/package/mcp-remote), which needs Node.js. `--allow-http` is needed because the
Pi serves plain HTTP. The space in `Bearer …` goes in `env` rather than `args`, which avoids trouble with spaces in
arguments.

```json
{
  "mcpServers": {
    "air-scanner": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://air-scanner.local:8080/mcp", "--allow-http",
               "--header", "Authorization:${AIRSCAN_AUTH}"],
      "env": { "AIRSCAN_AUTH": "Bearer airscan_…" }
    }
  }
}
```

Or skip the token and go over SSH. This needs key-based login to the Pi:

```json
{
  "mcpServers": {
    "air-scanner": {
      "command": "ssh",
      "args": ["pi@air-scanner.local", "/home/pi/venv/bin/python", "/home/pi/air-scanner/mcp_server.py"]
    }
  }
}
```

Quit Claude Desktop fully (⌘Q) and reopen it after editing. If it doesn't connect,
`~/Library/Logs/Claude/mcp-server-air-scanner.log` says why.
</details>

<details><summary><b>Codex (CLI and IDE extension)</b></summary>

In `~/.codex/config.toml`:

```toml
[mcp_servers.air-scanner]
url = "http://air-scanner.local:8080/mcp"
bearer_token_env_var = "AIRSCAN_TOKEN"
```

Or over SSH, with no token:

```toml
[mcp_servers.air-scanner]
command = "ssh"
args = ["pi@air-scanner.local", "/home/pi/venv/bin/python", "/home/pi/air-scanner/mcp_server.py"]
```

Check it with `codex mcp list`.
</details>

<details><summary><b>ChatGPT (web)</b></summary>

ChatGPT's custom MCP servers (Plugins → **+** → *Add custom MCP server*) connect from OpenAI's cloud, and offer
OAuth or no authentication rather than a bearer token. So they can't reach a Pi on your home network directly. Use
OpenAI's [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels): its `tunnel-client`
runs on the Pi, opens an outbound connection to OpenAI and starts the scanner's stdio server itself. There's no port
to open and no token to manage. You need a tunnel id from OpenAI's Platform tunnel settings and a runtime API key:

```sh
export CONTROL_PLANE_API_KEY=sk-…
tunnel-client init --profile air-scanner --tunnel-id tunnel_… \
  --mcp-command "/home/pi/venv/bin/python /home/pi/air-scanner/mcp_server.py"
tunnel-client run --profile air-scanner
```

Then choose **Tunnel** under *Connection* when you add the server in ChatGPT. Which plans and workspaces get tunnels
is up to OpenAI; see their docs. Don't open port 8080 to the internet instead: the web page itself has no login.
</details>

<details><summary><b>OpenCode</b></summary>

In `opencode.json` (in the project, or `~/.config/opencode/`):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "air-scanner": {
        "type": "remote",
        "url": "http://air-scanner.local:8080/mcp",
        "oauth": false,
        "headers": { "Authorization": "Bearer {env:AIRSCAN_TOKEN}" }
      }
    }
  }
}
```

Or over SSH: `"type": "local", "command": ["ssh", "pi@air-scanner.local", "/home/pi/venv/bin/python",
"/home/pi/air-scanner/mcp_server.py"]`.
</details>

**Any other client:** use the Streamable HTTP URL with an `Authorization: Bearer` header, or the stdio command
`ssh pi@air-scanner.local /home/pi/venv/bin/python /home/pi/air-scanner/mcp_server.py`.

The Claude Desktop (HTTP with a token, and SSH) and Claude Code setups were tested against a live scanner. The
Codex, OpenCode and ChatGPT entries follow those projects' documentation as of December 2026.

### What an agent can do with it

You ask in plain language; the agent picks the tools and reads the results. For example:

> **You:** Why does my Wi-Fi feel slow upstairs in the evening?
>
> **Agent:**
> - `get_status`: both receivers are healthy and sweeping.
> - `whats_on_the_air` (2.4 GHz): your AP is on channel 6, confirmed by 40 decoded packet headers and beacons. Seven
>   other networks share that channel. There's also Bluetooth hopping across the band.
> - `list_wifi_networks` (neighbours): the strongest neighbour is on channel 6 too, at −58 dBm.
> - `detection_timeline` (24 h): traffic on channel 6 rises from about 6 pm. Short wideband bursts at 7:10 pm look
>   like a microwave oven.
> - `get_pi_wifi_link`: the Pi's own link dropped to a lower rate in the same window.
>
> *"Channel 6 is crowded in the evening, and something like a microwave adds bursts around dinner time. Channel 1 is
> the quietest 2.4 GHz channel here. Your upstairs AP's 5 GHz channel (52–64) is clear, so steering clients to 5 GHz
> would help most. Want me to tag 7:10 pm as 'microwave?' on the charts?"*

Signal forensics works the same way. Ask *"What's that burst near 433.9 MHz?"* and the agent focuses on it, runs
`capture_iq`, then `demodulate`. It reports something like *"on-off keyed, PWM, 225/415 µs pulses, an 88-bit packet
sent 3 times; rtl_433 identifies an Acurite 00275rm temperature sensor, id 3253, 16.7 °C"*. When nothing recognises
the signal, it compares the repeated packets itself to find the fixed ID and the changing fields.

### Use cases

- **Wi-Fi channel planning:** find the quietest 2.4 and 5 GHz channels from real occupancy rather than one scan. Your
  AP controller's own MCP server, if it has one, can then apply the change.
- **Interference hunting:** "Wi-Fi drops every night at 7" becomes a timeline query, plus a capture to identify the
  culprit: a microwave oven, a baby monitor, an analogue video sender, a DECT base.
- **Identify unknown signals:** find, focus, capture, demodulate, explain. There's a ready-made prompt in
  [docs/mcp.md](docs/mcp.md#identifying-an-unknown-signal).
- **Device inventory:** what's transmitting nearby: Wi-Fi networks and clients, Zigbee/Thread networks, BLE devices,
  and 433/868/915 MHz sensors and remotes decoded by rtl_433 (with an RTL-SDR).
- **Labelling the neighbourhood:** "these three SSIDs are mine, that one is the neighbour's printer". The agent calls
  `label_network`, and the labels show on the web page and the touchscreen.
- **Before/after experiments:** tag an event, change something (move an AP, power off a device, `quiet_pi_radio`),
  then compare the channel metrics either side of the tag.
- **Scheduled reports:** a daily or weekly agent run with a read-only token: new networks, busiest hours, anything
  unusual.
- **Keeping the hardware healthy:** "is everything working?" checks receiver state and power warnings, and can restart
  a stuck scanner. Anything disruptive, like flashing or a USB power cycle, asks you first.

### From an unknown signal to a new detector

Signals nothing recognises are recorded by themselves, and an assistant can take it from there
([docs/unknown-signals.md](docs/unknown-signals.md)). Three that really happened on the reference build:

**The "pagers" that were the scanner's own screen** (solved, now a built-in detector)

1. **Noticed:** a strong burst near 434.35 MHz every 1.5 seconds or so, which no decoder could read. Bursts like it on other bands had
   been labelled as pagers, trunked radio and a police channel.
2. **Worked out:** the bursts were about 0.1 s long and broadband, with no data in them. That is how long the PiTFT touchscreen takes to redraw.
   Restarting the screen's program shifted the rhythm of the bursts, which confirmed it. The frequencies fit too: they are multiples of
   1.5625 MHz, the display's pixel clock.
3. **Built:** a check that redraws the screen at irregular moments during a capture, and looks whether the signal follows.
4. **Tested, and fixed:** the first version worked in simulation and failed on the real signals. An assistant connected over MCP ran it, saved the
   captures and compared them with the redraw times. Something else was pulsing on the same frequency, and at others the screen was too weak
   to stand out. The check now compares signal levels, and it recognises the screen in every saved capture that has enough redraws to judge.
5. **Confirmed on the air:** it named the screen at 434.35 MHz with 4 of 4 redraws heard and nothing as loud at 114 other moments. Then it went on by itself and
   found that two "aircraft voice" channels were the screen as well.

**A hopping network at 902–928 MHz** (now a learned classifier; whose network it is, is a guess)

1. **Noticed:** short bursts on many channels, that rtl_433 didn't decode.
2. **Worked out, from the I/Q:** two-tone FSK at 9.6, 19.2 and 38.4 kbaud, on channels 0.5 MHz apart, and always the same 22 bits after the preamble:
   `0011001111110010001110`. That looks like a utility meter network. It is a best guess: no message has been decoded.
3. **Improved:** the automatic captures were too narrow and often held only one of the two tones. They are now wide enough for both.
4. **Built:** with the new captures the assistant tried a rule for those 22 bits, and saved it as a
   [learned classifier](docs/unknown-signals.md#learned-classifiers), without any new code. Signals it has checked carry the name
   *Hopping FSK network, unidentified (meters?)*. Look-alikes in the band get it with a question mark until a capture has checked them.

**Tire sensors too weak to decode** (solved, now a built-in decoder)

1. **Noticed:** an hour of listening at 315 MHz decoded nothing, but a raw recording showed two faint tones that came back about once a minute for 15 ms.
2. **Worked out, from the I/Q:** the length and the two tones fit a Toyota-type tire pressure sensor, the PMV-107J. rtl_433 knows it, but the signal was too weak
   for it. The assistant compared the two tones bit by bit instead, and found four sensors at about 31 psi. Their messages passed the sensor's own checksum.
3. **Built:** a decoder that does the same on the scanner, next to rtl_433.
4. **Tested, and kept strict:** it read 15 of the 21 messages in the recording and nothing false. Repairing damaged messages would have read more, but it produced a wrong
   sensor number that passed every check, so it was left out.
5. **Confirmed on the air:** 41 messages from three of the four sensors in 15 minutes. The fourth is still too weak.

The full tool reference, transport details and security notes are in [docs/mcp.md](docs/mcp.md).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/install.md](docs/install.md) | Building a Pi from scratch, system configuration, services, deploying changes |
| [docs/user-guide.md](docs/user-guide.md) | Using the web page and touchscreen: bands, antennas, history, listening, aircraft, walkie-talkies, pictures, I/Q capture, scan time, settings |
| [docs/hardware.md](docs/hardware.md) | Shopping list, receivers (ESP-SDR, RTL-SDR), power, USB quirks, recovery |
| [docs/esp32-spi.md](docs/esp32-spi.md) | Wiring one or two ESP32 boards to the Pi over SPI, for faster recordings |
| [docs/plugins.md](docs/plugins.md) | Receiver plugins: how hardware is discovered and managed, the interface, writing your own |
| [docs/flashing.md](docs/flashing.md) | Flashing ESP-SDR: web page, `scripts/flash.py`, `scripts/flash-esptool.sh`, recovery, troubleshooting |
| [docs/building-firmware.md](docs/building-firmware.md) | Building the firmware images (`scripts/build-firmware.sh`, branches, ESP-IDF pin) |
| [docs/howto.md](docs/howto.md) | Recipes: add a receiver, move bands, capture I/Q, find a device, update, back up, troubleshoot |
| [docs/architecture.md](docs/architecture.md) | Processes, file map, data flow, database tables, configuration keys, environment variables |
| [docs/identification.md](docs/identification.md) | Classifier, packet decoders, modem layer (Wi-Fi + 802.15.4 surveys), dBm calibration, I/Q analysis, confidence tiers |
| [docs/mcp.md](docs/mcp.md) | AI assistants: the MCP server (Claude Desktop, Claude Code), its tools, security |
| [docs/decoded.md](docs/decoded.md) | Decoded data: how it is stored and shown, Bluetooth and Zigbee, cars |
| [docs/lightning.md](docs/lightning.md) | Lightning: how flashes are recognised, what one dongle can and can't tell |
| [docs/digital-voice.md](docs/digital-voice.md) | P25 and DMR: what is decoded, what isn't and why, trunked systems, adding a system |
| [docs/soundbar-link.md](docs/soundbar-link.md) | A soundbar's wireless speaker link: how it works and how it is played |
| [docs/unknown-signals.md](docs/unknown-signals.md) | Signals the scanner can't name: automatic captures, working them out with an AI, learned classifiers |
| [docs/api.md](docs/api.md) | HTTP API reference |
| [docs/channel-list.md](docs/channel-list.md) | The US police, fire and EMS channel list: source, contents, limits |
| [docs/tools.md](docs/tools.md) | Developer and bench-test scripts in `tools/` |
| [docs/development.md](docs/development.md) | Branches, releases, CI, tests, running the page without a Pi, screenshots |
| [docs/code-review.md](docs/code-review.md) | Code review log |
| [CHANGELOG.md](CHANGELOG.md) | Dated summary of changes |
| [docs/history.md](docs/history.md) | The original build log |

Firmware source lives in the ESP-SDR fork: github.com/karlg100/esp-sdr. The branches are:
- `air-scanner-modem`: what the C5 runs.
- `air-scanner-230k`: the original ESP32 at 230400 baud.
- `modem-layer`: the clean branch for upstream.

The firmware's own protocol reference is `docs/modem.md` in that repo.

## Repository layout

```
*.py, index.html, radio.sh, ap_*.json   the application (deployed to ~/air-scanner on the Pi)
ui/                                      the web page's stylesheet and scripts
receivers/                               receiver plugins: esp_sdr, rtlsdr, sim, and the interface they implement
plugins/                                 your own drop-in plugins (optional)
firmware/<chip>/                         prebuilt ESP-SDR images used by the web page's flasher
install.sh                               the one-command installer
systemd/                                 service units
system/                                  Pi system configuration (journald, watchdog, touch driver, PiTFT, AirPcap)
scripts/                                 install.sh, deploy.sh, flash.py, flash-esptool.sh, build-firmware.sh, merge-db.py, build-channels.py
tools/                                   bench tests, debugging helpers, screenshot tooling
tests/                                   unit tests (pytest), run by CI
.github/workflows/                       CI, releases and the monthly channel list
docs/                                    documentation
```

Not in the repository:
- `data/`: SQLite database, I/Q sessions, touchscreen state.
- `logs/`: flasher logs.
- SSH keys.

## License

ESP Air Scanner is free software under the [GNU General Public License v3.0](LICENSE): you can use, study, share and
change it, and if you distribute a modified version you share its source under the same licence. The firmware images
in `firmware/` are builds of ESP-SDR, also GPL-3.0; [firmware/README.md](firmware/README.md) links the exact source of
each one.

