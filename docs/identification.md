# Identifying what's on the air

Four layers, from cheapest to most certain:

| Layer | Source | Confidence it can give |
| --- | --- | --- |
| Spectral classifier | stored sweeps (mean + peak-hold) | possible / likely / high |
| Packet decoders | raw I/Q captures | **decoded**: a header or frame with a valid checksum |
| Modem layer | the C5's own Wi-Fi and 802.15.4 receivers | **radio ✓**: frames checksummed by real hardware |
| I/Q capture (on demand) | a dwell on a selected range | measured modulation features, decodes, SigMF samples |

The page ranks radio ✓ > high/decoded > likely > possible. Guesses that a check failed to confirm are shown as
"unconfirmed" or downgraded to "possible".

## Spectral classifier (`classify.py`)

It works on the sweeps in the selected window, at 0.3125 MHz resolution.

- **2.4 GHz:**
  - **BLE advertising:** narrow bursts at 2402/2426/2480.
  - **Bluetooth hopping:** 1 MHz bursts landing on many slots.
  - **Zigbee/Thread:** recurring 2 MHz bursts on the 2405 + 5k grid.
  - **Wi-Fi channels:** a greedy fit of 802.11 OFDM mask templates.
  - **Other:** band-wide packet traffic, continuous carriers and wideband signals, possible microwave ovens.
- **5 GHz:**
  - Each 20 MHz channel's peak-hold is compared with the quietest channels' peak-hold.
  - Busy neighbours that fit an aligned 40/80/160 MHz block become one wide channel.
  - The primary is the slice still up in the quietest sweeps (beacons go out on the primary).
  - Leakage into a weak neighbour is folded into the strong channel. DFS and UNII are labelled.
  - Pulsed energy at 5600–5650 MHz is flagged as possible weather radar.
