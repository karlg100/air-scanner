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
up to 4 wrong bits. The lowest four header bits, *n*, say how many of 16 bits are left out at the top because the sound is quiet. Numbers are signed. In complete silence *n* seems to reach 16,
with the next header bit; that is assumed, not yet recorded.

| Block | Header, after unscrambling | Content |
|---|---|---|
| 0, 1 | `0000 0000 nnnn`, `0000 1000 nnnn` | One speaker each: 48 numbers, 10,619 a second, in the lowest 16 − *n* bits of each byte. Below *n* = 8 they don't fit, and the lowest bits are dropped (seen for 7; assumed for less) |
| 2 | `0001 0000 nnnn` | Subwoofer: 16 words of 24 bits, 3,540 a second, the number in the lowest 16 − *n* bits |
| 2, very quiet | `1001 0000 nnnn` | The same, but at the top of each 12 bits, sent twice |
| 3, 4 | `0000 x0yy nnnn` | More bits for each number of blocks 0 and 1: three upper bands, it seems, with values of 0 or 1 in the music so far. Not played |
| 5 | | The previous packet's subwoofer again |
| 6, 7 | | Not looked at |

That the sizes are right can be seen at the joints: in 4,969 packets, a packet's first number follows the last one's as smoothly as numbers within a
packet do, also where the size changes. The first version took the subwoofer's lowest 8 bits only, so loud bass wrapped round. That made it sound garbled.

The speakers' numbers also carry a slow swing below 60 Hz and a constant offset, which aren't music. A high-pass at 90 Hz takes them out.

## How it plays

The board records at 4 million samples a second in 4 bits and sends the first 0.62 ms of each burst, which holds blocks 0 to 2. `soundlink.py` finds the
symbols, mends errors, bridges lost blocks and packets smoothly, and levels the volume slowly. Together, the subwoofer is turned down to 12%, because it is sent far louder
than the speakers. The two speakers carry nearly the same sound with opposite sign (correlation −0.92 to −1.00 at 300–1000 Hz in 13 recordings), as surround
speakers do when stereo is spread to them: left minus right, and right minus left. Added as they are, they cancel. So a speaker that runs opposite to the
first is turned round in the mix. Voices in the middle of a stereo recording are missing from such channels; the soundbar plays those itself and doesn't send them. In recordings with music it read 97–100% of the packets.
