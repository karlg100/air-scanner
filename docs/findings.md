# What's been seen on the air

Groton, MA. Measured from the Pi's position in the house. Times are local.

## Your network (UniFi)
- **Three APs:** Basement, 2nd Floor, Outdoor. UniFi's auto-channel moves the 5 GHz channels.
  - On 20 Nov the surveys saw Basement on 52–64 / 80 MHz and 2nd Floor on 116–128 / 80 MHz (that morning: 36 and 149).
  - On 2.4 GHz: Outdoor ch 1, 2nd Floor ch 6, Basement ch 11.
- **Surveys:** typically hear 23–37 networks, including Verizon/Fios neighbours, printers and a strong hidden 2.4 GHz
  network on ch 1 at −31 dBm.
- **BSS colours** (11ax): Basement 29 / 41 / 46 / 53, Outdoor 31, 2nd Floor 19 / 20.
- **The Pi itself** is one of the strongest transmitters the receivers see: its own Wi-Fi at about −20 dBm. It sometimes
  joins the Basement AP on ch 11 and then barely passes traffic.

## Bluetooth
- **Very busy:** about 6,000 advertisements a minute from 80–120 addresses. They include Apple devices, Sonos, HomeKit
  sensors, an Ember mug and a MELK LED controller.
- **BLE ch 39 dwell (20 Nov):** 16 advertising packets in 20 s, GFSK ±248 kHz at about 1.1 Mbaud.

## Zigbee / Thread
- **Zigbee:** PAN 0xa541 on ch 25 (2475 MHz), 11 device addresses, strongest −60 dBm.
- **Thread:** PAN 0x56fc, MLE advertisements, also on ch 25 (bench test).
- Very likely the house's Home Assistant Zigbee and Thread networks.
- **I/Q dwell (20 Nov):** an 802.15.4 frame decoded on ch 25, and the O-QPSK bursts measured at ±572 kHz, ~1.93 Mchip/s, 2.1 MHz wide.

## Unidentified / partly identified
- **5.8 GHz evening links (20 Nov):** two ~2.5 MHz signals that switch on and off with the time of day.

  | Signal | On (20 Nov) |
  | --- | --- |
  | ~5766 MHz | 18:15–19:15 and 20:45–22:00 |
  | ~5730 MHz | from about 21:00, still on at 22:10 |

  - **I/Q dwell on 5730 MHz:** digital GFSK at exactly 1.5 Mbaud, constant envelope, long 0101… preamble plus sync.
  - **Two devices take turns:** a strong one sends 100.2 µs packets; a weaker one answers with 89.0 µs packets 461.8 µs later.
  - **Two channels:** they alternate between about 5730.3 and 5732.3 MHz.
  - **Repeating packets:** contents repeat bit for bit (idle or keep-alive).
  - **Best match:** a two-way proprietary wireless audio link (soundbar subwoofer or rear speakers, TV headphones, wireless speaker kit).
  - **Not yet captured:** the 5766 MHz signal (it had just switched off).
  - **Next:** note what's switched on at those times, do an on/off test while watching the 5 GHz waterfall, and capture 5766 MHz when it's on.
- **~4 MHz-wide signals:** seen near 2413–2417 MHz (18 Nov, continuous, once) and near 5820 MHz (bursty).

## Not seen
- **DECT:** no DECT. The early "DECT" energy was receiver overload from a nearby 2.4 GHz transmitter.
- **n41:** no LTE/NR structure, for the same reason.
