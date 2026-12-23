# User guide

## Web page (`http://air-scanner.local:8080`)

### Sticky bar
- **Time range:** 15 min, 1 h, 6 h, 24 h, 7 d.
  - Dragging on any waterfall's time axis zooms every view to that period, shown as an orange chip.
  - The chip's ✕ returns to live.
- **Peak / Avg:** shows peak-hold or average levels.
- **⚑ Event:** tags "now". See [Event tags](#event-tags).
- **Band pills:** one per band with charts available (2.4 GHz · 5 GHz · DECT · n41, plus any other band in use). Each
  opens or closes that band's charts, the same as **Charts** on its card. The page starts with none open.
  - The band you're looking at gets a ring.
  - The channel pills follow that band.
- **Channel pills:**

  | Band | Pills |
  | --- | --- |
  | 2.4 GHz | Channels 1–13; presets US · EU · All · None; width button 20 / 40+ / 40− |
  | 5 GHz | Channels grouped U1 / U2A / U2C / U3 / U4 (DFS dashed); presets Busy · APs · None; width 20 / 40 / 80 / 160 |
  | DECT | US and EU regions; EU channels 0–9; US carriers 1–5 |
  | n41 | Carriers you add (**+ Carrier**: NR-ARFCN, EARFCN or MHz, plus width; right-click to remove), plus detected carriers |

- **Hardware dot:** the worst device state; click it to jump to the problem.

On phones the bar becomes two rows that scroll sideways. Touch devices get larger targets, and a tap gives the same
readout as a mouse hover.

### Band cards

The page opens on a card per band: every band a receiver sweeps, plus any with data in the time range. A card shows:

- the band's range, the receiver sweeping it and its state;
- a small peak spectrum (the strongest level across the band over the window);
- **Last sweep**, how often it **repeats**, and how long one **sweep** takes (measured once it has run; ≈ while estimated);
- **Sweeps** in the window, the strongest **peak** over the band's floor, and how **busy** the band is (the share of it
  with peaks 8 dB or more over the floor);
- the classifier's findings by confidence, the top few signals, and how many devices rtl_433 decoded.

**Charts** opens the band's full section below (spectrum, waterfall, what's on the air, noise floor). Bands whose
receiver isn't connected shrink to one line.

### Listening (AM, FM, SSB)

**🎧 Listen** (next to Choose bands…) plays a station:

- **Frequency, mode, receiver:** mode **Auto** picks the usual one: FM broadcast for 88–108 MHz; AM for AM broadcast,
  airband and CB; SSB lower below 10 MHz and upper from 10–30 MHz; FM voice elsewhere (NOAA weather, marine, FRS, ham
  repeaters). You can force any of them.
- **Squelch:** silences narrow FM between transmissions.
- **Play here** plays it in the browser. **Play on the Pi** plays it through the Pi's headphone jack, for the minutes
  you set.
- **▶ on a card:** the narrow signals in a card's top list have one, for a one-tap listen.

A bar at the bottom shows what's playing, its signal level and whether the squelch is open, with volume and Stop.

- Audio needs a receiver that streams continuously (an RTL-SDR), not the ESP boards.
- That receiver pauses its sweeps while it plays; its cards say "listening".
- A browser session stops about 45 s after the last listener leaves.

### Media page and one-tap listening

