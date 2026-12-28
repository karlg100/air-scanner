# Lightning

Lightning crackles on every radio frequency at once, strongest at the low ones. With the **Lightning** band assigned to an
RTL-SDR (band dialog, under Maritime and weather), the dongle stays at 53 MHz for 10 s every 2 minutes and looks for flashes.
After one it listens every 20 s for 20 minutes.

**It hasn't met a storm yet.** The detector was built and tested with simulated flashes, alone and added to recorded noise.
Until it has been checked against real lightning, treat what it says as a hint, never as a safety warning.

## What you get

- A **tag on the timeline** when a flash-like crash is heard ("Possible lightning"), and another when more flashes make it
  likely ("Lightning likely nearby").
- Each flash with its time, length, impulses and strength in the band's **Decoded** list, one entry per storm, and over MCP.

| Shown as | Means |
| --- | --- |
| possible | Fewer than three flashes in half an hour, or all in one listening turn. Could still be something in the house. |
| likely | Three or more, over at least two turns. |

Flashes are never marked "decoded ✓": there is no checksum in a lightning strike, only a shape.

## How it tells a flash from everything else

A flash is thousands of impulses of about a microsecond, bunched unevenly over a tenth of a second to two seconds: the leader feeling
its way down, then a few return strokes. `receivers/lightning.py` cuts the I/Q into 13 µs looks and asks of each whether the
**middle of the passband** rose. An impulse lifts all of it; a transmitter only lifts its own part. Then the timing decides:

| Heard | Taken for |
| --- | --- |
| Over within 30 ms | a switch or relay |
| Steps of 1/100 or 1/120 s | a dimmer or lamp on the mains |
| Even steps, or repeated at an even interval | a switching supply, an electric fence |
| Single impulses here and there | clicks, several in a row |
| Longer than 2 s | a motor, a bad contact |
| One solid block of even strength, or during a redraw | the Pi's touchscreen, which also stands still while the dongle listens |

Beside a Pi 5 the recorded noise at 53 MHz repeated every millisecond, filling nearly half of it, probably the computer's own
USB. The detector listens in the quiet part of each millisecond, and passes over impulses that keep to one part of every
millisecond. On 70 s of that noise (rms 10 steps) it took nothing for a flash; without this it took 25. It was tuned on the same
70 s, so that is a start, not a false alarm rate. Of simulated flashes added to it, it found 7 of 7 with impulses of 16 steps or
more, 4 of 7 at 10 and 1 of 7 at 6.

The first live check (2026-12-24, 16 turns in 7 minutes) had louder noise than that recording, and gave 6 probable false alarms.
Four were single impulses strung together, which are passed over since. After that, with another antenna on: none in a fresh 80 s
recording, where all 40 simulated flashes of 6 to 40 steps were found, and none in 71 live turns (12 minutes of listening over
2 1/2 hours).

The threshold follows the house's own impulse noise, and the gain is turned down where strong stations would clip the
converter. The scanner's log says what each turn heard and rejected (`journalctl -u airscan-rx | grep lightning`).

## Limits

- **It misses flashes.** One dongle that also sweeps other bands listens about a twelfth of the time, less than half during a
  storm. It can notice a storm, not count strikes. **Lightning listen time** and **Listen for lightning every** on the
  dongle's card change that, at the cost of slower sweeps.
- **No distance or direction.** Strength depends on the flash as much as on how far it is.
- **Range is about line of sight** at 53 MHz: tens of kilometres at most, less with a small antenna indoors. Small antennas made
  for much higher frequencies (433 MHz, cellular) hear little at 53 MHz. A telescopic dipole with each arm at its longest, or a few metres of wire, hears much more.
- **The ESP32 receivers can't help:** they work above 1.8 GHz, where lightning is far weaker.

## If you want to rely on it

Use a receiver made for it, beside the scanner:

- An **AS3935 sensor board** (about $35, [SparkFun](https://www.sparkfun.com/sparkfun-lightning-detector-as3935.html)) listens at
  500 kHz all the time and estimates the distance to the storm, up to 40 km. Keep it away from the Pi, its display and
  switching supplies.
- A **second RTL-SDR** with only the Lightning band assigned, on a long wire or dipole, needs no new code.

## Checking it

The raw I/Q of the last three listening turns with a flash is kept in `data/lightning` (48 MB each), so a false alarm can be
looked into afterwards. `tools/lightning_check.py recording.cu8` replays a raw recording through the detector, as it is and with simulated flashes
added, and says how strong a flash must be to stand out.
