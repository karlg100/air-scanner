# AI assistants (MCP)

The scanner includes an [MCP](https://modelcontextprotocol.io) server, so an AI assistant (Claude Desktop, Claude Code,
or any other MCP client) can ask what's on the air and do anything the web page can. Ask it things like "what's using
channel 6 right now?", "capture I/Q on that 433 MHz signal", or "give the 915 MHz band to the RTL-SDR".

Every tool goes through the same HTTP API the web page uses, with the same checks and limits. A setting out of range is
refused, and flashing needs an explicit confirmation, just as on the page.

## Connecting

The server is `mcp_server.py`. It has no dependencies beyond the app's own and speaks two transports. Setup for each
harness (Claude Code, Claude Desktop, Codex, ChatGPT, OpenCode) is in the
[README](../README.md#connect-your-assistant); the two routes are explained here.

### Claude Desktop (or any stdio client), through SSH

Works from any computer that can SSH to the Pi with a key (no password prompt). Add this to Claude Desktop's config
(Settings → Developer → Edit Config), with your user and host:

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

Restart Claude Desktop. The server talks to the web server on the Pi itself (`http://127.0.0.1:8080`), so nothing
extra is exposed on the network.

### Streamable HTTP: `http://air-scanner.local:8080/mcp`

The web server answers MCP at `/mcp` (POST; JSON responses). For Claude Code:

```sh
claude mcp add --transport http air-scanner http://air-scanner.local:8080/mcp \
  --header "Authorization: Bearer airscan_…"
```

Leave out `--header` if you haven't made any tokens (see below).

Other clients that take a URL work the same way. On the Pi itself, or anywhere that can reach the web server, run the
stdio server against a URL instead:

```sh
AIRSCAN_URL=http://air-scanner.local:8080 python3 mcp_server.py
```

### API tokens

Make tokens on the web page: the **AI access** chip at the end of the Hardware bar. Give each client its own, so you
can see when each was last used and revoke one without touching the others.

- **Open until the first token exists.** With no tokens, `/mcp` accepts any request (as before). Once you make one,
  every `/mcp` request needs `Authorization: Bearer <token>`, and a missing or wrong token gets `401`. Revoke the last
  one and it's open again.
- **Scopes:** *Full access* can do everything the web page can. *Read-only* lists and runs only the tools marked
  read-only (status, spectrum, networks, captures…); anything that changes the scanner is refused.
- **Shown once:** only a SHA-256 hash of each token is stored (table `api_tokens`), so a token is shown once, when
  it's made. Lost it? Revoke it and make another.
- **The SSH (stdio) route needs no token:** SSH already authenticates you, and that server talks to the web server
  on the Pi itself.

### Security

- **Tokens guard `/mcp` only.** The web page and its `/api/*` endpoints still have no login, so anyone who can
  open the page can also make a token. Keep the Pi on a trusted network, or use the SSH route above and firewall
  8080.
- **Browser protection:** requests that carry a browser `Origin` from another site are refused, so a web page can't
  drive the scanner through someone's browser.
- **Actions are labelled:** tools that change things are marked as such (`readOnlyHint: false`, and
  `destructiveHint` for hardware actions, quieting the Pi's radios and deleting tags), so clients can ask before
  running them.

## Tools

| Tool | What it does | Changes things |
| --- | --- | --- |
| `get_status` | Receivers and their health, band assignment, last sweep, scan mode, dBm calibration, power warnings | |
| `list_bands` | Every band: range, bin width, who sweeps it, who could, group, region, custom | |
| `get_band_overview` | One summary per band: receiver, last sweep, sweep time, peak, busy share, detections by confidence, decodes; receivers' cycle times | |
| `add_scan_range` | Define your own band (name, lo, hi MHz, optional step and receiver) | yes |
| `play_on_pi_speaker` | Demodulate a station (AM, FM broadcast, FM voice, USB, LSB; auto by frequency) and play it on the Pi's headphone jack, optionally decoding pictures | yes |
| `stop_audio` | Stop whatever is playing | yes |
| `read_radio_stations` | Go over the whole FM band now and read every station's call sign, name and song (about 3 minutes) | yes |
| `list_media` | Where sound, pictures and video have been heard (frequency and mode to play each) and every place they can be | no |
| `list_safety_channels` | The police, fire and EMS channels being watched, when each was last heard, tones, recent calls | no |
| `list_walkie_talkies` | Conversations heard on handheld radios' channels with their privacy codes, and which channels are scanned | no |
| `scan_walkie_talkies` | Scan those channels, or one with one privacy code; logs and records conversations | yes |
| `find_safety_agencies` | Agencies licensed near the location set on the Police & Fire page, with their channels | no |
| `follow_safety_channels` | Stay on the watched channels and log (or play on the Pi) whichever talks | yes |
| `watch_safety_agency` | Add or remove an agency's channels; the scan ranges follow by themselves | yes |
| `list_pictures` | Decoded pictures: weather fax, SSTV, satellite | no |
| `get_picture` | One picture as an image, for the assistant to look at | no |
| `list_recordings` | The recording schedule, presets, upcoming satellite passes, raw recordings | no |
| `schedule_recording` | Record and decode at a set time (daily UTC or once): fax, SSTV, raw I/Q | yes |
| `delete_recording` | Remove one from the schedule | yes |
| `delete_scan_range` | Remove a custom range | yes |
| `get_hardware` | Every hardware card: state, details, settings with limits, available actions, running jobs | |
| `whats_on_the_air` | Signals identified in a band (label, range, confidence, evidence) | |
| `detection_timeline` | When each kind of signal was present over a longer window | |
| `get_spectrum` | A band's spectrum, summarised: floor, strongest peaks, downsampled trace; latest or over a window | |
| `get_channel_metrics` | Noise floor / level / peak per channel or region over time | |
| `list_wifi_networks` | Networks the radio heard: SSID, BSSID, AP name, yours or a neighbour's, channel, width, dBm, clients | |
| `list_zigbee_networks` | Zigbee / Thread PANs heard | |
| `list_bluetooth_devices` | BLE devices the Pi heard | |
| `list_decoded` | Aircraft, radio stations, lightning, sensors and meters: what each said, on every band | |
| `get_decoded_packets` | Packet decoder results from raw captures, and rtl_433 decodes | |
| `get_pi_wifi_link` | The Pi's own Wi-Fi link over time, and quiet periods | |
| `list_events` | Event tags | |
| `list_iq_captures`, `get_iq_capture` | Saved I/Q captures and their analysis | |
| `demodulate` | A burst from a capture to pulses, symbols and bits: OOK (pulse/gap widths, PWM/PPM/NRZ/Manchester, bits per packet with repeats) or FSK (levels, deviation, symbol rate, bits, preamble, sync word); rtl_433 tried on narrow bursts | |
| `get_iq_samples` | Raw I/Q of a burst, tuned, filtered and decimated (or as captured): up to 1024 `[I, Q]` pairs or 16384 samples in base64 | |
| `get_iq_picture` | A capture as an image: spectrogram, strength and frequency on one time axis | |
| `list_unknown_signals`, `get_unknown_signal` | Signals nothing could name, and what their automatic captures showed ([unknown-signals.md](unknown-signals.md)) | |
| `capture_unknown_signal` | Capture one again, now | yes |
| `resolve_unknown_signal` | Dismiss one, or have it captured again | yes |
| `list_classifiers`, `test_classifier` | Learned classifiers; try one without saving it | |
| `save_classifier`, `delete_classifier` | Add or remove a learned classifier | yes |
| `get_scan_mode` | Full scan or focus | |
| `add_event`, `delete_event` | Add, edit or delete an event tag | yes |
| `set_scan_mode` | Focus on a range, or back to full scan | yes |
| `capture_iq` | Capture and analyse I/Q on a range; waits for the result. `gapfree`: seconds on end without a break (ESP32-C5), with exact burst times | yes |
| `get_video_still` | One black-and-white picture of an analog video signal at 2.4 or 5 GHz, or why there is none | yes |
| `configure_receiver` | Any receiver setting, on/off, bands; the Bluetooth scan on/off | yes |
| `get_scan_time` | How each receiver divides its time: its jobs, their shares, and what they got in the last hour | |
| `set_scan_time` | Give jobs a share of a receiver's time, set the length of turns and how often each band is swept, or go back to automatic | yes |
| `assign_band` | Move a band to a receiver, or stop sweeping it | yes |
| `hardware_action` | Identify, flash (needs `confirm`), reset, restart, USB power-cycle, ignore, plugin actions | yes |
| `quiet_pi_radio` | The Pi's Wi-Fi and Bluetooth off for a while, or back on | yes |
| `label_network` | Mark an AP or SSID as yours or a neighbour's, name it | yes |

### Identifying an unknown signal

The scanner captures unknown signals by itself and keeps those it can't decode: start with `list_unknown_signals`
([unknown-signals.md](unknown-signals.md)). To go after a particular one yourself:

The tools chain together: `whats_on_the_air` (anything only "possible" or unnamed) → `detection_timeline` (when it
appears) → `set_scan_mode` focus on it → `capture_iq` → `demodulate` its bursts → `get_iq_samples` if the AI wants to
work on the samples itself. A prompt that does it:

```
Use the air-scanner tools to find and identify an unknown signal.
1. get_status, then whats_on_the_air for each band (seconds=900). List detections that are only "possible", unnamed, or
   that you can't explain. Pick the most interesting, or the one I name: <freq/band>.
2. detection_timeline (6 h): constant, periodic or bursty? get_spectrum: centre, bandwidth, shape.
3. set_scan_mode focus on centre ± 2x its width; after ~30 s, get_spectrum band=focus to refine centre and width.
4. capture_iq on that range (n=30, seconds=30). Read the burst groups: duration, spacing, bandwidth, modulation.
5. demodulate each interesting group (group=0, 1, ...). For OOK read the pulse/gap widths, line code and bits; for FSK
   the symbol rate, deviation, preamble and sync word. Compare repeated packets to find fixed fields (IDs) and changing
   ones (counters, readings, checksums). If rtl_433 names a device, that settles it. Use get_iq_samples if you need
   to test another idea (another centre, Manchester, inverted bits).
6. Give your identification with the evidence (decoded vs inferred), likely device type, and what you'd need to be
   sure. Then add_event with a one-line summary and set_scan_mode full. Ask before changing receiver settings.
```

What it can't do: decode a protocol nobody knows without enough repeats to compare, or anything outside the
receivers' ranges. ESP-SDR captures are ~16k samples each (0.2–1 ms at their rates), so long, slow packets are cut
off there; an RTL-SDR's captures are longer.

**Output:** spectra are summarised rather than sent as raw arrays, and times are Unix seconds plus ISO strings, to
keep replies small enough for an AI's context. The full data is still on the web page and in the HTTP API
([api.md](api.md)).

## Extending

Add a tool to `mcp_server.py` with the `@tool(name, title, description, properties, required, read_only=...)`
decorator. Have it call the web API (`api("GET" | "POST", path, params, body)`) rather than the database, so the page
and the AI keep doing the same thing. `tests/test_mcp.py` runs the server end to end against a simulated receiver.