The classifier matches each signal against where stations carry sound, pictures or video, and tags it:
♪ sound (FM and AM broadcast, airband, marine, NOAA weather, walkie-talkies, CB, ham), ▣ pictures (weather fax, SSTV,
Meteor-M) or 📺 video (TV channels, which are digital and can't be shown here).

- Tagged signals show the tag on the spectrum, in the detection list and in the waterfall's details popup, with
  **▶ Listen** (or **▶ Fax** / **▶ SSTV**, which play and decode the pictures). The frequency is snapped to the
  service's channel spacing, since a sweep only knows a signal's centre to within a bin or two.
- The match goes by where a signal is and how it looks in the sweeps, not by listening to it. ▶ means voice or music
  would be there; it can turn out to be data or silence.
- **📻 Media** (next to Listen) opens a page with three lists:
  - **On the air now:** what's been heard in the last few minutes.
  - **Heard before:** every station found, how often and when.
  - **Where to look:** every band and channel that can carry sound, pictures or video. Each says whether a receiver
    sweeps it, can tune it, or whether it needs an HF receiver. **Tune…** opens Listen at the start of the range, and
    **Scan** gives the band to a receiver.
- What's heard is updated every minute from the bands being swept (stored in the `media_seen` table). The page also
  opens at `…:8080/#media`.

An empty spectrum or waterfall now says why: nobody sweeps that band (give it a receiver in Choose bands…), or its
receiver hasn't swept it yet in this window.

### Police & Fire page
**🚒 Police & Fire** finds the public-safety channels near you and watches them.

1. In the US, tap **Download the list** once (about 11 MB, the same file for everyone, see [channel-list.md](channel-list.md)).
2. Type a ZIP code, "Town, ST", or latitude and longitude, and a distance. This is stored only on your scanner.
3. **Add** an agency to watch its police, fire and EMS base and repeater channels, or open it and tick single channels. If a
   town shows only "Local government", its police or fire channels are probably among those: tick them and see what is heard.
4. The scan ranges are made, merged and removed for you. Each one adds a fraction of a second to the dongle's sweep.

**Your channels** lists what was heard last at the top. ▶ **Listen** plays analog channels. Digital, trunked and encrypted
systems show activity at most. "Heard" means a signal was on that frequency during a sweep: the dongle visits each range for a
moment, so short calls are missed, and another agency sharing the frequency counts too.

**▶ Follow** turns the dongle into a scanner radio: it checks every picked channel several times a second, stops on one that
comes on the air, waits 2.5 s for a reply, and moves on. Play it in this browser, on the Pi, or only log the calls for 1 or
8 hours to find out which channels and tones are really used.

- The dongle does nothing else meanwhile: its other bands, meters and sensors included, pause until you stop.
- 🔊/🔇 on a channel leaves it out. **Skip** leaves the current one for a minute.
- **Tones:** many agencies send a steady low tone (CTCSS, "PL") under the speech, and neighbours sharing a frequency use
  different ones. The tones heard are shown on each channel; tap one to play only calls carrying it (they start about a second late).
- P25 and DMR are recognised, logged and skipped. Other digital modes may buzz for a moment.
- The first instant of a call is lost, and only one channel plays at a time.

Outside the US, or for anything missing, use **Add your own**: a frequency and a name, or a CSV file with a frequency column
(exports from scanner and radio programs work; name, tag, mode and tone columns are used when present).

### Pictures: weather fax, SSTV and weather satellites

Some stations send pictures. The scanner turns three kinds into images, shown in a **Pictures** section under the band
cards as they build up line by line. Click one for full size. They're kept for 90 days (`AIRSCAN_IMAGES_KEEP_DAYS`).

- **Weather fax (HF):** coast-guard and weather-service stations broadcast surface analyses, forecasts, ice and wave
  charts on a timetable. Upper sideband, with the dial **1.9 kHz below** the published frequency. The decoder finds
  the start tone, lines the chart up on the phasing signal and stops at the stop tone. Needs an HF-capable receiver.
- **SSTV:** slow-scan TV, mostly from amateurs and, during ARISS events, from the ISS on 145.800 MHz FM. The decoder
  reads the mode from the header (Martin, Scottie, Robot 36, PD 90/120/180) and keeps each line in step with its sync
  pulse.
- **Meteor-M weather satellites:** 137.9 MHz digital (LRPT). These are recorded as raw I/Q while a satellite passes
  over, then turned into pictures by [SatDump](https://github.com/SatDump/SatDump) if it's installed (see below).

**Live:** in **🎧 Listen**, set **Decode pictures** to Weather fax, SSTV or both, then play as usual.

**⏱ Recordings** schedules them:

- **Scheduled:** recordings that run every day at a set time (shown in your time, stored in UTC) for a set number of
  minutes. Presets fill in the main fax stations (US east and west coasts, UK, Germany) and the ISS. Take the times from
  the station's schedule (NOAA publishes `rfax.pdf`).
- **Weather satellites:** tick the box and enter the Pi's latitude and longitude. The location stays in the Pi's own
  database; two decimals is plenty. Orbits come from Celestrak every few hours, and every Meteor-M pass that peaks above
  the elevation you set is recorded automatically. The list shows the next passes and where they cross the sky. A
  137 MHz antenna outdoors (a V-dipole or QFH) makes the difference here.
- **Raw recordings:** the I/Q files, with a Download link (8-bit unsigned I/Q, `cu8`, at 250 kS/s). The newest three
  are kept (`AIRSCAN_BASEBAND_KEEP`); each pass is about 450 MB.

A recording takes over its receiver for its length: it pauses sweeps and ends a browser listening session. While a
recording runs, Listen says so instead of interrupting it.

**SatDump** isn't packaged for the Pi. It can be built from source (a Pi 3 takes a few hours, `make -j1`); put it on
the PATH or set `AIRSCAN_SATDUMP`. The pipeline used is `meteor_m2-x_lrpt` (`AIRSCAN_METEOR_PIPELINE`). Without it,
download the recordings and open them in SatDump on a desktop: Baseband, format cu8, sample rate 250000.

### Antenna

Each receiver has an **Antenna** setting, in its hardware card and at the top of the Bands dialog. The choices:

- Whips: the stock whip, a single-rod telescopic whip, a VHF whip, dual-band 2 m / 70 cm, and 433 / 915 MHz whips.
- Dipoles and wideband: a telescopic dipole, a V-dipole for weather satellites, and a discone.
- Special-purpose: an ADS-B collinear, an active GPS patch, an HF loop or long wire, and the ESP boards' Wi-Fi antennas.

The Bands dialog and the band cards then show whether it suits each band: **good**, **usable**, or **poor** (only
strong local signals will show). For telescopic antennas they show how long to set each arm or the rod: a quarter
wavelength, 7495 / MHz cm, or three quarters where a quarter is shorter than the rod goes. A card that finds nothing on a band the antenna is poor for says so.

### HF

With an HF-capable receiver, the dialog gains an **HF** group: HF survey, AM broadcast, NAVTEX, WWV 5/10/15 MHz,
shortwave broadcast bands, the amateur bands (160–10 m) and 13.56 MHz.

- **An RTL-SDR Blog V4** covers HF itself. It's detected; its hardware card says whether this system's librtlsdr can
  switch HF in (older builds can't).
- **Other dongles** need an upconverter: set **Upconverter offset** (125 MHz for a Ham It Up) in their card, and they
  then cover 0.1–65 MHz instead.
- **House noise:** on HF the classifier finds switch-mode power supply noise (chargers, LED drivers, inverters) as an
  evenly spaced comb and names its spacing.

### Choosing bands (the Bands dialog)

**Choose bands…** (on the cards, or in a receiver's hardware card) lists every band a receiver here can hear.

- **Groups:** Survey, Wi-Fi and Bluetooth, sensors and meters, phones and cellular, aviation, maritime and weather,
  amateur and personal radio, broadcast, satellites, and your own ranges.
- **Per band:** its range and what's there. A menu chooses which receiver sweeps it (or **Off**); "(part)" means the
  receiver covers only part of the band. The time it adds to that receiver's cycle is measured once it has run (≈ while
  estimated). The survey runs on its own schedule.
- **At the top:** each receiver with its range, band count, cycle time and its **antenna** (change it right there;
  the fits update). Tap a receiver to show only the bands it can tune.
- **Filters:**
  - The search box.
  - A US / EU / All filter, remembered per browser.
  - "Only bands being scanned".
  - **Show bands** (any receiver here, or one receiver).
  - **Antenna** (any fit, suits it or usable, suits it).
  - Bands nothing here can tune are hidden unless you tick "Include bands nothing here can tune". The list says how
    many are hidden.
- **+ Your own range:** a name, From and To in MHz and a receiver. Any range a receiver here can tune works, from 20 kHz
  to 3000 MHz wide. The resolution is picked from the width (about 2000 points). It's swept from the receiver's next
  cycle; its charts appear after a page reload. **Delete** removes it.

Every band a receiver sweeps lengthens its cycle, so pick the ones you want to follow.

### Each band section
- **Spectrum:**
  - Live average (blue) and peak (red).
  - Level axis in **dBm≈** where the band is calibrated, otherwise relative dB.
  - Click a frequency to see what's identified there.
  - Drag across a range to get the selection bar (below).
- **Waterfall:** newest at the top. Detected signals are outlined (toggle *Outline detected signals*).
  - Event tags show as violet lines.
  - Quiet-radio periods show as dashed lines.
  - Hover for value and time; the spectrum above replays that moment.
- **What's on the air:** the signals identified in the window, each with a confidence chip:
  - **radio ✓** (purple): confirmed by the C5's own Wi-Fi or 802.15.4 receiver.
  - **high** / **decoded**: packet headers decoded from raw I/Q.
  - **likely** / **possible**: from the spectrum shape alone.
  - **unconfirmed**: guessed, but not found where it was checked.
- **Decoded from raw captures:** decoded 802.11 formats, rates, BSS colours, addresses and SSIDs; BLE advertisers;
  802.15.4 PANs; DECT RFPIs.
- **Networks heard by the radio** (2.4 and 5 GHz): from the C5's survey. Shows SSID, BSSID, your AP's name, channel and
  width (from the AP's own beacon, so exact), signal in dBm, BSS colour, clients and when last heard.
- **Zigbee / Thread heard by the radio** (2.4 GHz): stack, PAN ID, channel, signal, LQI, device addresses (hover the
  count) and frames per channel over the last 6 h.
- **Noise-floor trend** per channel.

### Selection bar (drag across a spectrum or waterfall)
| Button | Does |
| --- | --- |
| **Zoom** | Zooms that band's view to the range. A chip shows the zoom; ✕ resets it. |
| **Capture I/Q** | Dwells on the range and analyses raw I/Q. See [I/Q capture](#iq-capture). |
| **Scan only this range** | Focus mode (asks for confirmation). The owning receiver sweeps only that range at finer resolution, and other bands pause. A **Focus** section appears; **Full scan** returns. |
| **Cancel** | – |

### Full screen and history
- **⛶ Full screen:** on any band's spectrum card. The spectrum and waterfall fill the window, and "What's on the air"
  becomes a side column.
  - The URL becomes `#full-wifi`, `#full-wifi5`, etc., so a bookmark opens straight into it.
  - Esc exits.
- **Scrolling back in time** (full screen):
  - **Grab the waterfall** and pull up for older, down for newer. A mostly sideways drag still selects frequencies.
  - The **wheel or trackpad** scrolls the same way; Shift makes it faster.
  - **Shuttle bar:** ⏮ oldest (14 days back) · ⏪ / ⏩ one screen · ◀ / ▶ a quarter screen · slider · **● Live**.
  - **Keys:** ← → (quarter screen), PgUp/PgDn (one screen), Home (oldest), End (live).
  - Everything that follows the time window moves with it; the spectrum at the top stays live.

### I/Q capture
1. Drag across the signal, then **Capture I/Q**.
2. The receiver that sweeps that band dwells for up to 20 s and keeps up to 24 captures with activity. Each capture is
   about 0.8 ms at 20 MS/s.
3. About 15 s later, an **I/Q captures** box at the top of that band's "What's on the air" shows the verdict. Click it
   for:
   - a spectrogram of the busiest capture, with your selection dashed;
   - a strip with one spectrum per capture;
   - burst groups: what each is, where, how wide, durations, SNR;
   - decoded packets;
   - **SigMF downloads**, which open in inspectrum, Universal Radio Hacker, GNU Radio or SDR++.

Tips:
- Select a little wider than the signal.
- A signal that only appears at certain times has to be on air when you capture it.
- Bursts below about 10 dB SNR come out as "unknown modulation".

### Event tags
- **Adding a tag:**
  - ⚑ in the bar tags now.
  - Clicking a waterfall's time axis tags that moment.
  - Right-clicking a waterfall or floor chart tags the time under the cursor.
- **The pop-up** lets you adjust the time to the second and suggests recent tags.
- **The Event tags card** lists the tags in the window. Hovering a row replays the spectrum; clicking edits it.
- **Automatic tags:** the system adds its own for gain changes, band moves and receivers switched on or off, because
  those change what the levels mean.

### Your networks

Under the 2.4 GHz **Networks heard by the radio** table, **Your networks** lists every access point and SSID the
receiver's own radio has heard (an ESP32-C5 receiver is needed for this), and which ones are yours.

- **Found automatically:** the Pi's own Wi-Fi link tells it which network is yours.
  - The SSID the Pi is connected to is yours.
  - So is every access point broadcasting that SSID, and everything else those APs broadcast (an IoT or hidden SSID).
  - Everything else counts as a neighbour.
  - It works with any brand of AP: an AP's several BSSIDs are grouped by how close their addresses are.
  - While the Pi's Wi-Fi is off (quiet mode), the last network it was connected to still counts. On a Pi that has
    only ever used Ethernet, nothing is marked as yours until you mark it.
- **Change it:** set an AP or an SSID to **yours** or **neighbour**, or back to **auto**.
  - Marking an SSID as yours makes every AP carrying it yours.
  - Marking an AP as a neighbour (a flat downstairs on the same SSID name, say) overrides that.
- **Name things:** give your APs names (Basement, 2nd Floor), and label neighbours' APs and SSIDs if you like. The
  names show in the networks tables, the decoded-address tables and the classifier's evidence.

An old `ap_names.json` (BSSID bytes 2–5 → name) is imported once as names. Labels are stored in the database
(`net_labels`), not in a file.

### Hardware bar and settings
Click a chip to see its details, settings and actions. Each receiver's chip shows the frequencies it can tune
(e.g. *1.85–2.85 GHz*); its card lists them under **Can scan**, with the bands that fall inside under **Bands it can
sweep** (and the part it hears, when it only covers part of a band). Hover a band pill for that band's range. Receivers are plug and play: plug one in and it appears here within
a few seconds, gets the bands nobody else sweeps, and starts scanning. Each one is run by a plugin
([plugins.md](plugins.md)), so the card shows that plugin's settings.

| Chip | Settings / actions |
| --- | --- |
| Each receiver (ESP32 SDR, ESP32-C5 SDR, RTL-SDR, …) | **ON/OFF** pill; **Bands to scan** pills (greyed if it can't receive a band, ½ for partial); then its plugin's own settings: gain and dwell per tuning for all; n41/DECT cadence and raw captures for the ESP32s; radio survey, labelled captures and Zigbee/Thread survey for the C5; frequency correction (ppm) and bias tee for an RTL-SDR. Actions: reset the board, restart its scanner, power-cycle USB. |
| Bluetooth | Passive scan on/off, restart |
| Pi Wi-Fi | Quiet 15 min, radio on now |
| Touchscreen | Restart app, screen on/off |
| Power | Under-voltage and throttling flags |
| AI access | Not hardware: API tokens for AI assistants using the MCP endpoint. Make one (full access or read-only; it's shown once), see when each was last used, revoke. With no tokens the endpoint is open to your network. See [mcp.md](mcp.md). |
| New device | Something a plugin found that isn't a working receiver yet: a new ESP32 (Identify, Flash ESP-SDR with a second tap to confirm), or an RTL-SDR the kernel's TV driver or a missing library is blocking (the card says which). Ignore hides it. See [flashing.md](flashing.md). |

**Quiet Pi radio** turns the Pi's own Wi-Fi and Bluetooth off for 15 min or 1 h, for clean measurements. The scanner
keeps recording, and a timer turns the radios back on even if the web server stops.

## Touchscreen (PiTFT 3.5")
- **Top bar:** status pills (receiver offline, quiet radio, new ESP32). Hold it for 3 s to recalibrate touch.
- **VIEW:** Split · Spectrum · Waterfall · Floor.
- **BAND:** Wi-Fi 2.4 · Wi-Fi 5 · DECT · n41 · Focus.
- **CHANNELS:** channels, presets, width.
- **ZOOM:** drag a range, then Zoom / Scan only / Cancel; a tap zooms 4×; press again to reset.
- **DETECT:** Peak/Avg.
- **INFO:** what's on the air.
- **MORE:**
  - time range;
  - quiet radio 15 min / 1 h;
  - full scan;
  - screen off;
  - calibrate touch;
  - reset zoom;
  - mark event;
  - receiver ON/OFF (ESP32, ESP32-C5).
- **Dialogs:** receiver-offline and new-board dialogs appear here too.