- **DECT:** carriers snapped to the 1.728 MHz grid (EU 0–9, US DECT 6.0 1–5).
- **n41:** detected blocks with the nearest standard width; wider than 20 MHz is labelled 5G NR.
- **Receiver spurs:** steady narrow lines at the LO and at n×40 MHz (ESP32) or n×48 MHz (C5), labelled "ignore".
- **Matching to your APs:** detections are matched to your APs' channels from live survey results (which APs are yours
  is worked out by `netlabels.py`; see [user-guide.md](user-guide.md#your-networks)), falling back to an optional
  `ap_radios.json`.
- **Limitation:** overlapping Wi-Fi channels in a crowded 2.4 GHz band can't be separated from the spectrum shape. The
  decoders and the radio survey settle it.

## Packet decoders (raw I/Q)

The decoders are numpy-only and run in the scanner's decoder worker.

| Module | Decodes |
| --- | --- |
| `phy80211.py` | **OFDM:** L-SIG (parity), HT-SIG (MCS, 20/40, LDPC, SGI; CRC-8), VHT-SIG-A (bandwidth, MCS, NSTS, group ID, partial AID; CRC-8), HE-SIG-A (MCS, BSS colour; CRC-4). Legacy frames are decoded through the MAC header (type, addresses, SSID, FCS). **802.11b DSSS:** Barker despread, PLCP CRC-16, 1 Mbps MAC. Works at 16/20/40 MS/s. |
| `rawiq.py` | OFDM presence (cyclic prefix at 3.2 and 12.8 µs, STF repetition); **BLE advertising** (GFSK, access address 0x8E89BED6, de-whitening, CRC-24 → advertiser address and AD data) |
| `phy154.py` | **IEEE 802.15.4** O-QPSK: preamble + SFD, PHR, chip correlation, FCS. MAC header gives PAN, addresses, Zigbee vs Thread. |
| `phydect.py` | **DECT** GFSK 1.152 Mb/s on all 15 EU + US carriers: RFP/PP sync, A-field R-CRC, RFPI |
| `burstclass.py` | Burst inventory (Bluetooth-like, 802.15.4-like, Wi-Fi-like, saturated, overload; protocol names only at frequencies the protocol uses, "narrow" or "wideband burst" elsewhere); LTE/NR cyclic-prefix numerology (15 vs 30 kHz) |

**What gets captured:**
- **ESP32 rotation** (`RAW_JOBS`): BLE 37/38/39, Wi-Fi 1/6/11 plus one rotating channel, 802.15.4 groups, DECT
  (40 MS/s) and n41 slices.
- **C5:** busy 5 GHz channels first (every 4th capture on a quiet one), plus the 2.4 GHz and n41 jobs when those bands are its.
- **Clipping:** every other capture runs 18 dB lower in gain, so strong nearby transmitters (this Pi) don't clip the 8-bit samples.

**Cross-checks** (`web.py`):
- Wi-Fi channels with decoded headers become "high". In 5 GHz the widest announced width relabels the detection.
- Zigbee guesses become "decoded" when frames are found, or are downgraded after six captures of that channel with nothing.

## Modem layer (ESP32-C5)

The C5 firmware can lend its radio to the chip's own receivers between sweeps, then hand it back to the SDR. A handover
takes about 5 ms for Wi-Fi and about 2 ms for 802.15.4. The firmware protocol is in `docs/modem.md` in the ESP-SDR fork.

- **Wi-Fi survey (`SURVEY`):** every 2 min, 250 ms on each of 2.4 GHz channels 1–11 and 5 GHz channels 36–165, about 9 s in all.
  - Per BSS, from beacons: SSID, BSSID, primary channel, HT/VHT width and block, HE, BSS colour, beacon RSSI.
  - Per transmitter: frames, RSSI, formats and role (AP / station).
  - The modem's own **noise floor** in dBm.
  - **Limits:** the C5 decodes 20/40 MHz only (80/160 MHz BSSs are still found by their beacons). With the US country
    code, channels 12–13 and 169–177 are refused.
  - **Results** go in `modem_survey` and appear as "Networks heard by the radio". A Wi-Fi detection the survey confirms on
    the same channel or block becomes **radio ✓**, labelled with the network names and AP.
- **Labelled captures (`CAPSNIFF`):** raw I/Q is captured while the modem decodes the same air.
  - Bursts and frames line up at a constant per-session clock offset (about 61 ms, found from the histogram).
  - So each burst can be named by the frame and sender that made it.
  - 8 captures per run, every 2nd cycle. Stored in `modem_label`.
- **802.15.4 survey (`ZSURVEY`):** every 5 min while 2.4 GHz is assigned to the C5.
  - A pass over channels 11–26 at 400 ms each, then 2 s on up to 3 channels heard in the last 6 h, plus one rotating channel.
  - Each channel reports an energy-detect reading and every FCS-valid frame.
  - `modem.z_networks` groups frames into PANs. Zigbee is recognised by its NWK header, Thread by 6LoWPAN or MLE on UDP 19788.
  - A spectral Zigbee guess on a channel where the radio decoded a PAN becomes **radio ✓**. One where the radio listened
    10 s or more and heard nothing drops to "possible".
  - PANs too sparse for the sweeps to show are added as their own detections.

## dBm calibration

The sweeps are relative dB at a fixed gain. For bands the C5 sweeps, `web.dbm_cal()` derives an offset every 10 min
from the last 30 min of data.
- **Primary method:** the modem's noise floor (dBm in 20 MHz) is matched to the sweep's quiet level (10th percentile)
  per 0.3125 MHz bin. Offset = (noise floor − 10·log10(64)) − sweep floor.
- **Cross-check:** beacon RSSI of your APs, spread over ~52 occupied bins (−10·log10(52)), against the sweep level on
  their channel. It runs a few dB high when something louder shares the channel.
- **Result at gain 65 (20 Nov):**
  - 2.4 GHz offset −155.4 (beacons −152.5, 12 APs).
  - 5 GHz offset −140.6 (beacons −142.7, 5 APs).
  - The quiet floor reads about −113 dBm per bin, about −95 dBm per 20 MHz.
- **Display:** the page shows **dBm≈** per 0.31 MHz bin, ±5 dB. A 20 MHz signal's total power is about 17 dB above its per-bin level.
- **Limits:** the offset is only valid at the gain it was measured at. Bands on the original ESP32 stay in relative dB.

## I/Q capture analysis (`iqanalyse.py`)

Requested from the selection bar or `POST /api/iq`.
- **Tuning (`scanner._iq_plan`):**
  - Narrow selections (≤ 6 MHz) are tuned beside the LO, so its DC spur stays out.
  - The rate is at least 16 MS/s, because the analog filter can't go below about 12 MHz and slower rates would alias
    neighbours in. The filter opens to about 0.9 × the rate.
- **Keeping captures:** only captures with activity in the selection are kept (up to `n`), plus 2 quiet ones as a noise reference.

Per capture (DC removed, selection shifted to 0 Hz and filtered), bursts at least 8 dB over the noise are measured:

| Feature | Used for |
| --- | --- |
| Duration, SNR, occupied bandwidth (99 %), centre | Grouping; e.g. 26 µs = Wi-Fi ACK, 376 µs = BLE advertising |
| Envelope variation (std/mean of \|x\|) | Constant (< 0.25) = FSK/GFSK/MSK family; noise-like = OFDM/QAM |
| Instantaneous-frequency levels (k-means 2/4), deviation, symbol rate | BLE (±250 kHz at 1 Mbaud), 802.15.4 (MSK ±500 kHz at 2 Mchip/s), DECT, generic n-FSK |
| Linear frequency sweep (R² > 0.6) | Chirps (LoRa 2.4 GHz, radar-like) |
| Cyclic-prefix correlation against nearby non-CP lags | Wi-Fi (3.2/0.8 µs), Wi-Fi 6 (12.8/0.8), LTE/NR |
| Whole-capture extent | Bursts wider than the selection are measured whole; e.g. "Wi-Fi ch 13 spilling into the selection" |

Then:
- **Grouping:** bursts are grouped by label and centre. Groups inside the selection come first, spill-ins after.
  Hopping is flagged when the same identified kind appears at 4 or more centres.
- **Decoders:** 802.11, BLE advertising, 802.15.4 and DECT run on the 12 busiest captures. Only decodes that overlap
  the selection count; others are listed as "elsewhere".
- **Verdict order:** decoded 802.15.4 / BLE / DECT, then a "likely" group inside the selection, then decoded Wi-Fi,
  then the top group.
- **Images:** a spectrogram of the busiest capture, and one average spectrum per capture.
- **Saved files** in `data/iqdwell/<id>.{json,sigmf-meta,sigmf-data}`, the newest 40 from the web page and 20 from programs kept. The SigMF data is ci8,
  with one SigMF capture segment per ESP-SDR capture (they aren't contiguous), and detected bursts annotated.

**Limits:**
- Each capture is under 1 ms and they aren't back-to-back, so repetition over seconds isn't measured. The sweeps and
  waterfall show that.
- Below about 10 dB SNR, bursts come out as "unknown modulation".

## The `classifiers/` folder

After its own 2.4 GHz, 5 GHz, DECT and n41 rules, `classify()` runs every file in `classifiers/`, in `ORDER`. A finding
claims its frequencies, so later files only see what's left.

| File | Finds |
| --- | --- |
| `spurs.py` | harmonics of the receiver's own crystal (28.8 MHz in an RTL-SDR) and of the boards beside it (40 and 48 MHz) |
| `combs.py` | evenly spaced steady lines, as one finding: a switching supply or a clock. Bursts on top of them are still reported |
| `blocks.py` | wide flat blocks with steep sides: LTE and 5G downlinks, also when they run into the band's edge |
| `wifi5_occasional.py` | 5 GHz channels in use in only a few percent of the sweeps |
| `zigbee_sparse.py` | 2 MHz bursts on an 802.15.4 channel in a few percent of the sweeps, and not beside it |
| `pcs.py` | US phones' uplink in the DECT band |
| `signals.py` | every other signal, steady or bursty |
| `learned.py` | renames what's still unknown from classifiers added over MCP or the API ([unknown-signals.md](unknown-signals.md)) |

**How signals are measured** (`classifiers.Stats`): each bin against its own surroundings, twice.
- **Steady:** the average spectrum against a sliding local floor. This finds weak stations and carriers whose peaks don't
  stand out, because peak-hold noise alone sits 8–14 dB above the average.
- **Bursts:** each sweep's peak-hold against the bin's usual level. The threshold follows the band's measured noise (6 sigma,
  at least 5 dB). Two sweeps, or 2% of them, are enough; one is enough for a loud burst more than a bin wide.

**How they're named** (`classifiers/bandplan.py`): the band's own `known` list, then the channels picked on the Police &
Fire page, then every other band's list and a table of services, narrowest first. A custom range over 462 MHz knows about
FRS that way. The country comes from the location set for channels or satellite passes, and keeps EU names out of the US
and the other way round. Without a location, country-specific names are left out unless the band itself is that country's.
A label ending in "?" is a guess from the frequency alone.

**Adding one:** put a file in `classifiers/` with `applies(c)` and `find(c)`; the docstring of `classifiers/__init__.py`
describes the context `c`. A plugin can do the same with `api.add_classifier(band, fn)`.

## 902–928 MHz: meters, LoRa, mesh networks and Wi-Fi HaLow

A single sweep can't show a frequency-hopping network: it lights a different narrow channel each time it transmits.
`classify.ism900()` looks across the window's sweeps instead. A hit is a bin 12 dB or more over that sweep's own
peak-hold median; lower thresholds let RTL-SDR noise fake a hopping pattern.

- **Hopping:** many different narrow channels (≤ 700 kHz; the two tones of a wide FSK burst count as one channel), each lit now and then, spread over 2 MHz or more. Always-on
  carriers are left out. The pattern is then named from its grid and widths:
  - **LoRa / LoRaWAN / Meshtastic** if the channels sit on LoRaWAN's US uplink grid (902.3 + 0.2 n MHz) at 125 kHz chirp widths;
  - **utility meters, ERT-style** if they're narrow and within 910–920 MHz (Itron ERT gas, water and electric meters;
    rtl_433 decodes SCM, SCM+ and IDM);
  - otherwise a **frequency-hopping network (likely a smart-meter mesh)**, with the channel count, width and spacing.
    Meter mesh networks (Itron, Landis+Gyr Gridstream, Aclara) behave like this, and their payloads are usually encrypted.
