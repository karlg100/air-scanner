"""Decoders for data signals on narrow FM and FSK channels, from raw I/Q. numpy only.

  dsp.py     channel filter, FM discriminator, AFSK and FSK bit recovery, HDLC frames, BCH(31,21)
  aprs.py    amateur packet radio (AX.25 at 1200 baud): positions, weather stations, messages
  same.py    weather radio alerts (SAME headers)
  sonde.py   weather balloons (Vaisala RS41)
  pager.py   POCSAG and FLEX pagers: which transmitter, speed and pager numbers, never the messages
  lora.py    LoRa: Meshtastic nodes and LoRaWAN sensors, without their encrypted contents
  acars.py   text messages between airliners and the ground
  ais.py     ships and coast stations (AIS)
  tpms.py    tire pressure sensors too weak for rtl_433 (two Toyota types and Ford's)

Every decoder is a function decode(x, fs, fc_mhz) -> [dict], one dict per message whose checksum is right: `model`, `id`,
`freq` (MHz), `t` (seconds into the capture), `summary` (one line for people) and its own fields. They run in two places:
receivers/datarx.py listens on their channels (tpms.py runs next to rtl_433, in receivers/rtl433.py), and an unknown signal at
their frequencies is tried on all of them.
"""
from . import aprs, same, sonde, pager, lora, ais, acars, tpms

ALL = (aprs, same, sonde, pager, lora, ais, acars, tpms)


def covers(mhz):
    """Does any of the decoders work at this frequency?"""
    return any(lo <= mhz <= hi for m in ALL for lo, hi in m.RANGES)


def decode_any(x, fs, fc_mhz):
    """Every decoder whose frequencies are inside this capture."""
    out = []
    for m in ALL:
        if any(lo < fc_mhz + fs / 2e6 and hi > fc_mhz - fs / 2e6 for lo, hi in m.RANGES):
            out += m.decode(x, fs, fc_mhz)
    return out
