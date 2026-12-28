# Unknown signals

When the classifier sees a signal it can't name, the scanner records it, tries every decoder it has, and keeps what's left
for an AI assistant (or you) to work out. What's learned becomes a classifier, so the signal has a name from then on.

## What happens by itself

1. **Noticed.** Every minute the web server looks at the last minutes' detections. A signal with no name, or one guessed from
   its frequency alone (labels ending in "?", "remote or sensor"), opens a *case*. Faint one-offs don't, and neither do
   combs, spurs and carriers.
2. **Captured.** The next sweep that shows the signal triggers an I/Q capture straight away, while it's still there.
   Sweeping on that receiver pauses for 8 s at most, or 12 and 20 s if earlier tries caught nothing.
   - At most one automatic capture every 3 minutes per receiver.
   - It never interrupts Listen, Follow, a recording, focus mode or a capture you asked for. If one of those starts during
     a capture, the capture is dropped within about a second and tried again later.
   - A try that catches nothing, or only something too weak to read, is repeated after 5 minutes, then 1, 6 and 24 hours.
   - Networks that hop over 863–870 or 902–928 MHz would fill the list, so at most six cases are open in each of those ranges.
3. **Decoded.** The packet decoders (802.11, BLE, 802.15.4, DECT), the LTE/NR check, rtl_433's device decoders and every
   learned classifier run on it.

| State | Meaning |
| --- | --- |
| `waiting` | not captured yet |
| `identified` | a decoder proved what it is: a valid checksum, or a cyclic prefix. Or it's the Pi's own touchscreen (below). The detection takes that name |
| `needs_ai` | captured, but nothing decoded it |
| `solved` | a learned classifier names it |
| `dismissed` | not worth it; it won't be captured again |

An rtl_433 match without a checksum doesn't count as proof, because a stray pattern can pass for some device. It's listed
as `rtl_433_unproven`.

**The Pi's own touchscreen:** every redraw of a PiTFT is a 0.1 s burst of radio noise that a receiver beside it hears, on several
frequencies. The touchscreen app notes when it redraws, and does so at irregular moments during a capture, so that nothing else can
keep in step with it. A capture compares the signal level while the picture is sent to the display with the level at all other
times. If at least three redraws, and most of them, are louder, and hardly anything else is, the signal is named *This Pi's touchscreen (interference)* and isn't captured again. A real device on the same frequency would
carry that name too in the detections; its decoded packets still show up. The noise repeats every 1.5625 MHz (the display's pixel
clock), so once one signal turns out to be the screen, bursts on that pattern with another name, such as pagers or trunked radio,
get a capture too. They keep their name unless they are louder during the redraws as well. Signals captured before this check existed need a new
capture (`capture_unknown_signal`).

**Turning it off:** *Capture unknown signals* in each receiver's settings (`unknown_iq`). `AIRSCAN_UNKNOWN_EVERY_S` changes the
3 minutes, and `AIRSCAN_UNKNOWN_KEEP` how many of these captures stay on disk (40, up to 3 MB each). They don't count towards
the 40 of your own that are kept.

## Working one out with an AI assistant

Connect an assistant ([mcp.md](mcp.md)) and ask:

```
Use the air-scanner tools to work out the unknown signals that need analysis. For each one, tell me what you measured, what
you think it is and how sure you are. Save a classifier when one fits its captures. Dismiss electrical noise.
```

| Tool | For |
| --- | --- |
| `list_unknown_signals`, `get_unknown_signal` | what there is, and everything measured about one |
| `get_iq_picture` | a look at it: spectrogram, strength and frequency on one time axis |
| `demodulate`, `get_iq_samples` | other modes, centres and bandwidths; raw samples |
| `capture_unknown_signal` | a new or longer capture |
| `test_classifier` | a dry run: does the rule fit this signal, what else does it match |
| `save_classifier`, `list_classifiers`, `delete_classifier` | keep it, see them, undo it |
| `resolve_unknown_signal` | dismiss it, or have it captured again |

A read-only token can look and test, but not capture, save or dismiss.

## Learned classifiers

A classifier is data, not code. An assistant can add one over the network without being able to run anything on the Pi.

```json
{
  "name": "Garden thermometer",
  "about": "OOK PWM, 48 bits sent 3 times; bits 0-7 are fixed, bits 8-19 follow the temperature",
  "sweep": {"lo": 434.30, "hi": 434.40},
  "iq": {"modulation": "ook", "coding": "PWM", "pulse_us": [225, 415], "bits_contain": "10110011"},
  "flex": "m=OOK_PWM,s=225,l=415,r=4000,bits>=40,get=@0:{8}:id,get=@8:{12}:temperature_raw"
}
```

- **`sweep`** (required): where it's found. Optionally `min_width_khz`, `max_width_khz`, `min_duty` and `max_duty`.
- **`iq`**: what a capture has to look like. Every value given has to fit, within 15% (`tolerance`), in at least two capture segments
  (one is enough with 20 or more fixed bits in `bits_contain`).
  List all the common pulse widths: together they must cover 60% of the pulses, because noise has a few of every width.
  `modulation` is `ook`, `fsk` or `dqpsk`. Also `gap_us`, `symbol_rate_kbaud`, `deviation_khz`, `min_bits`, `max_bits`.
- **`flex`**: an [rtl_433 flex decoder](https://github.com/merbanan/rtl_433/blob/master/conf/rtl_433.example.conf) that reads the
  message. rtl_433 then also uses it while listening on the ISM bands, with an extra listening window if the signal is
  outside the usual ones, and its readings show up as **decoded ✓**.

**What the name is worth:** a rule with `iq` or `flex` gives its name as *likely* where a capture has matched it. Anywhere else in
its range, and for rules with only a `sweep` part, the name is *possible* and ends in "?". Such a signal is captured and
checked against the rule in turn.

`save_classifier` refuses a rule that doesn't fit the captures of the signal it's for. Something that needs real code belongs in
`classifiers/` ([identification.md](identification.md#the-classifiers-folder)).

## Limits

- An ESP32 capture is under 1 ms, so slow packets are cut off and most sub-GHz work needs an RTL-SDR (0.26 s per segment).
  With `msps` 8 or 4 it lasts 2 or 4 ms, but signals beside the range can fold in.
  An ESP32-C5 can also record up to a minute without gaps: `capture_iq` with `gapfree`.
- A signal has to last until a sweep shows it again. A key fob pressed once is gone by then.
- Frequency hoppers are left to the [902–928 MHz classifier](identification.md#902928-mhz-meters-lora-mesh-networks-and-wi-fi-halow).
- Encrypted messages can be recognised, but not read.
