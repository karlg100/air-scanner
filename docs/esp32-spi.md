# Recordings over SPI (ESP32-C5)

The ESP32-C5's USB port runs at 12 Mbit/s, which carries about 1 MB/s. A recording without gaps can fill the board's 8 MB of memory
faster than that. Four wires to the Pi's second SPI bus give the samples a faster way out. USB stays connected: it powers the board
and carries the commands. Without the wires everything works as before, over USB.

## Wiring

For a Seeed XIAO ESP32-C5 and a Raspberry Pi 5. Switch the Pi off first, and keep the wires under about 10 cm.

| Wire | XIAO | ESP32-C5 | Pi header pin | Pi |
| --- | --- | --- | --- | --- |
| Clock | D8 | GPIO8 | 40 | GPIO21, SPI1 SCLK |
| Data to the Pi | D9 | GPIO9 | 35 | GPIO19, SPI1 MISO |
| Select | D10 | GPIO10 | 36 | GPIO16 |
| Data ready | D5 | GPIO24 | 37 | GPIO26 |
| Ground | GND | | 39 | |
| Ground | GND | | 34 | |

![Pinouts of the XIAO ESP32-C5 and the Raspberry Pi's 40-pin header, with the six wires between them](images/esp32-spi-wiring.svg)

Seen from below, the XIAO's two rows of pins swap sides. On a touchscreen board the solder pads can be in another order than on the
Pi, so go by the GPIO numbers printed there.

Don't connect 5V or 3V3: the board gets its power from USB. Pin 38 (MOSI) stays empty, nothing is sent that way.
SPI0 isn't used because Adafruit's PiTFT screens need it. Those screens bring pins 27 to 40 out as solder pads.

## Setting up the Pi

1. Add `dtoverlay=spi1-1cs,cs0_pin=16` to `/boot/firmware/config.txt`, under `[all]`.
2. Allow whole blocks: `echo 'options spidev bufsiz=16384' | sudo tee /etc/modprobe.d/airscan-spi.conf`.
3. Restart the Pi. `/dev/spidev1.0` appears. The scanner's user needs the groups `spi` and `gpio`.

The board needs a firmware whose `CAPS` lists `SPI`. When the scanner opens the board it sends itself known data and picks the fastest
clock without errors, 33 MHz at most (50 MHz passed short tests, but damaged recordings). The receiver's details then show it behind "Link". Errors in a recording lower the clock by
one step. Below the lowest one, or when a recording over SPI breaks off, recordings go back to USB until the board is opened again. `tools/record_test.py PORT --steps spi` measures every clock.

## How it works

The board can't start a transfer, so it changes the level of its ready line for every block that waits. The Pi counts edges and clocks
16,384 bytes for each, in SPI mode 0:

| Offset | Bytes | Field (little-endian) |
| --- | --- | --- |
| 0 | 4 | ASCII `SPB1` |
| 4 | 4 | Block number, from 0 |
| 8 | 4 | Payload bytes; what follows them is filler |
| 12 | 4 | All three words above and `0x5a5aa5a5`, exclusive or |
| 16 | 16 | Spare |
| 32 | up to 16,352 | The same frames that USB would carry |
