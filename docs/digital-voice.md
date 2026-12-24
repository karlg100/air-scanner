# Digital voice: P25 and DMR

Follow mode, **Listen** and the Pi speaker recognise digital calls by themselves. Nothing needs to be set per channel.

| System | Who uses it | What you get |
| --- | --- | --- |
| **P25 Phase 1** | most digital police and fire channels in North America | speech, talkgroup, radio number, NAC, emergency flag |
| **P25 control channel** | trunked systems (Phase 1 and 2) | the system's id and site, and which talkgroups are active; no speech |
| **DMR** | business, utilities, schools, some public safety | talkgroup or called radio, radio number, colour code, slot, emergency flag; no speech |
| **Anything encrypted** | many police departments | labelled "encrypted", with the algorithm, talkgroup and radio number when they're sent in the clear; never decoded |
| NXDN, P25 Phase 2 voice, D-STAR, Fusion | | not recognised |

Calls and what was read from them are kept in the Police & Fire page's call log for 90 days, and MCP's `list_safety_channels` returns
them. Speech from a P25 call starts once the call has said that it isn't encrypted: at once if its first moment was heard, up to
0.4 s later if not, and nothing is lost. The "encrypted" label needs a clean read, and an algorithm that isn't in
the standard's list has to be read twice, so that a weak signal isn't taken for an encrypted one. An encrypted call is left after its
radio number is known, and its channel is skipped for 15 s.

## What one dongle can do

- **Ordinary (conventional) channels:** all of it. One dongle checks every picked channel in turn and stays on the one that talks.
- **Trunked systems:** these move each call to a different frequency, announced on a control channel that has to be heard all the
  time. When all of a site's frequencies fit in one 2.4 MHz window, one dongle could do both. Most sites spread wider, and then it
  takes a second dongle. The scanner reads a control channel it lands on, but doesn't chase its calls.
- **Antenna:** a whip cut for 433 MHz works from about 400 to 480 MHz, less well at 150-160 MHz and poorly at 700-900 MHz.

## Why DMR has no sound

P25 Phase 1 uses the IMBE codec, whose patents have expired. DMR and P25 Phase 2 use its successor, AMBE+2. At least one US patent
on it (8,359,197, Digital Voice Systems) is reported to run until 20 May 2028, so no AMBE+2 decoder is included here.

## How it works

`digital/` holds one file per system; `digital/__init__.py` says what such a file must provide, and new ones are picked up by themselves.

1. `audio.Demodulator` turns the channel into FM discriminator output, as for analog voice.
2. `SyncDetector` looks for each system's 48-bit frame sync. The last 1.5 s are kept, so a call's start isn't lost.
3. `symbols.py` takes timing, tuning error and deviation from every sync, and reads the 4-level symbols of the frame after it.
4. `p25.py` and `dmr.py` undo the error correction (`fec.py`). Only fields whose checksum is right are shown.
5. `imbe.py` turns P25's voice frames into sound at 8 kHz, which is brought to the scanner's audio rate.

In simulation P25 speech and radio numbers still decode at 6 dB signal to noise (in 12.5 kHz).
`tests/radio_tx.py` is a small P25 and DMR transmitter for the tests.

The IMBE tables and the reading of the standard come from the [sdr-p25](https://crates.io/crates/sdr-p25) crate by Mark Tomlin,
MimoCAD Inc. (MIT licence, reproduced in `digital/imbe_tables.py`).
