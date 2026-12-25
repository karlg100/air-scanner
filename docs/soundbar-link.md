# A soundbar's wireless speaker link

Found at 5730 MHz as an unknown signal: short bursts every 4.5 ms, on two channels in turn. It is the link from an LG soundbar to its
wireless speakers, and it isn't encrypted, so the scanner can play it. An ESP32-C5 with the current firmware is needed, because it has to
record without gaps. Press **Listen** on the detection, or enter 5731 MHz in the Listen box.

The sound is that of the wireless speakers, not of the soundbar: 10.6 kHz samples in 8 bits, plus bass. The higher notes are still
missing (blocks 3 and 4 below), and loud, fast passages can click. Only one soundbar has been heard, so other models may not play.

## Format

Radio: pi/4-DQPSK, 1.5 Mbaud, 5730.35 and 5732.35 MHz in turn, one cycle every 4.520 ms (measured without gaps). A strong transmitter
sends 282 bits. About 460 µs later a weaker one sends 260 bits when idle, or 260 + 456 per block, 6 to 8 blocks, with music.

Every bit is XORed with a fixed pattern that depends only on its place in the packet. A block is 384 bits of data, 36 more whose
meaning is only partly known, and 36 check bits: a shortened BCH code (511, 475) over x⁹ + x⁴ + 1 that mends up to 4 wrong bits.

| Block | Content |
|---|---|
| 0, 1 | One channel each: 48 samples of 8 bits, most significant first, 10,619 samples a second |
| 2 | Bass: 16 words of 24 bits, the signal in bits 16–23, 3,540 samples a second |
| 3, 4 | Related to 0 and 1, not worked out |
| 5 | The previous packet's bass again, inverted, in bits 12–19 |
| 6, 7 | Not looked at |

The top two bits of a sample in blocks 0 and 1 also depend on something in the block that isn't worked out. So samples are read modulo 64
(bass: modulo 128) and joined by taking the smallest step from one to the next.

## How it plays

The board records at 4 million samples a second in 4 bits and sends the first 0.58 ms of each burst, which holds blocks 0 to 2. That fits
through its USB link with nothing lost. `soundlink.py` finds the symbols, mends errors, bridges lost blocks and packets smoothly, and
levels the volume slowly. In 30 seconds on a Raspberry Pi 5 an earlier version of the same decoder read 99.6% of the packets.