- **Wi-Fi HaLow (802.11ah):** bursty, flat-topped blocks 1, 2, 4, 8 or 16 MHz wide.

To characterise a mesh, capture a busy 1.6 MHz stretch (`capture_iq`) and `demodulate` its FSK bursts. Example from a
test install: 2-FSK at 38.4 kbaud, ±68 kHz deviation, a 26–28-bit alternating preamble, and the same pattern after it
on channels 500 kHz apart.

## Decoded by rtl_433 ("decoded ✓")

On the 433, 868 and 915 MHz bands a receiver that covers them (an RTL-SDR) listens continuously for a few seconds every
minute and rtl_433 decodes what it hears: weather stations, tyre-pressure sensors, doorbells, remotes, utility meters
and 250+ other protocols, each with a checksum or integrity check. Results go to the `decodes` table.

- Fixed-code remotes and doorbells (PT2262, EV1527 and clones) on 433 and 315 MHz show as **Generic-Remote** with their house code. rtl_433 knows
  the slower ones; the scanner adds decoders for short pulses of 135 to 400 µs. There is no checksum: a code has to come three times.
- A detection whose frequency range covers a decoded device becomes **decoded ✓**, named after the device ("Acurite-00275rm #3253"),
  with its readings in the evidence.
- A decoded device that no detection covers is added on its own: most sensors transmit for a few milliseconds every
  30–60 s, too briefly for the sweeps to catch.
