# A soundbar's wireless speaker link

Found at 5730 MHz as an unknown signal: short bursts every 4.5 ms, on two channels in turn. It is the link from an LG soundbar to its
wireless speakers, and it isn't encrypted, so the scanner can play it. An ESP32-C5 with the current firmware is needed, because it has to
record without gaps. Press **Listen** on the detection, or enter 5731 MHz in the Listen box.

The link carries three channels: two speakers and a subwoofer. The player's **Channel** menu plays all of them together or one alone, and
changes while it plays. Which speaker is left and which is right isn't known. The sound is that of the wireless speakers, not of the
soundbar: up to 5.3 kHz for the speakers and 1.8 kHz for the subwoofer. With quiet music the speakers use only 5 to 7 of their 16 bits, so they hiss.

## Which soundbars

Nothing in the decoder belongs to one particular soundbar. From the first few packets it works out the two or more channels, the
scrambling, the time between packets, where the sound begins, and which block is a speaker or the subwoofer.

- **Should work:** soundbars with the same kind of radio link, whatever their brand. The channels and the modulation match the published table of a Samsung
  speaker module (WSM520V, Avnera AV5100 chip), so some Samsung models may use it too. Only one LG soundbar has been heard so far; the rest was
  tested with made-up signals.
- **Its channels must lie within 4 MHz of each other.** Listen offers itself at 5729.5–5733.5 MHz, and elsewhere from 5725 to 5875 MHz if the detection is named as
  a speaker link (or with `mode: "soundlink"` in the API).
- **Won't work:** links of another make (WiSA, Bluetooth, Wi-Fi, 2.4 GHz modules), and any link that is encrypted. Each would need its own decoder.

## Format

Radio: pi/4-DQPSK, 1.5 Mbaud, 5730.35 and 5732.35 MHz in turn, a packet every 4.520 ms (measured without gaps). A strong transmitter
sends 282 bits. About 460 µs later a weaker one sends 260 bits when idle, or 260 + 456 per block, 5 to 8 blocks, with music.

**Scrambling.** All blocks are XORed with one shift register that runs on from block to block: each bit is the XOR of those 4, 22, 24, 30, 36 and 64 places
before it. Only its first 64 bits could differ between soundbars. They follow from the check bits of a single error-free packet: three blocks
give 108 equations for the 64 unknowns, and the 44 left over prove that it is such a packet.

**Blocks.** 384 bits of data, 12 of header, 24 not known (probably another checksum), and 36 check bits: a shortened BCH code (511, 475) over x⁹ + x⁴ + 1 that mends
up to 4 wrong bits. The lowest four header bits, *n*, say how many of 16 bits are left out at the top because the sound is quiet. Numbers are signed.
The two bits before *n* say which part of a channel's data the block holds.

| Block | Header, after unscrambling | Content |
|---|---|---|
| 0, 1 | `0000 0000 nnnn`, `0000 1000 nnnn` | One speaker each: 48 numbers, 10,619 a second, in the lowest 16 − *n* bits of each byte. Below *n* = 8 they don't fit, and the lowest bits are dropped (seen for 7; assumed for less) |
| 2 | `0001 0000 nnnn` | Subwoofer: 16 words of 24 bits, 3,540 a second, the number in the lowest 16 − *n* bits |
| 2, very quiet | `1001 0000 nnnn` | The same, but at the top of each 12 bits, sent twice |
| 3, 4 | `0000 0001 nnnn`, `0000 1001 nnnn`, sometimes parts 2 | More bits for each number of blocks 0 and 1: three upper bands, it seems, with values of 0 or 1 in the music so far. Not played |
| 5–7, in any order | `0001 0010 nnnn` | The previous packet's subwoofer again, exactly: 16-bit numbers after 2 × (16 − *n*) other bits. All zeros in about a quarter of the packets |
| | `0000 0010 nnnn`, `0000 1010 nnnn` | Part 2 of a speaker, in some packets. Its lowest 6 bits are those of the same packet's sound; not used |

That the sizes are right can be seen at the joints: in 4,969 packets, a packet's first number follows the last one's as smoothly as numbers within a
packet do, also where the size changes. The first version took the subwoofer's lowest 8 bits only, so loud bass wrapped round. That made it sound garbled.

The speakers' numbers also carry a slow swing below 60 Hz and a constant offset, which aren't music. A high-pass at 90 Hz takes them out.

## When a channel is out of reach

On 27 December 2026 the soundbar had moved one of its two channels: packets went out at 5730.32 and about 5786.57 MHz in turn. One recording can't cover both, so only every second
packet was heard. That looks like a regular link at half the speed. But the bass each packet repeats is then not that of the last packet heard, which gives it away. The subwoofer
is restored from those copies, and what isn't repeated is bridged with a curve (4.5 ms of very slow sound): in recordings with every second packet taken away, the result has a correlation
of 0.98 with the full one. The speakers have no such copy. They are left out of the mix, and on their own they sound broken up.

With ESP32-C5 firmware that has `RECHOP`, Listen looks for the missing channel: short recordings every 3 MHz over the whole band, until a packet with the same
scrambler start turns up. It then records on both frequencies in turn, changing over 1.5 ms after the start of each packet, and plays the speakers too. If it finds nothing, it
tries again after 20 s, then less and less often. If the soundbar changes channels, it looks again. So far this is tested on simulated signals only.

## How it plays

The board records at 4 million samples a second in 4 bits and sends the first 1.4 ms of each burst, which holds all blocks (0.62 ms over USB: blocks 0 to 2, so no repeated bass). `soundlink.py` finds the
symbols, mends errors, bridges lost blocks and packets smoothly, and levels the volume slowly. Together, the subwoofer is turned down to 12%, because it is sent far louder
than the speakers. The two speakers carry nearly the same sound with opposite sign (correlation −0.92 to −1.00 at 300–1000 Hz in 13 recordings), as surround
speakers do when stereo is spread to them: left minus right, and right minus left. Added as they are, they cancel. So a speaker that runs opposite to the
first is turned round in the mix. Voices in the middle of a stereo recording are missing from such channels; the soundbar plays those itself and doesn't send them. In recordings with music it read 97–100% of the packets.
