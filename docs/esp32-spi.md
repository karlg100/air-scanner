# ESP32 boards over SPI

The ESP32-C5's USB port runs at 12 Mbit/s, which carries about 1 MB/s. A recording without gaps can fill the board's 8 MB of memory
faster than that. Four wires to the Pi's second SPI bus give the samples a faster way out. USB stays connected: it powers the board
and carries the commands. Without the wires everything works as before, over USB.

## Wiring the ESP32-C5

For a Seeed XIAO ESP32-C5 and a Raspberry Pi 5. Switch the Pi off first, and keep the wires under about 10 cm.

| Wire | XIAO | ESP32-C5 | Pi header pin | Pi |
| --- | --- | --- | --- | --- |
| Clock | D8 | GPIO8 | 40 | GPIO21, SPI1 SCLK |
| Data to the Pi | D9 | GPIO9 | 35 | GPIO19, SPI1 MISO |
| Select | D10 | GPIO10 | 36 | GPIO16 |
| Data ready | D5 | GPIO24 | 37 | GPIO26 |
| Ground | GND | | 39 | |
| Ground | GND | | 34 | |

![Pinouts of the XIAO ESP32-C5, the Raspberry Pi's 40-pin header and a 30-pin ESP32-WROOM-32 board, with the wires between them](images/esp32-spi-wiring.svg)

The picture also shows a second board, an original ESP32 ([below](#a-second-board-the-original-esp32)). Each works without the other.

**Wrap the ground wire around the four signal wires** (clock, data, select and data ready), over their whole length. It shields them: without it
they add noise at 2.4 GHz while the board sends (measurements below).

Seen from below, the XIAO's two rows of pins swap sides. On a touchscreen board the solder pads can be in another order than on the
Pi, so go by the GPIO numbers printed there.

Don't connect 5V or 3V3: the board gets its power from USB. Pin 38 (MOSI) stays empty, nothing is sent that way.
SPI0 isn't used because Adafruit's PiTFT screens need it. Those screens bring pins 27 to 40 out as solder pads.

## A second board: the original ESP32

An original ESP32 (ESP32-WROOM-32) sends everything through a serial chip, and a CH340 loses bytes above 230,400 baud on a Pi: one capture of
16,380 samples takes 1.4 seconds. Over SPI it takes 32 milliseconds. The board has its own pins on the Pi,
so it doesn't slow the ESP32-C5 down. It has no memory for recordings without gaps; it only delivers its captures faster.

| Wire | 30-pin ESP32 board | Pi header pin | Pi |
| --- | --- | --- | --- |
| Clock | D18 | 29 | GPIO5 |
| Data to the Pi | D19 | 33 | GPIO13 |
| Select | D5 | 32 | GPIO12 |
| Data ready | D4 | 31 | GPIO6 |
| Ground | GND, next to D15 | 30 | |

The same rules apply: Pi off, wires under about 10 cm, the ground wire wrapped around the other four, no 3V3 or VIN.

These pins aren't one of the Pi's own SPI buses. The matching one, SPI5, has its clock on pin 10, which an Adafruit PiTFT covers. The scanner
makes the clock with the Pi 5's programmable I/O (PIO) instead, which works on any pin, so this needs a Pi 5. There is nothing to set up: `/dev/pio0` is there
on a current Raspberry Pi OS, and the scanner's user needs the group `gpio`. `AIRSCAN_ESP32_PINS` names other GPIOs for clock, data, select
and ready (`5,13,12,6`).

The board needs a firmware whose `CAPS` lists `CAPSPI`. When the scanner opens the board, it sends itself known data over the wires and picks the
fastest clock without errors. Without the wires, or after errors at the slowest clock, captures go over the serial port as before.
`tools/spi_capture_test.py PORT` tries every clock and times captures both ways.

Measured on a Pi 5 with wires as above and the ground wrapped around them:

| | Serial port, 230,400 baud | SPI at 12.5 MHz |
| --- | --- | --- |
| One capture of 16,380 samples | 1,431 ms | 32 ms |
| Failed captures | 0 of 5 | 0 of more than 1,300 |

2.5 to 12.5 MHz carried all test data without an error; 14.3 and 20 MHz failed at once. The scanner chose 12.5 MHz, a little above the 10 MHz
that Espressif names. Both boards can send at the same time: the ESP32-C5 kept its 33 MHz without a damaged block, and the noise level at 5.7 GHz
stayed within 0.2 dB.

The kernel log shows "requested source burst length 8 exceeds supported burst length 7 - data may be lost" for each capture. No data was lost.

**Pins for one more board:** header pins 11, 13, 15 and 16 (GPIO17, 27, 22 and 23), with ground on 14, are free too, and the programmable I/O can use them. They lie under an
Adafruit PiTFT, whose display and touch panel use only GPIO7 to 11, 24 and 25. Pin 12 (GPIO18) can switch its backlight. The scanner has no support for a third board on the wires yet.

## Setting up the Pi for the ESP32-C5

1. Add `dtoverlay=spi1-1cs,cs0_pin=16` to `/boot/firmware/config.txt`, under `[all]`.
2. Restart the Pi. `/dev/spidev1.0` appears. The scanner's user needs the groups `spi` and `gpio`.

The board needs a firmware whose `CAPS` lists `SPI`. When the scanner opens the board it sends itself known data and picks the fastest
clock without errors, 33 MHz at most ([why not more](#why-not-faster-than-33-mhz)). The receiver's details then show it behind "Link". Errors in a recording lower the clock by
one step. Below the lowest one, or when a recording over SPI breaks off, recordings go back to USB until the board is opened again. `tools/record_test.py PORT --steps spi` measures every clock.

Measured on a Pi 5 with a XIAO ESP32-C5:

| | USB | SPI at 33 MHz |
| --- | --- | --- |
| Data | about 1 MB/s | 3.9 MB/s, 16 MiB without an error |
| Everything, 4 MS/s, 4-bit samples | not kept up with | 10 seconds complete, with half of the board's memory used |
| Everything, 4 MS/s, 8-bit samples | not kept up with | about 80% of 3 seconds |
| Only signals, 8 MS/s, 8-bit samples | fills the memory in about 2 seconds on a busy link | 10 seconds of a wireless speaker link complete, almost no memory used |

Firmware with `REC1M` in its `CAPS` can also record at 2 and 1 MS/s. 2 MS/s with 4 bits or 1 MS/s with 8 bits need about 2.1 MB/s, half
of what the link carries, so such a recording doesn't depend on the board's memory. A minute of everything lost nothing. With the board's PSRAM
switched off, 1 MS/s still lost nothing, and 2 MS/s 0.01 to 0.05%.

These come from `tools/record_test.py`. In the scanner itself, a range up to 3.8 MHz wide is recorded at 4 MS/s, and a recording of
everything ends at the size limit, after about 4.4 seconds. A range of 4 MHz already takes 8 MS/s, which the link can't carry nonstop: about
70% was kept.

**Wrap a ground wire around the four signal wires.** Without that, the noise level at 2.4 GHz rose by 4 to 6 dB while the board was sending over
SPI, at every clock from 12.5 to 33 MHz. That is enough to keep a squelch open, so the memory fills with silence. With the ground wire wrapped
around them the rise was 1.2 to 2.2 dB (medians of 20 rounds at night, with little traffic). At 5.2 to 5.8 GHz there is no difference either way.
An original ESP32 sending over its own wires adds nothing measurable.

Recordings at 2.4 GHz therefore go over USB until you turn on **SPI for 2.4 GHz recordings too** in the receiver's settings. With wrapped wires
and that setting, 2-second recordings with a squelch took 2.7 seconds instead of 5.9 and lost fewer samples (0.35% instead of 0.85%). But weak
packets drown in the extra noise: in 48 pairs of recordings, SPI gave 87% as many Bluetooth packets as USB (69% at 2478 MHz) and about as many
devices. So leave it off if you want as many packets as possible, and turn it on if the time matters more.

The kernel log shows "requested source burst length 4 exceeds supported burst length 3 - data may be lost" while blocks arrive. All test
data came through intact all the same.

The fetching needs a processor core that isn't busy. With the whole program tied to one core, the 4-bit recording lost 5%.

### Why not faster than 33 MHz

The Pi divides 200 MHz by an even number, so the next steps are 50 and 100 MHz. The ESP32-C5's datasheet allows 40. Tested with the ground wire wrapped:

- **50 MHz** carries 5.7 MB/s and passes short tests, but 0.6 to 2% of the blocks arrive damaged, and about a third in a recording. The board sends one old byte
  for the whole block when more than about 0.3 ms pass between the end of one block and loading the next. Loading early avoids that, but then
  a transfer sometimes ends too soon. Fifteen ways of loading a block were tried, and none was clean with pauses. All but one of them were at 33 MHz.
- **100 MHz** fails on the Pi's side: its receive buffer overflows.

## How it works

The board can't start a transfer, so it changes the level of its ready line for every block that waits. The Pi counts edges and clocks
16,384 bytes for each (4096 from a board without PSRAM; the reply to the command says which, as `spi`). The board works in SPI mode 0. The Pi reads in mode 1, half a clock later, because the board's answer comes too late
for mode 0 above 25 MHz:

| Offset | Bytes | Field (little-endian) |
| --- | --- | --- |
| 0 | 4 | ASCII `SPB1` |
| 4 | 4 | Block number, from 0 |
| 8 | 4 | Payload bytes; what follows them is filler |
| 12 | 4 | All three words above and `0x5a5aa5a5`, exclusive or |
| 16 | 16 | Spare |
| 32 | up to 16,352 (4064) | The same frames that USB would carry |

The original ESP32 uses the same header with blocks of 32,808 bytes: one capture each, as signed I and Q bytes, up to 32,768 of them, then filler. Its
first spare word holds the payload's CRC-32. It works in SPI mode 1. `CAPSPI <samples> <rate>` answers like `CAP16`, but the payload comes over SPI;
`CAPSPI?` offers the last one again.