- The band's **Decoded** list shows every device: model, id, frequency, packets, last heard, readings, RSSI.

## Data signals

`datamodes/` decodes narrow FM and FSK data channels from raw I/Q, in numpy. Only messages whose checksum is right are reported.

| Signal | Where | What you get | When it's listened for |
| --- | --- | --- | --- |
| APRS (AX.25, 1200 baud) | 144.39 MHz | call sign, position, speed, weather readings, messages | in turn with rtl_433 |
| Weather balloons (Vaisala RS41) | 400-406 MHz | serial number, position, height, climb, speed | 23-03 and 11-15 UTC, every 10 minutes |
| Pagers (POCSAG, FLEX) | 929-932 MHz | system, speed, the pager numbers called (POCSAG) or the frame (FLEX) | every 30 minutes |
| LoRa: Meshtastic, LoRaWAN | 902-928 MHz | node or device number, who it's for, hops, signal to noise | every 3 minutes, on a Pi 5 |
| Ships (AIS) | 161.975, 162.025 MHz | MMSI, name, position, speed, destination | every 10 minutes |
| Airliners' text messages (ACARS) | 129.125-131.825 and 136.65-136.85 MHz, in turn | tail number, flight, kind of message, its text, position if it has one | 8 s every 2 minutes (`acars_s`, `acars_every_s`), with Airband assigned |
| Tire pressure sensors (PMV-107J and PMV-C210: Toyota, Lexus, Scion; Ford) | 315 MHz | sensor number, pressure, temperature, battery or moving | with rtl_433, in the same turns and in Listen live, on a Pi 5 |
| Weather radio alerts (SAME) | 162.400-162.550 MHz | the kind of alert, county codes, how long it lasts | while a NOAA station is played or recorded |

- rtl_433 reads many makes of tire sensor, these too, when they're strong. The scanner's own decoder is for weak ones: it compares the two tones over each
  short step of the signal and takes the likeliest message. In simulations it still reads most packets at 6 dB (PMV-107J) or 8 to 9 dB (the others) over the noise in 20 kHz.
  Ford's check is only a sum of 8 bits, so a Ford reading is a little less certain. Sensors send about once a minute, mostly while driving.
- LoRa is heard far below the noise, so a node can be decoded that no sweep shows. The contents of Meshtastic and LoRaWAN packets are encrypted
  and not opened.
- A band where 20 minutes of listening brought nothing gets a turn only every 15 minutes, until it does.
- A receiver listens on a band once the band is assigned to it. `receivers/datarx.py` takes the turns.
- An alert's header lasts about six seconds, so a turn would nearly always miss it. Use a second receiver if you want to catch every one.
- Pages can be private and are protected by law in the US. Their content is thrown away in the decoder and never stored.
- An RS41's temperature and humidity need calibration data that takes 51 seconds to receive, so they aren't decoded. Other makes of
  balloon aren't either.
- An unknown signal in one of these ranges gets four seconds of listening with every decoder, and is identified if one of them reads it.
