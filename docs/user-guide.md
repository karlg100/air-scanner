# User guide

## Web page (`http://air-scanner.local:8080`)

The page is one screen: nothing scrolls away. The spectrum and waterfall of one band fill it, with what was found beside them.

- **Top left:** the band on show. Click it (or press B) to choose another in the [band dialog](#choosing-a-band); the arrows
  step through the bands being scanned, in order of frequency.
- **Pages:** Scanner, [Decoded](#decoded-page), Police & Fire, Walkies, Media, Pictures. On a phone they're at the bottom, with a Signals page for the side panel.
- **Top right:** Listen, [Scan time](#scan-time), the [antenna](#antenna) in use, and Receivers, whose dot shows the worst state of any device.
- **Links:** the address follows what you're looking at (`…:8080/#band-wifi`), so any band or page can be bookmarked.

### Choosing a band

The dialog draws the radio spectrum from left to right and puts every band where it belongs on it.

- **The map:** solid bands are being scanned, outlined ones could be, dashed ones are out of reach. The strip under a band says
  how well the antenna suits it. Click a band to open it.
- **Zooming:** click HF, VHF, UHF or SHF, or scroll over the map. Drag to move, and **Show everything** goes back.
- **Receivers:** below the bands, one row each shows the frequencies it reaches and how well its antenna hears there (green, amber,
  red). Click the antenna's name to change it.
- **The list:** the same bands, lowest frequency first, with the last hour's spectrum, what was found and the antenna's fit. Pointing
  at one marks it on the map. The menu on the right chooses which receiver scans it, or none.
- **Filters:** Scanned, Available (anything a receiver here can tune) or All; and US or EU bands. The search looks at names, uses and
  frequencies: `aircraft`, `meters`, `162.55`.
- **Add your own range:** a name, From and To in MHz and a receiver. Any range a receiver here can tune works, from 20 kHz to 3000 MHz
  wide. The resolution is picked from the width (about 2000 points). The ✕ on its row deletes it.

Each receiver sweeps one band after another, so every band added lengthens its cycle. Point at the menu to see how long a sweep takes.
A band nobody scans can still be opened: it offers to start scanning it, and shows what was recorded earlier.

### Antenna

The antenna dialog (top right, or an antenna's name in the band dialog) is where you say what's plugged into each receiver. It changes
what the page tells you, not how the receiver scans.

- **The curve** shows how well the antenna hears across the receiver's range, in dB below its best: green within 3 dB, amber within 10,
  red beyond. The bands you scan are underneath, in the same colours.
- **The gallery** has the usual antennas with their best range and how many of your bands they suit. Click one to preview it: the dashed
  line is the antenna in use now. **Use this antenna** saves it.
- **Telescopic antennas** have a length slider. Set it to what you extended the antenna to, or click a band under the curve to see the
  length it needs: a quarter wavelength, 7495 / MHz cm, or three quarters where a quarter is shorter than the rod goes. With **Best for
  each band** the page assumes you adjust it as you go.

The curves are estimates from each antenna's design, for comparing bands. Where it stands and its cable matter as much. When nothing is
found on a band the antenna is poor for, the signal list says so.

### Spectrum and waterfall

The spectrum shows the last sweep's peak (red) and average (blue), in **dBm≈** where the band is calibrated and relative dB otherwise.
Below it the waterfall has the newest sweeps at the top. Drag the handle between them, at the left, to share the height differently.

| To | Do this |
| --- | --- |
| Go back in time | Scroll, or drag the waterfall up. The slider covers more at once. 14 days are kept |
| Return to the present | **Live**, or End |
| See an earlier spectrum | Point at the waterfall: the spectrum shows that moment, and the readout gives its time and level |
| Zoom in on frequencies | Drag sideways and choose **Zoom**, pinch, or Ctrl/⌘ + scroll. Drag the frequency axis to move; double-click or the blue chip to reset |
| Zoom in on time | Drag along the time axis, or scroll over it. 15m to 7d go back to a fixed length |
| Ask what a signal is | Click its outline, or any frequency, or point at it in the list |

**Peak** shows the loudest level in each step, so short bursts stay visible; **Average** makes steady signals stand out. **Outlines**
turns the boxes round identified signals on and off.

**Channels** next to those buttons are marked on the charts, and are the ones the noise-floor chart follows:

| Band | Channels |
| --- | --- |
| 2.4 GHz | 1–13, with US, EU, All and None; width 20, 40+ or 40− MHz |
| 5 GHz | By U-NII band, DFS underlined; Busy, Mine (your access points') and None; width 20 to 160 MHz |
| DECT | EU and US, or single channels |
| n41 | Carriers found, and ones you add from your phone's NR-ARFCN, EARFCN or a frequency (right-click removes one) |

**Keys:** B bands, [ and ] next band, S side panel, ↑ ↓ and PgUp PgDn through time, ← → through frequency when zoomed, Home oldest, End
live, Esc closes or undoes the last thing.

### The side panel

It covers the band, the period and the frequencies on the charts.

- **Signals:** what was identified, each with how sure that is: **radio ✓** (confirmed by a receiver's own Wi-Fi or 802.15.4 radio),
  **decoded ✓**, **high**, **likely** or **possible** (a guess from its shape). Results of [I/Q captures](#iq-capture) follow.
- **Decoded:** 802.11 formats, rates, BSS colours, addresses and SSIDs; BLE advertisers; 802.15.4 PANs; DECT RFPIs; sensors and meters.
- **Networks** (2.4 and 5 GHz): the Wi-Fi networks an ESP32-C5 hears, with name, channel, width, signal and clients;
  [your networks](#your-networks); Zigbee and Thread networks; Bluetooth devices.
- **Noise:** the noise floor of the marked channels over time.
- **Events:** the [event tags](#event-tags) in the period.

### Listening (AM, FM, SSB)

**Listen** (top right) plays a station:

- **Frequency, mode, receiver:** mode **Auto** picks the usual one: FM broadcast for 88–108 MHz; AM for AM broadcast,
  airband and CB; SSB lower below 10 MHz and upper from 10–30 MHz; FM voice elsewhere (NOAA weather, marine, FRS, ham
  repeaters). You can force any of them.
- **Squelch:** silences narrow FM between transmissions.
- **Play here** plays it in the browser. **Play on the Pi** plays it through the Pi's headphone jack, for the minutes
  you set.
- **▶ Listen** on a signal in the list plays it straight away, and **Listen here** appears when you drag across a range.

A bar at the bottom shows what's playing, its signal level and whether the squelch is open, with volume and Stop.

- Audio needs a receiver that streams continuously (an RTL-SDR), not the ESP boards. One exception: an ESP32-C5 plays the
  [wireless speaker link of a soundbar](soundbar-link.md) (heard from an LG at 5731 MHz). Its **Channel** menu in the player plays all
  channels together or one speaker or the subwoofer alone.
- That receiver pauses its sweeps while it plays.
- On an iPhone or iPad it plays in silent mode too (iOS 16.4 or later; on older ones, turn silent mode off). If a call or the lock
  screen stops the sound, or the browser blocks it, the bar shows **Turn sound on**.
- A browser session stops about 45 s after the last listener leaves.

### Media page and one-tap listening

The classifier matches each signal against where stations carry sound, pictures or video, and tags it:
♪ sound (FM and AM broadcast, airband, marine, NOAA weather, walkie-talkies, CB, ham), ▣ pictures (weather fax, SSTV,
Meteor-M) or video (TV channels, which are digital and can't be shown here).

- Tagged signals show the tag on the spectrum, in the detection list and in the waterfall's details popup, with
  **▶ Listen** (or **▶ Fax** / **▶ SSTV**, which play and decode the pictures). The frequency is snapped to the
  service's channel spacing, since a sweep only knows a signal's centre to within a bin or two.
- The match goes by where a signal is and how it looks in the sweeps, not by listening to it. ▶ means voice or music
  would be there; it can turn out to be data or silence.
- The **Media** page has three lists:
  - **On the air now:** what's been heard in the last few minutes.
  - **Heard before:** every station found, how often and when.
  - **Where to look:** every band and channel that can carry sound, pictures or video. Each says whether a receiver
    sweeps it, can tune it, or whether it needs an HF receiver. **Tune…** opens Listen at the start of the range, and
    **Scan** gives the band to a receiver.
- What's heard is updated every minute from the bands being swept (stored in the `media_seen` table). The page also
  opens at `…:8080/#media`.

### Decoded page

![The Decoded page](images/decoded.png)

Everything any decoder read, on every band, sorted by kind and searchable. A card shows what is known now; open it for all its fields and what it said before.

| Kind | What it needs |
| --- | --- |
| [Aircraft](#aircraft), their messages and weather | 1090 MHz, 978 MHz or the Airband range on an RTL-SDR |
| [Radio stations](#radio-stations) | The FM band on an RTL-SDR |
| Lightning | An RTL-SDR; flashes are recognised by their shape, so they are *likely* or *possible*, never certain ([lightning.md](lightning.md)) |
| [Sensors, remotes and meters](#sensors-remotes-and-doorbells) | 315, 345, 433, 868 or 915 MHz on an RTL-SDR |
| [Cars](#cars) | 315 or 433 MHz on an RTL-SDR |
| Bluetooth and Zigbee | The Pi's Bluetooth, and an ESP32-C5 for Zigbee, Thread and connections ([decoded.md](decoded.md#bluetooth-and-zigbee)) |
| Weather alerts, pagers, ships, weather balloons, amateur packet radio, LoRa | Their bands on an RTL-SDR; switch them on in the band dialog |

**Unknown signals:** what nothing could name is recorded by itself and listed with what was found out so far. [unknown-signals.md](unknown-signals.md) says how to
work one out, and how the answer becomes a classifier of your own.

### Radio stations

With the FM band assigned to an RTL-SDR, the scanner goes through it a part at a time and reads what stations send: call sign, name, song and artist, genre and, where
[nrsc5](https://github.com/theori-io/nrsc5) is installed, HD Radio channels. In the US, call signs are checked against the FCC's list.

- **The band follows the location:** 88 to 108 MHz with odd channels in North America, 87.5 to 108 MHz elsewhere. Without a location it assumes North America.
  `AIRSCAN_RADIO_REGION` (`us` or `eu`) overrides it ([architecture.md](architecture.md#environment-variables)).
- A song read more than 10 minutes ago is marked *earlier*, since the receiver isn't on that station all the time.

### Cars

Tire pressure sensors send a number of their own, so a car that comes back is recognised. The page groups sensors heard together into cars, and says how often and when each was
heard. The grouping is a guess, and most cars pass without being read. You can name a car or delete its log. The log includes other people's cars, so think
before sharing it ([decoded.md](decoded.md#cars)).

### Sensors, remotes and doorbells

With an RTL-SDR on 433, 315, 345, 868 or 915 MHz, rtl_433 reads weather stations, tyre sensors, meters, remotes and doorbells. The bands take
turns, 10 s a minute between them, which is enough for sensors that repeat but misses most single presses of a button.

- **Listen live**, next to **Sensors** on the Decoded page, keeps the receiver on one band (433, 315, 345 or 868 MHz) while you look. Press the
  button and it shows within about 10 seconds. The receiver's other bands wait, and so does the touchscreen below 450 MHz, because redrawing it makes noise there.
- A simple remote or doorbell shows as **Generic-Remote** with its house code.

### Aircraft

With 1090 MHz assigned to a streaming receiver such as an RTL-SDR, the scanner decodes what aircraft transponders send: callsign,
position, altitude, speed, direction, climb, squawk and emergencies. The Decoded page lists them, with a map.

- **The map** is an outline map that comes with the scanner, so nothing about you or the aircraft leaves it. Scroll or pinch to zoom,
  drag to move, click an aircraft for its details; **Fit** shows all of them again. Colour is altitude; a line is where it has been;
  faded ones haven't been heard for 3 minutes. Red is an emergency.
- **Distances** need the scanner's position: set it under Pictures, Weather satellites, or pick a place on the Police & Fire page.
- **Watch live** keeps the receiver on 1090 MHz while you look, with a new position every 5 seconds. Its other bands wait. Otherwise it
  listens 4 s every 30 s (**Aircraft listen time** and **every** in the receiver's settings; 0 turns it off). Positions and speeds are
  sent twice a second, callsigns every 5 s, so a callsign can take a few turns to appear.
- **978 MHz (US):** many small aircraft use it instead of 1090 MHz, so the receiver also listens there, 3 s every 2 minutes. Ground
  stations send weather for pilots on it: airport weather, forecasts, winds, pilot reports. A station must be in line of sight.
- **Text messages (ACARS):** with the Airband range assigned, the receiver also reads what airliners and the ground write to each other
  near 131 and 136.7 MHz: departures and arrivals, weather requests, engine reports. It needs an antenna for 131 MHz (a quarter wave is 54 cm).
- **Not every aircraft has a position:** some small ones only answer radars. Tail numbers are worked out from
  the address for US and Canadian aircraft.
- **Antenna:** 1090 MHz travels in straight lines, so height and a view of the sky matter most. A quarter wave is 6.9 cm.

### Police & Fire page
**Police & Fire** finds the public-safety channels near you and watches them.

1. In the US, tap **Download the list** once (about 11 MB, the same file for everyone, see [channel-list.md](channel-list.md)).
2. Type a ZIP code, "Town, ST", or latitude and longitude, and a distance. This is stored only on your scanner.
3. **Add** an agency to watch its police, fire and EMS base and repeater channels, or open it and tick single channels. If a
   town shows only "Local government", its police or fire channels are probably among those: tick them and see what is heard.
4. The scan ranges are made, merged and removed for you. Each one adds a fraction of a second to the dongle's sweep.

**Your channels** lists what was heard last at the top. ▶ **Listen** plays analog and P25 channels. DMR calls
show who is talking, without sound; encrypted calls are only labelled ([digital-voice.md](digital-voice.md)). "Heard" means a signal was on that frequency during a sweep: the dongle visits each range for a
moment, so short calls are missed, and another agency sharing the frequency counts too.

**▶ Follow** turns the dongle into a scanner radio: it checks every picked channel several times a second, stops on one that
comes on the air, waits 2.5 s for a reply, and moves on. Play it in this browser, on the Pi, or only log the calls for 1 or
8 hours to find out which channels and tones are really used.

- The dongle does nothing else meanwhile: its other bands, meters and sensors included, pause until you stop.
- The speaker on a channel leaves it out. **Skip** leaves the current one for a minute.
- **Tones:** many agencies send a steady low tone (CTCSS, "PL") under the speech, and neighbours sharing a frequency use
  different ones. The tones heard are shown on each channel; tap one to play only calls carrying it (they start about a second late).
- P25 calls play like analog ones, with talkgroup and radio number. DMR and encrypted calls are logged with what they say about
  themselves, then left. Other digital modes may buzz for a moment.
- The first instant of a call is lost, and only one channel plays at a time.

Outside the US, or for anything missing, use **Add your own**: a frequency and a name, or a CSV file with a frequency column
(exports from scanner and radio programs work; name, tag, mode and tone columns are used when present).

### Walkies page
![The Walkies page](images/walkies.png)

**Walkies** is for handheld radios. **▶ Scan** checks their channels several times a second, stops on one where someone talks, waits 2.5 s for the
answer, and moves on. Play it in this browser or on the Pi, or let it run without sound for 1 or 8 hours and read the list afterwards.

- **Channels:** FRS/GMRS 1 to 22, the inputs of GMRS repeaters, MURS, and the frequencies business handhelds come with. Amateur calling channels and
  European PMR446 can be switched on. Tap a channel to leave it out; add your own at the bottom.
- **Recordings:** each conversation is saved as a WAV file, answers included. **Play**, **Save** or delete it in the list. They stay on the scanner for 30
  days, up to 500 MB. Untick **Record conversations** to keep only the list.
- **Privacy codes:** radios can send a low tone (CTCSS) or a repeating number (DCS) under the speech, and stay silent for others. It hides nothing. The list
  shows each conversation's code. **Only this code** stays on that channel and plays only radios using it, from their first words. **Use this code in scans** makes scans do the same on
  that channel; several codes can be chosen. Conversations with other codes are listed, but not played or recorded.
- **Code numbers:** 1 to 38 are the same tones on most radios. Radios with a separate DCS list count it from 1, shown as "no." beside the code (DCS 065 is no. 10); others go on
  from 39, each maker in its own way. Some radios send them inverted, which reads as another DCS
  number. Scan with any code first, and pick yours from the ones heard.
- **Left alone:** a channel that is busy without speech (interference, a held button) is left for half a minute, then longer. The first two times it is taken back as soon as it goes quiet, so holding the button without a word does little harm. Short tones and data are listed, not recorded.
- **A radio next to the antenna:** it shows up on other channels as faint copies of itself. While one is that strong, signals 40 dB weaker within 250 kHz are ignored.
- **Not heard:** the first instant of a conversation, two at once, radios that hop between frequencies (900 MHz ones), encrypted ones, and CB in scans (use **Listen** in AM). DMR
  is listed without sound.
- The receiver does nothing else meanwhile. Handhelds are weak, so the antenna and its height decide how far you hear.

### Pictures: weather fax, SSTV and weather satellites

![The Pictures page](images/pictures.png)

Some stations send pictures. Everything received is on the **Pictures** page, stills from analog video too. **What can be received here** says for
each kind whether a receiver tunes it, whether its antenna suits it and what is missing. For weather fax it names the station nearest to the scanner's location;
set the location under **Weather satellites** on this page or on the Police & Fire page. **Last tries** says how each try ended and, if there is no
picture, why. The scanner turns three kinds of station into images, shown there
as they build up line by line. Click one for full size. They're kept for 90 days (`AIRSCAN_IMAGES_KEEP_DAYS`).

- **Weather fax (HF):** coast-guard and weather-service stations broadcast surface analyses, forecasts, ice and wave
  charts on a timetable. Upper sideband, with the dial **1.9 kHz below** the published frequency. The decoder finds
  the start tone, lines the chart up on the phasing signal and stops at the stop tone. Needs an HF-capable receiver.
- **SSTV:** slow-scan TV, mostly from amateurs and, during ARISS events, from the ISS on 145.800 MHz FM. The decoder
  reads the mode from the header (Martin, Scottie, Robot 36, PD 90/120/180) and keeps each line in step with its sync
  pulse. If you tune in late, it tells the mode from the time between syncs, after 5 to 12 seconds, and gives the rest of the picture.
- **Meteor-M weather satellites:** 137.9 MHz digital (LRPT). These are recorded as raw I/Q while a satellite passes
  over, then turned into pictures by [SatDump](https://github.com/SatDump/SatDump) if it's installed (see below).

**Live:** in **Listen**, set **Decode pictures** to Weather fax, SSTV or both, then play as usual. The Pictures page opens, and it and the player say what the
decoder is doing: only noise so far, a start tone heard, or how many lines have come in.

The **Pictures** page schedules them:

- **Scheduled:** recordings that run every day at a set time (shown in your time, stored in UTC) for a set number of
  minutes. Presets fill in the main fax stations (US, UK, Germany, Japan, Australia; the ones nearest to the scanner's location first) and the ISS. Take the times from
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

### HF

With an HF-capable receiver, the band dialog also has HF: HF survey, AM broadcast, NAVTEX, WWV 5/10/15 MHz,
shortwave broadcast bands, the amateur bands (160–10 m) and 13.56 MHz.

- **An RTL-SDR Blog V4** covers HF itself. It's detected; its hardware card says whether this system's librtlsdr can
  switch HF in (older builds can't).
- **Other dongles** need an upconverter: set **Upconverter offset** (125 MHz for a Ham It Up) in their card, and they
  then cover 0.1–65 MHz instead.
- **House noise:** on HF the classifier finds switch-mode power supply noise (chargers, LED drivers, inverters) as an
  evenly spaced comb and names its spacing.

### Selection bar (drag across a spectrum or waterfall)
| Button | Does |
| --- | --- |
| **Zoom** | Zooms the band to the range. A blue chip shows the zoom; click it to reset. |
| **Capture I/Q** | Dwells on the range and analyses raw I/Q. See [I/Q capture](#iq-capture). |
| **Record without gaps** | Records 5 seconds of the range without a break. Shown for ranges up to 9 MHz that an ESP32-C5 with the current firmware covers. See [I/Q capture](#iq-capture). |
| **Try for a picture** | Records a quarter second around the middle of the range and looks for an analog video picture in it. Shown at 2.4 and 5 GHz with an ESP32-C5. See [Stills from analog video](#stills-from-analog-video). |
| **Listen here** | Opens Listen at the middle of the range, if a receiver here can play it. |
| **Scan only this** | Focus scan (click twice). The receiver sweeps only that range, more finely, and other bands pause. A bar at the top offers **Back to all bands**. |

### Stills from analog video
Analog FPV drones, wireless cameras and video senders at 2.4 and 5.8 GHz send plain TV video. The ESP32-C5 is too slow to show it live, but
one picture can work. Click the signal on the chart, or drag across it, and choose **Try for a picture**. About 10 seconds later the picture
is in the side panel under **I/Q captures**, and on the **Pictures** page.

- It is black and white, NTSC or PAL, and made of up to a quarter second of video. If the scene moves, fewer fields are used, which gives a coarser picture.
- **Aim at the middle of the signal.** A few MHz to the side still works if the signal is strong.
- If there is no picture, it says what was missing and what the signal looks like instead.
- **Digital video can't be shown:** Wi-Fi cameras and most drones sold today (DJI, for example) encrypt theirs.
- Only try it on cameras that are yours, or whose owner agrees.

### I/Q capture
1. Drag across the signal, then **Capture I/Q**.
2. The receiver that sweeps that band dwells for up to 20 s and keeps up to 24 captures with activity. Each capture is
   about 0.8 ms at 20 MS/s.
3. About 15 s later, the verdict appears under **I/Q captures** in the side panel's Signals. Click it
   for:
   - a spectrogram of the busiest capture, with your selection dashed;
   - a strip with one spectrum per capture;
   - burst groups: what each is, where, how wide, durations, SNR;
   - decoded packets;
   - **SigMF downloads**, which open in inspectrum, Universal Radio Hacker, GNU Radio or SDR++.

**Record without gaps** (ESP32-C5) listens for 5 seconds on end instead, at 8 million samples a second, and leaves the silence out. It finds
rare bursts, and its times are exact: a table at the top lists each kind of burst with its frequency, length and how regularly it repeats. The
board passes on about 1 MB a second and holds 8 MB. A signal that is on the air a quarter of the time or more, such as busy Wi-Fi or a wireless
speaker playing music, fills that after about 2 seconds. The result then says so, and the table covers the part without gaps. **Record again with 4-bit samples**, offered there, halves the room each
sample takes. A busy signal then lasts two to three times as long, but weak signals beside strong ones are recorded more coarsely.

Tips:
- Select a little wider than the signal.
- A signal that only appears at certain times has to be on air when you capture it.
- Bursts below about 10 dB SNR come out as "unknown modulation".

### Event tags
- **Adding a tag:**
  - **Tag event** tags now.
  - Clicking a waterfall's time axis tags that moment.
  - Right-clicking the waterfall tags the time under the cursor.
- **The pop-up** lets you adjust the time to the second and suggests recent tags.
- **Events** in the side panel lists the tags in the period. Pointing at one shows the spectrum at that moment; clicking edits it.
- **Automatic tags:** the system adds its own for gain changes, band moves and receivers switched on or off, because
  those change what the levels mean.

### Your networks

Under **Networks** in the side panel, **Your networks** lists every access point and SSID the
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
- **Name things:** give your APs names (Office, Garden), and label neighbours' APs and SSIDs if you like. The
  names show in the networks tables, the decoded-address tables and the classifier's evidence.

An old `ap_names.json` (BSSID bytes 2–5 → name) is imported once as names. Labels are stored in the database
(`net_labels`), not in a file.

### Scan time

![The Scan time dialog](images/scan-time.png)

A receiver does one thing at a time. The **Scan time** button at the top shows how each receiver divides its time: sweeping its bands, listening for tires and other sensors, aircraft, radio
stations, lightning and pagers, and, on an ESP32-C5, its surveys.

- By itself, a receiver runs every job by a clock of its own (its settings under **Receivers**). With many jobs, one can wait a long time for its turn.
- Move a slider, or type a percentage, and choose **Use these shares**. The rest shrink to fit, and the lock shows which ones you set. 0 turns a job off. Sweeps need at least 5%, since the charts come from them.
- Each row says what the share comes to ("10 s about every 33 s") and, below it, what the job really got in the last hour and its longest wait.
- **Turn** is how long the receiver stays each time. Shorter turns come round more often, longer ones catch senders that transmit rarely.
- **How often each band is swept** lets a band sit out some rounds, so the others come up sooner.
- What you listen to, record or capture yourself still goes first, and so do recordings of unknown signals. The shares divide the rest. A job that can't run just now (weather balloons outside launch hours, for
  instance) leaves its time to the others. Lightning gets more than its share for 20 minutes after a flash.
- The shares work at once and hold after a restart. **Back to automatic** keeps your numbers for next time.

### Receivers, settings and power
**Receivers** (top right) opens the hardware dialog. Click a device to see its details, settings and actions. Each receiver shows the frequencies it can tune
(e.g. *1.85–2.85 GHz*); its details list them under **Can scan**, with the bands that fall inside under **Bands it can
sweep** (and the part it hears, when it only covers part of a band). Receivers are plug and play: plug one in and it appears here within
a few seconds, gets the bands nobody else sweeps, and starts scanning. Each one is run by a plugin
([plugins.md](plugins.md)), so the card shows that plugin's settings.

| Device | Settings / actions |
| --- | --- |
| Each receiver (ESP32 SDR, ESP32-C5 SDR, RTL-SDR, …) | An on/off switch; the bands it scans, with a way to the band dialog; then its plugin's own settings: gain and dwell per tuning for all; n41/DECT cadence and raw captures for the ESP32s; radio survey, labelled captures and Zigbee/Thread survey for the C5; frequency correction (ppm) and bias tee for an RTL-SDR. Actions: reset the board, restart its scanner, power-cycle USB. |
| Bluetooth | Passive scan on/off, restart |
| Pi Wi-Fi | Quiet 15 min, radio on now |
| Touchscreen | Restart app, screen on/off |
| Power | Under-voltage and throttling flags |
| AI access | Not hardware: API tokens for AI assistants using the MCP endpoint. Make one (full access or read-only; it's shown once), see when each was last used, revoke. With no tokens the endpoint is open to your network. See [mcp.md](mcp.md). |
| New device | Something a plugin found that isn't a working receiver yet: a new ESP32 (Identify, Flash ESP-SDR with a second tap to confirm), or an RTL-SDR the kernel's TV driver or a missing library is blocking (the card says which). Ignore hides it. See [flashing.md](flashing.md). |

**Quiet the Pi's radio**, at the bottom of that dialog, turns the Pi's own Wi-Fi and Bluetooth off for 5 min to 4 h, for clean measurements. The scanner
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
- **Standing still:** the picture pauses for a few seconds while the dongle listens for 315, 345 and 433 MHz sensors, because
  redraws are radio noise to it. Touch the screen to wake it.
- **Dialogs:** receiver-offline and new-board dialogs appear here too.
