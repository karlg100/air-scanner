# Changelog

The full narrative, with measurements and dead ends, is in [docs/history.md](docs/history.md).

## Unreleased
- **Slower recordings without gaps, and boards without PSRAM.** With the new ESP32-C5 firmware (`REC1M`; Hardware panel, **Re-flash ESP-SDR**), `msps` 2 or 1 records a narrow signal at a rate the SPI link
  can carry without end. A board without PSRAM offers smaller SPI blocks, which the scanner now reads. A minute at either rate lost nothing.

## v1.2.0 — 2026-12-28
**Installing or updating:** one command, on a new Pi or over any earlier version. It keeps settings, history and recordings.
`curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash`

**ESP32 boards need the new firmware** for recordings without gaps, two-channel recording and SPI: Hardware panel, **Re-flash ESP-SDR**.

**Not yet tried on real signals:** the new ACARS channels at 129.1 and 136.7 MHz, the soundbar link with music playing since its latest changes, the latest fix for missed or wrong walkie-talkie privacy codes (a real radio's DCS code was read before it), lightning during a storm, and pictures from an analog camera.

- **A review of all the code, and what it found.** Each fix has a test.
  - Hardware panel: two jobs could start on one board, or its scanner could start during a flash. Now only one job runs at a time, and USB power is never cut while a board is being flashed or while
    someone listens with another receiver. A flash tool that says nothing is given up on after its time limit. A job's message goes away 2 minutes after it ended, a job cut off by a restart says so, and finished jobs appear in the event list again.
  - A receiver someone listens with shows what it is doing instead of a warning.
  - When the process that analyses captures dies, it is replaced and the capture ends with an error. Before, every later capture waited for good. It also
    ends when its scanner was killed, instead of staying in memory.
  - Changes made on two pages at the same moment are both kept, recordings added in the same instant too, and a stopped Listen is never brought back by the page that played it.
  - Listen: a station that can't start no longer leaves a silent player behind, and a late answer no longer ends the station started after it.
  - The map no longer shows an aircraft's old position, height or speed as current while it goes on sending without them.
  - ACARS is now listened for on all its channels, 136.65 to 136.85 MHz too. Before, automatic listening covered only the middle ones.
  - SatDump's working files, hundreds of MB for each satellite pass, are removed once the pictures are in the gallery.
  - **Listen live** on sensors could hang when its decoder had failed. Aircraft heard while the database was busy could be lost.
  - The Bluetooth and Zigbee groups you open or close stay that way after a reload. An AirPcap adapter shows in the hardware list again. The channel list no longer calls wide NXDN channels P25.
- **Nothing is tied to one place or home any more.**
  - The weather fax page suggests the station nearest to the scanner's location, out of eight around the world, and asks for a location when it has none. Before, it always named Boston.
  - The FM band and its channel spacing follow the location too. `AIRSCAN_RADIO_REGION` overrides that.
  - The touchscreen labels every 5 GHz channel, not three particular ones.
  - Examples, tests and documentation use made-up names and addresses.
- **Every screenshot is new, and the documentation covers every page and feature,** including Decoded, radio stations, cars, Walkies, Pictures and Scan time ([docs/user-guide.md](docs/user-guide.md)).
- **The band's name is no longer cut off on phones.**
- **Install or update with one command:** `curl -fsSL https://raw.githubusercontent.com/karlg100/air-scanner/main/install.sh | bash`.
  An update keeps settings, history and recordings, and puts the old version back if the new one doesn't run. `~/air-scanner/install.sh` can also roll back,
  show the version and uninstall ([docs/install.md](docs/install.md)).
- **A new install no longer sets up a touchscreen, or turns off the desktop, unless you add `--tft`.** Existing installs keep what they have.
- **Fix: updating with `scripts/install.sh` turned the Bluetooth scan on again** after you had turned it off on the page.
- **Buttons that need administrator rights work on current Raspberry Pi OS,** which asks for a password for `sudo` since April 2026.
- **The Bluetooth scan no longer runs as root.**
- **The soundbar's sound keeps up on a busy Pi.** Decoding shared a processor core with the reading of the receiver and fell up to 5 seconds behind. It now runs in a process of its own.
  The player bridges short delays with a larger cushion, and no longer plays late sound on top of what is still playing (for every kind of Listen).
- **Fewer clicks in the soundbar's sound.** A Wi-Fi beacon right before a packet hid it, about three times a second. The decoder now also looks where the packet is due: 2,207 of
  2,207 packets read in a 10 s recording, 2,173 before.
- **The soundbar's speakers on two far channels.** When half of the packets are out of reach, Listen now looks for the other channel all over the band, which takes a few seconds,
  and then follows both in turn. It needs ESP32-C5 firmware that can record on two frequencies (`RECHOP`). Tested on simulated signals only so far.
- **The ESP32-C5 no longer restarts in the middle of recordings.** About 1 short recording in 20 ended that way, and Wi-Fi surveys could then hear almost nothing for hours. The
  new firmware stops both: Hardware panel, **Re-flash ESP-SDR**. If a board does restart, the recording now ends at once and the log says why.
- **The ESP32-C5's firmware can follow a link on two 5 GHz channels in turn** (`rec_run(hop=...)`), such as a soundbar's when its channels are far apart. Not yet tried on such a link, and
  nothing in the scanner uses it yet.
- **The soundbar's channels no longer cancel each other.** Its two speakers get nearly the same sound upside down, so playing them together took most of the music
  out and left bass and noise. The mix now turns one of them round when they are opposite.
- **The soundbar's bass plays right when half of its packets are out of reach.** The soundbar can send every second packet on a channel up to 56 MHz away. Listen
  then played what was left at half speed. It now notices, restores the bass from the copy each packet carries, and leaves the speakers out of the mix, because half of their
  sound is missing. Silent channels are no longer turned up until their noise is loud.
- **Walkie-talkies: listen, scan and record.** The new **Walkies** page scans the channels handheld radios use (FRS/GMRS 1-22 and repeater inputs, MURS, business handhelds, and
  your own), stops on whoever talks, and records each conversation. Interference and stuck buttons are left alone. Every conversation shows its privacy code, a CTCSS tone or a
  DCS number. Listen to one channel with one code, or keep scans to the codes you choose. Over MCP: `list_walkie_talkies` and `scan_walkie_talkies`.
  Tried with one real FRS radio. That test also fixed speech cut off after 4 seconds, a silent press that blocked its
  channel, false calls on other channels from a radio next to the antenna, codes missed under a deep voice, and a voice's pitch taken for a tone ([docs/user-guide.md](docs/user-guide.md#walkies-page)).
- **The soundbar's link is no longer garbled, and you can pick a channel.** Loud bass was read with too few bits and wrapped round. Every number is now read at its
  full size. The player has a **Channel** menu: all together, speaker 1, speaker 2 or the subwoofer. The decoder also no longer knows one soundbar by heart. It works out the
  channels, scrambling and timing from the signal, so other soundbars with the same kind of link should play too. Which ones, and which not:
  [docs/soundbar-link.md](docs/soundbar-link.md#which-soundbars).
- **One Pictures page.** It replaces Recordings and has every picture received: video stills, weather fax, SSTV and satellites. It says which kinds your
  receivers and antennas can get, what's missing for the others, and how each try ended, with the reason when there was no picture.
- **SSTV works when you tune in late.** The decoder needed the short signal before a picture. It now also recognises a picture by its line timing. The
  buttons for SSTV tuned to the edge of each range; they now go to the calling frequency. While you listen, the player says what the decoder is doing.
- **A whistle no longer starts a fax picture.**
- **Decide what a receiver spends its time on.** The new **Scan time** button shows, for each receiver, how its time is divided over sweeping, listening for sensors and tires, aircraft,
  radio stations, lightning and surveys, and what each really got in the last hour: its part, how often it came up, and the longest wait. Move a slider to give a job more; the rest shrink to fit.
  You can also set how long a turn lasts and how often each band is swept. The shares work at once and hold after a restart. Until you set them, a receiver divides its time as before.
  Over MCP: `get_scan_time` and `set_scan_time` ([docs/user-guide.md](docs/user-guide.md#scan-time)).
- **The soundbar's link has its Listen button.** The sweeps show the link a little wider than the page expected, so its detection had no button. It now
  has one however the link is named, and so do the Media page, a selected range and a clicked frequency there.
- **A still picture from analog video.** Click a video signal at 2.4 or 5.8 GHz, or drag across it, and choose **Try for a picture**. An
  ESP32-C5 records a quarter second, and the scanner puts the video fields in it together into one black-and-white picture (NTSC or PAL). For analog
  drones and wireless cameras; digital video can't be shown. Over MCP: `get_video_still`. Tested on simulated cameras so far, not on a real one.
- **Thin lines at 5.8 GHz are no longer marked TV.** Analog video is many MHz wide. A narrow line there is a carrier or interference, so it loses the mark.
- **Cars, and a log of when each was heard.** The Decoded page has a new heading, **Cars**: tire sensors that seem to belong to one car are put together, with how sure that is.
  Each car has a log of its visits and how often it was heard today and in the last 7 days, 30 days and 12 months. Give a car a name, or delete its log, on its card. The log is
  kept until you delete it, and stays on the scanner ([docs/decoded.md](docs/decoded.md#cars)).
- **The touchscreen no longer crashes on the whole 5 GHz band.** That view is wider than any tick step it knew, so the screen program restarted over and over.
- **An original ESP32 can use SPI too.** Its captures take 1.4 seconds over the serial chip. With five wires to a Pi 5 and new firmware on the
  board, they come over SPI in 32 milliseconds. Both ESP32s can send at the same time ([docs/esp32-spi.md](docs/esp32-spi.md)).
- **Weak tire pressure sensors are read.** rtl_433 needs a signal well above the noise. The scanner now has its own decoder for three common
  kinds at 315 MHz, which reads much weaker ones: PMV-107J and PMV-C210 (Toyota, Lexus, Scion) and Ford's. It was built from recordings of real
  cars, parked and passing, where rtl_433 found nothing. It works in the normal turns and in **Listen live**, on a Pi 5. Tires show their
  pressure in psi and kPa.
- **Listen has sound on iPhone and iPad.** iPhones and iPads mute a web page's sound in silent mode, and may refuse sound
  that starts too long after the tap. Listen now plays in silent mode and starts its sound with the tap. If the browser blocks or interrupts it, the player bar shows **Turn sound on**.
- **Bluetooth and Zigbee in one list.** The Decoded page has a new heading, **Bluetooth and Zigbee**, that puts together what the Pi's own
  Bluetooth chip hears and what an ESP32-C5 reads out of the raw 2.4 GHz signal. The raw signal adds what the chip never reports: devices
  that only ask others for their details, connections and how often they talk, classic Bluetooth, how often a device really sends and how
  far off its frequency is, and Zigbee and Thread devices with who they talk to and pass messages through. Contents are never stored
  ([docs/decoded.md](docs/decoded.md)). It records 2 seconds a minute and needs the C5 firmware that records without gaps.
- **More weak FM stations are identified.** Some stations' data runs on a clock of its own, a few hertz from where the stereo pilot puts it.
  The scanner now finds that offset, so they can be read too, and others come in clearer. A station that never answers gets fewer long turns.
  What was collected on weak stations now survives a restart, and their programme type shows only once it's certain.
  A piece of a song that scrolls through the name ("The Man") no longer passes for the station's name.
  A strong station keeps its name and text when one short look didn't catch them.
- **Hear a soundbar's wireless speaker link.** An unknown 5.8 GHz signal turned out to be an LG soundbar sending music to its wireless
  speakers, unencrypted. With an ESP32-C5 on the current firmware, **Listen** on that detection plays it in the browser. The higher notes
  are still missing ([docs/soundbar-link.md](docs/soundbar-link.md)).
- **Your captures stay yours.** I/Q captures made by an assistant or another program no longer count toward the 40 that are kept from the web
  page. They have a limit of 20 of their own, so tests can't push out your recordings.
- **Recordings over SPI.** Four wires between the ESP32-C5 and a Pi 5 carry 5 GHz recordings at 3.9 MB/s, against about 1 MB/s over USB. That is
  enough to record a range up to 3.8 MHz wide with 4-bit samples and nothing left out, until the size limit after about 4.4 seconds. At 2.4 GHz unshielded wires add noise, so recordings there stay on USB unless you turn on **SPI for 2.4 GHz recordings too**; wrap a ground wire around the signal wires first, and expect to read fewer weak packets all the same. Wiring, setup and measurements: [docs/esp32-spi.md](docs/esp32-spi.md).
- **The ESP32-C5 records without gaps.** Its new firmware keeps listening while it sends, and leaves the silence out on the chip. At 8 million
  samples a second it caught 5 seconds of an idle 5.8 GHz link with nothing lost; separate captures hear about 5% of the time. A busy signal
  fills the board's memory after about 2 seconds, and the result says from when parts are missing;
  recording again with 4-bit samples makes that two to three times as long. Drag across a range
  up to 9 MHz wide and choose **Record without gaps**, or use `gapfree` over MCP and the API. The result lists the kinds of burst, and how
  regularly each one repeats. The board needs the new firmware: Hardware panel, **Re-flash ESP-SDR**.
- **DQPSK signals are read.** Many wireless speakers and other digital links send two bits per symbol as phase steps. Captures of unknown
  signals now show their symbol rate, exact carrier and bits, and a learned classifier can recognise them (`"modulation": "dqpsk"`). Found
  with a real 5.8 GHz link that had only shown up as "too short or too wide to read any data".
- **Longer I/Q captures on the ESP32s.** Over MCP and the API, `msps` picks a lower sample rate for a capture. The boards record 16,380 samples
  at a time, so 8 million a second gives 2 ms without a break instead of 0.8.
- **More 433 and 315 MHz remotes and doorbells are decoded.** Fixed-code remotes (PT2262, EV1527 and clones) come in many speeds, and
  rtl_433 only knows the slower ones. The scanner now reads those with short pulses of 135 to 400 µs too, found with a real doorbell
  at 192 µs. They have no checksum, so a code counts only after three repeats.
- **Listen live for sensors and remotes.** The Decoded page can keep a receiver on 433, 315, 345 or 868 MHz without gaps, so a press of a
  doorbell or remote shows within about 10 seconds. Without it the bands share a few seconds a minute, and a single press is easily missed.
- Short pauses while a receiver listens no longer show as "no data" stripes on the waterfall, the aircraft map stays small until an aircraft
  sends its position, and the Media page can read all FM station names at once.
- **Digital police and fire radio.** P25 calls are played, in follow mode, with Listen and on the Pi's speaker, and show the
  talkgroup, radio number and NAC. DMR calls show talkgroup, radio number, colour code and slot, without sound: their codec is still
  patented. Encrypted calls are labelled and never decoded; a weak signal no longer passes for one. Digital-only channels can now be followed, and the call log and MCP
  carry all of it ([docs/digital-voice.md](docs/digital-voice.md)).
- **Aircraft are decoded.** On 1090 MHz an RTL-SDR now reads callsign, position, altitude, speed, climb, squawk and emergencies, and
  works out tail number, country and airline. It listens 4 s every 30 s between sweeps, or without a break with **Watch live**. The
  decoder is part of the scanner: nothing to install. A map shows them, drawn from outlines that come with the scanner.
- **978 MHz too (US):** small aircraft that don't use 1090 MHz, and the weather that ground stations send to pilots (airport weather,
  forecasts, winds, pilot reports). 3 s every 2 minutes; `uat_s` = 0 turns it off.
- **Airliners' text messages (ACARS)** near 131 MHz are read while the Airband range is assigned: tail number, flight, kind and text.
- **Aircraft on the ground** get a position too once the scanner knows its own.
- **Fix: a listening turn on 1090 MHz could be lost** when a message began at the very end of a recording.
- **ACARS has its own listening time**, 8 s every 2 minutes, instead of a turn now and then among the sensor bands.
- **Radio stations say who they are and what's playing.** With the FM band assigned to an RTL-SDR, every station's RDS is decoded: call
  sign, name, song and artist, kind of programme. With nrsc5 installed (`scripts/install-nrsc5.sh`) so is HD Radio, with the songs on
  its extra channels. Stations are read 2 MHz at a time, every 90 s (receiver settings `radio_s` and `radio_every_s`), or all at once
  over MCP (`read_radio_stations`). While you listen to a station, its name and song come from the same signal.
  A station too weak for that still gets its call sign: the station code is sent 11 times a second, and all its repeats are added up.
  Its name and text are put together from their repeats too. Codes are checked against the FCC's list of stations on each channel.
- **RTL-SDR recordings have no gaps any more.** A few samples were lost now and then between two blocks from the dongle. Streams now keep
  transfers waiting in librtlsdr. `tools/fm_check.py` shows gaps in a raw FM recording.
- **Decoding FM stations takes less than half the CPU time.** It used all four cores for a moment, which was no faster and could make a weak
  power supply dip.
- **Minute-long recordings of a weak FM station are worked out while they're made**, not in one go at the end, which took a gigabyte of
  memory and could make a weak power supply dip.
- **Minute-long recordings of a weak FM station receive 5 dB better:** made at 1.024 MS/s beside the station instead of 250 kS/s on it.
- **Fix: a setting the RTL-SDR refused for a moment ended that turn.** It's tried again now.
- **Listeners can have a schedule of their own** and leave decoding to the decoder process ([docs/plugins.md](docs/plugins.md#listeners)).
- **New web page.** One screen for one band at a time, always as large as the window, instead of a long page of cards and charts.
  - **Smooth scrolling:** the waterfall is drawn from a stored picture instead of being rebuilt on every movement. A frame that took
    133 ms on a Mac now takes about 1 ms.
  - **Band dialog:** every band on a map of the spectrum and in a list ordered by frequency, with each receiver's reach and how well its
    antenna hears there. Bands are assigned to receivers here, and your own ranges added.
  - **Antenna dialog:** pick each receiver's antenna from a gallery, see its response, set a telescopic one's length, and see which of
    your bands it suits.
  - Signals, decoded packets, networks, noise floor and events share a side panel. Police & Fire, Media and Recordings are pages of
    their own. On phones these are in a bar at the bottom.
  - Links to `#full-wifi`, `#media` and `#safety` still work.
- **Decoded page: what the signals said.** Aircraft, radio stations with what's playing, lightning, and sensors and meters from
  every band are on one page and in each band's Decoded tab, over the API (`/api/decoded`) and MCP (`list_decoded`). A decoder only has to
  store what it read ([docs/decoded.md](docs/decoded.md)).
  - **Signals carry the name they send**, a station's call sign for example, on the charts, in the list and on the Media page.
  - Decoded sensors name their signal in the side panel's list again; since the new page they only showed on the live spectrum.
- **Fix: one signal was listed as many.** A station whose measured centre moved by one step showed as FM 90.8, 90.9 and 91.0; it's one row now.
- **Fix: after a restart every signal could be listed twice**, when two requests loaded the classifiers at the same moment.
- **Fix: `scripts/deploy.sh` said "nothing changed" and restarted nothing** after copying new files to the Pi.
- **Fix: plugging in a new receiver stopped the sweeps of your own ranges**, Police & Fire ones included. They stayed in the list
  but no receiver was scanning them.
- **The touchscreen no longer disturbs sensor reception.** Each redraw of the PiTFT is a 0.1 s burst of radio noise, strongest at
  434.35 MHz, every 1.5 s. The screen now stands still while rtl_433 listens on 315, 345 and 433 MHz (a touch wakes it), and
  isn't redrawn at all while it's switched off, on the web page too. In a simulation the redraws cost about one in ten messages
  from sensors 8-10 dB over the noise.
- **More sensors, meters and car remotes:** the installer builds rtl_433 25.12 (`scripts/build-rtl433.sh`, about a minute), which knows
  about 15 more devices than the 25.02 that Raspberry Pi OS ships, Orion water meters among them. On a Pi 5,
  listening now covers all of 902-928 MHz, with half of the time still on the 911-919 MHz most meters use.
- **Lightning:** with the new Lightning band assigned, an RTL-SDR listens at 53 MHz for a few seconds every 2 minutes and tags the
  timeline when it hears flashes. Tested with simulated flashes only so far; it can notice a storm, not count strikes or say how
  far it is ([docs/lightning.md](docs/lightning.md)).
- **Antenna dialog:** a cellular (4G / 5G) antenna to pick. Its response is typical of the kind, not measured.
- **Decodes more kinds of signal by itself** (`datamodes/`, [docs/identification.md](docs/identification.md#data-signals)):
  - ham position reports and weather stations (APRS, 144.39 MHz);
  - Vaisala RS41 weather balloons: position, height, speed (400-406 MHz, in the hours after the launches);
  - weather radio alerts (SAME), whenever a NOAA station is played or recorded;
  - pager transmitters: system, speed and the pager numbers called, never the messages;
  - Meshtastic nodes and LoRaWAN sensors at 902-928 MHz, on a Pi 5: node numbers, hops and link strength; the contents are encrypted and stay
    unread;
  - ships and small boats (AIS, 161.975 and 162.025 MHz).

  Unknown signals at these frequencies are tried on all of them.
- **Listening time goes where something is heard.** A band that brought no decode in 20 minutes of listening gets a turn every 15 minutes, until
  it does.
- **Less to download:** `/api/waterfall` can send only the frequencies and columns a screen shows (`f0`, `f1`, `cols`).
- **`tools/demo_db.py`** makes a database of made-up signals, for working on the page without a Pi. It replaces `api_snapshot.py` and
  `snapshot_server.py`.
- **Unknown signals are captured and worked out.** When a sweep shows a signal the classifier can't name, sweeping pauses for
  a few seconds to record it, and every decoder tries it. What nothing decodes waits for an AI assistant, which can look at
  the capture, test a classifier against it and add it over MCP, optionally with an rtl_433 decoder that reads the message
  ([docs/unknown-signals.md](docs/unknown-signals.md)). Listening, following and recordings always come first.
- **Background detection covers every band without the page open.** After a restart it only looked at the Wi-Fi bands until someone
  opened the web page.
- **Fix: captures asked for on an unknown signal could be all noise**, and a classifier's pulse widths matched noise. The widths listed
  must now cover most of the pulses.
- **Unknown signals that are the Pi's own touchscreen are recognised**: the level during its redraws is compared with all other moments, so a weak
  one, or other interference on the same frequency, doesn't hide it. Once
  one is found, other labels on the screen's frequency pattern (it passed for pagers, trunked radio and aircraft voice) are checked the same way,
  weak ones, ones that only show over a quarter of an hour, and ones captured before too.
- **Testing a classifier reads old captures again** when the demodulator has improved since they were made.
- **Fewer and better unknown signals:** a hopping network at 868 or 915 MHz opens six cases at most, a capture too weak to read is
  tried again instead of waiting for an AI, and the strongest burst is demodulated, not the most frequent noise.
- **MCP:** links to I/Q files work from another computer, and `whats_on_the_air` says when it only looked at 30 minutes.
- **Hopping meter networks are captured whole:** a sweep often shows only one of their two tones, so captures at 868 and 902-928 MHz are now at
  least 540 kHz wide. `demodulate` also reads packets that fill only a few percent of a capture.
- **`demodulate` measures pulse widths at half height** when the signal is strong enough; short pulses read 20–30 µs too long.
- **Classifiers find what they were missing on every band.** Each signal is now measured against its own surroundings
  instead of one floor for the whole band:
  - weak FM stations, NOAA Weather Radio and pagers show up; a run of stations is no longer one 4 MHz wide "station";
  - 5 GHz networks that are only busy now and then, and Zigbee networks a sweep rarely catches;
  - interference combs and crystal spurs are one labelled finding each, not a list of carriers;
  - LTE carriers in the sub-GHz bands, and US phones in the DECT band. EU DECT labels no longer appear in the US;
  - one decoded meter no longer renames a whole hopping network.
- **Modular:** new classifiers are files in `classifiers/` (see `docs/identification.md`).

## v1.1.0 — 2026-12-24
**Updating a Pi that runs v1.0.0:** run `scripts/install.sh` once instead of `scripts/deploy.sh`. It replaces the two capture
services with `airscan-rx` and installs librtlsdr, rtl_433 and the new Python packages. History and settings are kept.

- **Police & Fire page:** find the police, fire and EMS agencies near a ZIP code or town, tick the ones to watch, and the
  scanner makes the scan ranges itself. Channels it hears move to the top, with ▶ Listen for analog ones. US channels come
  from a list built monthly from FCC licences ([docs/channel-list.md](docs/channel-list.md)); anywhere else, add channels by
  hand or import a CSV. The location stays on the Pi. Three MCP tools go with it.
- **Follow mode** on the Police & Fire page: the dongle stays on the picked channels and plays whichever is talking, here or
  on the Pi, or only logs the calls. It reads the CTCSS tone of each call, which tells agencies sharing a frequency apart
  and can be used as a filter, and recognises P25 and DMR so they're skipped instead of buzzing. Skip leaves a channel for
  a minute. Recent calls are listed for 90 days.
- **Fix: `scripts/deploy.sh` left services on old code** when only a newer module changed (`channels.py`, `follow.py`,
  `media.py` and others). It now restarts every service that uses a changed file.
- **Fix: scheduled recordings** no longer go to a receiver that's switched off or unplugged when another one can do them, and
  saving the satellite settings again no longer empties the list of passes for up to an hour.
- **FM voice** no longer plays the CTCSS hum under the speech, and a silent carrier isn't amplified into hiss.
- **Player bar** is one compact row on phones.
- **Fix: Back on the Media page left the scanner** when the page had been opened from a link.
- **Raspberry Pi 5:** tested, booting from NVMe. The USB power-cycle button now works there (power drops only when the
  ports of all four root hubs are off; the Pi 3's hub address did nothing).
- **Moving to a new Pi:** `scripts/merge-db.py` merges the old Pi's database into the new one: history, labels, tokens and
  events come across, nothing is doubled, and the new Pi's settings stay.
- **Fix: rtl_433 decoded nothing weak, utility meters above all.** On an 8-bit dongle a meter well above the noise is
  still only a few steps high, and rtl_433 ignores pulses that small. The scanner now amplifies weak streams before
  handing them over; on the same recording that turns zero decodes into SCM+ meters. On a Pi 5 the 915 MHz band is
  also listened to 2.4 MHz at a time.
- **Fix: "Bluetooth" bursts on FM, pager and other bands.** The burst inventory named bursts by width and length alone.
  Bluetooth, 802.15.4 and Wi-Fi names are now only used at frequencies where those protocols operate; elsewhere it says
  "narrow burst" or "wideband burst". Captures already stored are shown with the corrected names too.
- **Fix: any Raspberry Pi was called "likely this scanner".** "This scanner" now means the address belongs to one of the
  scanner's own network interfaces; other Pis are just "Raspberry Pi".
- **Fix: an ESP32-C5 could stay dead after the Pi rebooted** until someone pressed Identify. A known board that doesn't
  answer is now reset by itself.
- **Fix: fresh installs could fail to start.** If the Bluetooth scanner (root) created the database first, its WAL files
  belonged to root and the receivers stopped with "attempt to write a readonly database".
- **No touchscreen:** `scripts/install.sh --no-tft` leaves out the PiTFT overlay, touch driver and touchscreen app, and
  keeps the desktop. It's remembered for later updates; run it once with `--tft` after fitting a screen.
- **rtl_433 listening:** listens at its own gain (**rtl_433 listen gain**, default 49.6 dB, the R820T's maximum), not
  the sweep gain. At 30 dB a weak sensor sits within a few steps of the 8-bit converter's zero, and rtl_433's pulse
  detector never sees it. The hardware card shows, for each band, how long it has been listened to and how many
  messages were decoded ("Decoder listening").
- **Fix: sensors and remotes missed.** The classifier only counted bins over the floor in 10% of sweeps; a 433 MHz
  sensor that a sweep catches about one time in ten (a few ms every minute or so) slipped under it. Bins well over the
  floor in at least 3% of sweeps (two or more) now count as a bursty signal. On the Pi this finds the 433.93 MHz
  device and ADS-B bursts that were missing.
- **Spectrum tags for every detection:** each detected signal gets a tag on its spectrum (♪ audio, IMG pictures, CW,
  BLE, ? unidentified, • known). Hover shows the same details card as the waterfall (with ▶ to play audio); click pins
  it and highlights it everywhere; **In the list** jumps to it in the detection list. The waterfall's card can be
  clicked into now too.
- **Survey:** its waterfall fills in the bands being swept inside its range at their own sweeps (empty where nothing
  was swept), and its detection list includes what those bands found ("found in …").
- **Bands dialog:**
  - Filter by what a receiver can tune (tap a receiver, or **Show bands**) and by how well its antenna suits the band.
    Bands no receiver here can tune are hidden unless you ask for them.
  - Each receiver's **antenna** can be chosen at the top of the dialog.
  - New antenna profiles: V-dipole for weather satellites, single-rod telescopic whip. Telescopic antennas now know
    their length limits and suggest three-quarter-wave lengths where a quarter wave is too short.
- **HF on the NESDR SMArt v5 (and RTL-SDR Blog V3):** direct sampling (Q branch) is switched in below 24 MHz, so the
  dongle covers 0.1–28.8 MHz with no extra hardware. On automatically for dongles built for it; setting **HF by direct
  sampling** (Automatic / On / Off). docs/hardware.md compares the Nooelec and RTL-SDR Blog dongles. Driver settings
  can now be drop-down selects.
- **Media:** signals where stations carry sound, pictures or video get a tag (`media.py`): demodulator,
  channel-snapped frequency, decoder. They show ♪ / ▣ / TV on the spectrum, and the detection list and details popup
  get **▶ Listen** / **▶ Fax** / **▶ SSTV**. Band cards play the snapped frequency in the right mode.
  - A **📻 Media** page lists what's on the air now, everything heard before (meta table `media_seen`, updated every
    minute from the swept bands) and every place sound, pictures or video can be, with Tune… and Scan. MCP:
    `list_media`; `whats_on_the_air` detections include `media`.
  - Empty charts say why (band not scanned, or waiting for its receiver).
  - The background timeline warmer only works on bands that are being swept.
- **Pictures from the air:** HF weather fax (120 lpm, IOC 576: start/stop tones, phasing), SSTV (Martin M1/M2, Scottie
  S1/S2, Robot 36, PD 90/120/180, VIS header, sync-tracked lines) and Meteor-M weather satellites.
  - `imaging.py`: numpy-only decoders on the listening audio; pictures grow line by line into PNGs (data/images).
  - **Recordings:** a schedule (daily UTC or once) the supervisor starts by itself, with presets for the main fax
    stations and the ISS; a scheduled recording holds its receiver. Listen gains **Decode pictures**.
  - **Satellites:** Celestrak orbits and SGP4 pass prediction (`satpass.py`, needs `sgp4`) for the Pi's location (kept
    in its database only). Passes are recorded as raw I/Q (data/baseband, newest three kept) and decoded by SatDump
    when it's installed.
  - Pictures section and ⏱ Recordings dialog on the page. MCP: `list_pictures`, `get_picture` (returns the image),
    `list_recordings`, `schedule_recording`, `delete_recording`; `play_on_pi_speaker` can decode.
- **Fix: audio fell behind on a Pi 3.** The RTL-SDR's stream read and processed on one thread, and read_sync drops
  what arrives while it isn't being called: about a quarter of the samples at 250 kS/s. A reader thread now keeps the
  transfers going (measured 0.99 of real time, was 0.73). `audio_state` reports `load` and `realtime`.
- **Fix: phone layout.** A band's description in the sticky bar wrapped into a tall column that covered half the
  screen; it's now one truncated line on wide screens and hidden on phones. The Bands buttons, Recordings dialog and
  pictures also fit a phone.
- **Listen to stations:** AM, FM broadcast, FM voice and SSB, in the browser (Web Audio, nothing to install) or on the
  Pi's headphone jack.
  - Demodulation is plain numpy at 250 kS/s (`audio.py`) in the receiver's worker, which pauses its sweeps meanwhile.
  - Narrow FM gets a noise squelch, as in a radio.
  - "Listen" panel, a player bar, ▶ on the cards' signals.
  - MCP: `play_on_pi_speaker`, `stop_audio`.
- **Antenna profiles** per receiver, with good / usable / poor fit per band in the Bands dialog and on the cards, and
  telescopic-dipole arm lengths per band.
- **HF:** RTL-SDR Blog V4 detection (HF from 500 kHz, checked against the installed librtlsdr), an upconverter offset
  setting for other dongles, and an HF band group: survey, AM, NAVTEX, WWV, shortwave, amateur 160–10 m, 13.56 MHz.
  The classifier finds switch-mode supply noise combs and labels AM/shortwave stations in kHz.
- **Band cards:** the page opens on one summary card per band instead of every band's charts. Each card shows the
  receiver, last sweep, repeat interval, measured sweep time, peak, how busy the band is, a peak spectrum, the
  classifier's findings and decodes. **Charts** opens a band's full section.
- **Bands dialog:** every band a receiver can hear, grouped and searchable, with a US/EU filter. Each band has a
  receiver menu (or Off) and the time it adds to that receiver's cycle; each receiver shows its cycle time. Replaces
  the band pills in the hardware card.
- **Your own scan ranges:** name, From and To MHz, a receiver. They're swept, classified and charted like any band;
  stored in meta `custom_bands` and picked up by every process without a restart. MCP: `add_scan_range`,
  `delete_scan_range`; plus `get_band_overview` (the cards).
- Scanners record each band's measured sweep time and their cycle time (meta `band_times`).
- **Band catalogue for the RTL-SDR (and any wide-range I/Q receiver):** 26 opt-in bands in groups, including a
  whole-range survey (24–1766 MHz every 10 minutes), 315/345 MHz, airband, marine/AIS, NOAA weather, satellites, CB,
  amateur, FRS/MURS, FM and TV, pagers, LTE downlinks, trunked radio, GPS, Inmarsat and Iridium (docs/hardware.md).
  Bands can set their own dwell and minimum interval; opt-in bands are never auto-assigned.
- **902–928 MHz identification:** hopping networks over many sweeps, named as ERT meters, LoRa/Meshtastic or a
  smart-meter mesh, and Wi-Fi HaLow (802.11ah) blocks. rtl_433 rotates four 915 MHz windows to catch ERT meters, and
  listens on 315 and 345 MHz.
- **Security:** every web API request now checks its Host header, which stops DNS rebinding (`AIRSCAN_HOSTS` adds
  names). Every POST checks its Origin, which stops cross-site requests from other web pages. Request bodies are
  capped at 1 MB.
- **Fixes:**
  - Durations and deadlines use the monotonic clock. NTP stepping the Pi's clock after boot showed a 223 s sweep
    "cycle" and could cut captures short.
  - The RTL-SDR treats empty reads as unplugged, and closing it twice no longer frees it twice.
  - Stitching keeps narrow peaks on coarse grids and no longer builds a grid × LO matrix (150 MB for the survey).
- **README: AI assistants (MCP)**: what the tools cover; setup for Claude Code, Claude Desktop, Codex, ChatGPT (via
  Secure MCP Tunnel) and OpenCode; an example agent session; use cases.
- **Demodulating captured bursts** (`iqdemod.py`; MCP tools `demodulate` and `get_iq_samples`; `/api/iq/demod`,
  `/api/iq/samples`), so an AI can work out a signal the built-in decoders don't know.
  - OOK: pulse and gap widths clustered like `rtl_433 -A`, line code (PWM, PPM, NRZ, Manchester), bits per packet
    with repeats. On the rtl_433_tests Acurite recording the bits match rtl_433's own slicer exactly.
  - FSK: levels, deviation, symbol rate, bits, preamble and sync word.
  - Narrow bursts are also handed to rtl_433 to try its device decoders.
  - `get_iq_samples` returns a burst's samples (tuned and filtered, or raw) for custom analysis.
- **API tokens for the MCP endpoint,** managed from the web page (Hardware bar → AI access).
  - Make as many as you like, each full access or read-only; see when each was last used; revoke any.
  - Only a hash is stored, so a token is shown once.
  - `/mcp` stays open until the first token exists, then requires `Authorization: Bearer`. The SSH route needs none.
- **Hardware list shows frequency ranges:** each receiver's chip shows what it can tune; its card has "Can scan" and
  "Bands it can sweep" rows, and band pills show each band's range. `get_hardware` (MCP) returns `can_scan_mhz`.
- **Fix:** the MCP `whats_on_the_air` tool failed on bands with packet-confirmed Wi-Fi or Zigbee detections.
- **Receiver plugins:** every receiver is now managed by a plugin (`receivers/`), plug and play.
  - A plugin finds its hardware, identifies it, manages its firmware, resets it, and supplies its own settings form
    and actions.
  - Built in: `esp_sdr` (the ESP32 and ESP32-C5, unchanged behaviour), `rtlsdr` (RTL2832U dongles through
    librtlsdr) and `sim` (a simulated receiver for development).
  - Plugins can also add bands, band classifiers, raw-capture decoders and capture schedules.
  - See docs/plugins.md.
- **One supervisor service, `airscan-rx`,** replaces `airscan-capture` and `airscan-capture5`.
  - It discovers receivers, keeps one scanner worker per receiver (restarted alone if it fails), and runs hardware
    jobs from the web page.
  - Jobs: identify, flash, reset, restart, USB power-cycle.
  - It also handles the USB power-cycle recovery for any receiver, Pi Wi-Fi link polling and pruning.
  - The ESP32 keeps the id `sdr24` and the C5 `sdr5`, so history, settings and band assignment carry over.
- **scanner.py is hardware-agnostic:** it drives any receiver through the plugin interface (spectrum, raw capture,
  plans, on-device jobs). Raw-capture scheduling and analysis moved to `rawjobs.py`.
- **New bands for I/Q receivers:** 433 MHz ISM, 868 MHz ISM, 915 MHz ISM and 1090 MHz ADS-B, each with its own grid
  (5–25 kHz).
  - Each gets a generated page panel and a generic classifier that finds signals and names expected ones (433.92 MHz
    devices, Z-Wave, LoRaWAN, ADS-B).
  - Sweep plans keep LOs off expected signals.
- **Hardware panel built from the plugins:** receiver cards, settings forms validated against each plugin's schema,
  plugin actions, and job progress for any device; the touchscreen prompts for any new device.
- **rtl_433 decoding** on the 433/868/915 MHz bands: the receiver listens continuously for `listen_s` every
  `listen_every_s` and streams I/Q into rtl_433. Decodes go to a `decodes` table; matching detections become
  **decoded ✓** and each band lists the decoded devices with their readings. Listeners are a plugin hook
  (`api.add_listener`).
- **Supervisor fixes from the first run on the Pi:**
  - a CH340 ESP32 that ignores the gentle probe gets a reset-then-SYNC, the way the scanner connects;
  - failed probes are retried after a minute;
  - pruning deletes in small batches so workers never hit "database is locked".
- **Hardware list** shows which bands each receiver covers.
- **MCP server** (`mcp_server.py`, docs/mcp.md): AI assistants can query and control everything the web page can.
  - 42 tools, among them: status, hardware, detections, spectra, metrics, networks, Bluetooth, decoded packets, events,
    I/Q capture, scan mode, receiver settings, band assignment, hardware actions, quiet mode, network labels.
  - Two transports: stdio (e.g. Claude Desktop through SSH) and Streamable HTTP at `/mcp` on the web server, with an
    Origin check.
  - Every tool goes through the web API, so the same checks apply.
- **Your networks** (`netlabels.py`): which APs and SSIDs are yours is worked out automatically from the Pi's own Wi-Fi
  link, with BSSIDs grouped into APs by address (any brand; nothing vendor-specific). On the page you can mark APs and
  SSIDs as yours or a neighbour's, name your APs, and label neighbours. Labels live in the database (`net_labels`).
  `ap_names.json` is optional and imported once as names. Your APs' 5 GHz channels (presets, touchscreen) come from
  their beacons instead of a fixed list.
- **I/Q analysis** groups bursts at 5 kHz resolution for narrow captures (was 0.5 MHz always).
- **Install:** librtlsdr, an RTL-SDR TV-driver blacklist, udev rules for receivers, `dialout`/`plugdev` groups; the
  old capture units are removed.
- **Tests:**
  - an emulated ESP-SDR board on a pseudo-terminal;
  - a fake librtlsdr;
  - an end-to-end supervisor test with both;
  - plugin, classifier and planner tests.

## v1.0.0 — 2026-12-12
First tagged release.
- **Docs:**
  - new guides: flashing (`docs/flashing.md`), building firmware (`docs/building-firmware.md`), how-to recipes
    (`docs/howto.md`) and development (`docs/development.md`);
  - a hardware shopping list with purchase links;
  - README screenshots.
- **Scripts:**
  - `scripts/flash.py`: command-line version of the web flasher;
  - `scripts/flash-esptool.sh`: flash from a Mac or Linux laptop;
  - `scripts/build-firmware.sh`: build the images from the ESP-SDR fork at the pinned ESP-IDF.
- **CI:** GitHub Actions (compile, pyflakes, shellcheck, pytest) on `main`, `dev` and pull requests. Tags `v*`
  publish a release with the firmware zips.
- **Tests:** unit tests for band plans, I/Q analysis, the 802.15.4 decoder, the modem survey and repository hygiene.
- **Fix:** I/Q burst detection no longer reports false bursts in pure noise at wide sample rates (averaging window
  scaled to the selected bandwidth).
- **Tools:** `tools/snapshot_server.py` and `tools/screenshots.py`.

## 2026-12-12
- **Fix: the ESP32 (sdr24) receiver had been silent since 22 Nov.**
  - It logged "no SYNC echo" on about 1,600 reconnects, yet a service restart connected at once.
  - Decoder workers no longer keep the receiver's serial port open (it was inherited through `fork()`).
  - After 6 failed reconnects with the board still on USB, the scanner exits so systemd restarts it with everything closed.
- **Repository:** code put under git (github.com/karlg100/air-scanner), with an install script, a deploy script and a
  complete documentation set.
- **Code review:**
  - scanner docstring brought up to date;
  - dead `_old_raw_job` removed;
  - duplicate BLE company ID fixed;
  - the C5 firmware's `VERSION` corrected (it runs SURVEY and ZSURVEY).
- **Pi README:** the Pi's copy had been cut down to just the newest sections; the full text was restored.

## 2026-11-20
- **ESP32-C5 receiver** (native USB): 5 GHz band, per-receiver band assignment (`bands.py`), one capture service per receiver.
- **Receiver ON/OFF:** no dialogs or USB power-cycling for a switched-off receiver. Safer auto-recovery on the Pi 3's
  ganged USB power.
- **Packet decoders on the C5:** busy 5 GHz channels; 802.11ac VHT-SIG-A.
- **Modem layer firmware** (fork branch `air-scanner-modem`): SNIFF, CAPSNIFF, SURVEY, ZSURVEY.
  - Scheduled Wi-Fi survey and labelled captures.
  - "Networks heard by the radio"; the **radio ✓** confidence tier; live AP channels.
- **dBm≈ calibration** of C5-swept bands from the modem's noise floor.
- **Zigbee/Thread survey:** with the C5's 802.15.4 receiver, the radio ✓ tier for Zigbee, and the PAN table.
- **Full-screen waterfall history:** the shuttle bar, plus grab, wheel and keys to scroll back through 14 days.
- **Capture I/Q on a selected range:** burst measurement, modulation features, decoders, SigMF download.
- **Pi reliability:** persistent journal and hardware watchdog.
- **Upstream PR prepared:** modem layer plus `docs/modem.md`, on fork branch `modem-layer`.

## 2026-11-19
- Detecting, identifying and flashing new ESP32 boards from the web page and touchscreen. Prebuilt firmware for five chips.

## 2026-11-18
- **First build:** Pi 3 + original ESP32 (230400-baud ESP-SDR build).
  - 2.4 GHz sweeps, web UI and SQLite history.
  - DECT and n41 bands, focus mode, quiet Pi radio, Pi Wi-Fi link tracking.
- **PiTFT touchscreen UI.**
- **Identification:** spectral classifier, raw-I/Q confirmation (OFDM and BLE), passive BLE scan.
- **Packet decoders:** 802.11 OFDM/DSSS, 802.15.4, DECT, burst inventory, LTE/NR numerology.
- **Event tags, hardware status bar and settings,** phone and tablet layouts.
