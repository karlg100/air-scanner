"""Where sound and pictures are on the air, and what a detection there can be played or decoded as.

The classifier finds signals from the sweeps (peaks, widths, duty cycle) and names them from each band's table. This
module adds what a person can do with one: tag(det) gives it a `media` field when it sits where stations carry audio
(FM and AM broadcast, airband, marine, NOAA weather, walkie-talkies, ham), pictures (weather fax, SSTV, weather
satellites) or video (TV, which is digital here and can't be shown, and analog cameras, which videostill.py takes a still picture of). The tag says which demodulator to use and the
frequency to tune, snapped to the service's channel grid (the sweep only knows a signal's centre to a bin or two).

It's identification by frequency plan and signal shape, not by listening: a ▶ on a detection means "this is where
voice/music would be"; whether it's speech or data you hear when you play it.
"""

# (lo, hi, type, mode, label, grid MHz, what) - first match wins, so specific channels come before wide ranges.
# type: audio | pictures | video. pictures entries carry the decoder in mode position as "mode/decoder".
RANGES = [
    # pictures first: specific channels
    (137.85, 137.95, "pictures", "iq/meteor", "Meteor-M weather satellite (LRPT)", 0, "Digital weather pictures; record a pass"),
    (137.05, 137.15, "pictures", "iq/meteor", "Meteor-M weather satellite (LRPT)", 0, "Digital weather pictures; record a pass"),
    (145.79, 145.81, "pictures", "nfm/sstv", "ISS (voice, SSTV events)", 0.005, "SSTV pictures during ARISS events"),
    (14.225, 14.240, "pictures", "usb/sstv", "SSTV calling (20 m)", 0, "Amateur slow-scan TV"),
    (21.335, 21.345, "pictures", "usb/sstv", "SSTV calling (15 m)", 0, "Amateur slow-scan TV"),
    (28.675, 28.685, "pictures", "usb/sstv", "SSTV calling (10 m)", 0, "Amateur slow-scan TV"),
    (7.168, 7.174, "pictures", "lsb/sstv", "SSTV calling (40 m)", 0, "Amateur slow-scan TV"),
    (3.842, 3.848, "pictures", "lsb/sstv", "SSTV calling (80 m)", 0, "Amateur slow-scan TV"),
    # video (not playable: digital, or beyond what the receivers stream)
    (54.0, 88.0, "video", "", "TV channel {tvch} (ATSC digital)", 0, "Digital TV: needs an ATSC tuner, not playable here"),
    (174.0, 216.0, "video", "", "TV channel {tvch} (ATSC digital)", 0, "Digital TV: needs an ATSC tuner, not playable here"),
    (470.0, 608.0, "video", "", "TV channel {tvch} (ATSC digital)", 0, "Digital TV: needs an ATSC tuner, not playable here"),
    (5729.5, 5733.5, "audio", "soundlink", "Soundbar's wireless speaker link", 0, "Plays the speaker channels together or one at a time, while the music is on, if the soundbar uses the kind of link known here (LG: yes); takes an ESP32-C5"),
    (5645.0, 5945.0, "video", "", "5.8 GHz analog video (FPV drone or camera)?", 0, "Analog video: no live view, but an ESP32-C5 can try for a still picture"),
    # audio
    (87.5, 108.0, "audio", "wfm", "FM station {f:.1f}", 0.1, "FM broadcast"),
    (118.0, 137.0, "audio", "am", "Airband {f:.3f}", 0.025, "Aircraft and towers (AM voice)"),
    (162.39, 162.56, "audio", "nfm", "NOAA Weather Radio {f:.3f}", 0.025, "Continuous weather broadcasts"),
    (156.0, 162.1, "audio", "nfm", "Marine VHF {f:.3f}", 0.025, "Boats and coast stations"),
    (462.5, 467.75, "audio", "nfm", "FRS/GMRS {f:.4f}", 0.0125, "Walkie-talkies"),
    (446.0, 446.2, "audio", "nfm", "PMR446 {f:.5f}", 0.00625, "Walkie-talkies (EU)"),
    (151.8, 154.7, "audio", "nfm", "MURS/business {f:.4f}", 0.0125, "Walkie-talkies and business radio"),
    (144.0, 148.0, "audio", "nfm", "2 m ham {f:.3f}", 0.005, "Amateur FM: repeaters and simplex"),
    (420.0, 450.0, "audio", "nfm", "70 cm ham {f:.4f}", 0.0125, "Amateur FM: repeaters and simplex"),
    (450.0, 470.0, "audio", "nfm", "UHF business {f:.4f}", 0.0125, "Business and public safety (many are digital)"),
    (26.96, 27.41, "audio", "am", "CB {f:.3f}", 0.01, "Citizens band (AM)"),
    (0.52, 1.71, "audio", "am", "AM station {khz:.0f} kHz", 0.01, "AM broadcast"),
    (4.99, 5.01, "audio", "am", "WWV 5 MHz", 0, "Time signal"), (9.99, 10.01, "audio", "am", "WWV 10 MHz", 0, "Time signal"),
    (14.99, 15.01, "audio", "am", "WWV 15 MHz", 0, "Time signal"),
    (5.9, 6.2, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (49 m)"),
    (7.2, 7.45, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (41 m)"),
    (9.4, 9.9, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (31 m)"),
    (11.6, 12.1, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (25 m)"),
    (13.57, 13.87, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (22 m)"),
    (15.1, 15.8, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (19 m)"),
    (17.48, 17.9, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (16 m)"),
    (21.45, 21.85, "audio", "am", "Shortwave {khz:.0f} kHz", 0.005, "Shortwave broadcast (13 m)"),
    (1.8, 2.0, "audio", "lsb", "160 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (3.5, 4.0, "audio", "lsb", "80 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (7.0, 7.3, "audio", "lsb", "40 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (14.0, 14.35, "audio", "usb", "20 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (18.068, 18.168, "audio", "usb", "17 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (21.0, 21.45, "audio", "usb", "15 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (24.89, 24.99, "audio", "usb", "12 m ham {khz:.1f} kHz", 0, "Amateur SSB"),
    (28.0, 29.7, "audio", "usb", "10 m ham {khz:.1f} kHz", 0, "Amateur SSB and FM"),
]

# HF weather fax: published (centre) frequencies, kHz. The dial goes 1.9 kHz below, in USB.
FAX = [("NMF Boston", f) for f in (4235, 6340.5, 9110, 12750)] + \
      [("NMC Point Reyes", f) for f in (4346, 8682, 12786, 17151.2, 22527)] + \
      [("NOJ Kodiak", f) for f in (2054, 4298, 8459, 12412.5)] + \
      [("KVM70 Honolulu", f) for f in (9982.5, 11090, 16135)] + \
      [("GYA Northwood", f) for f in (2618.5, 4610, 8040, 11086.5)] + \
      [("DDK Pinneberg", f) for f in (3855, 7880, 13882.5)] + \
      [("JMH Tokyo", f) for f in (3622.5, 7795, 13988.5)] + \
      [("VMC/VMW Australia", f) for f in (5100, 11030, 13920, 20469)]

# What a detection must look like to carry audio: these classifier kinds, and no wider than this (MHz)
KINDS = {"known", "cw", "unknown_burst", "tv"}
MAX_SOUNDLINK = 8.0            # MHz: the soundbar's two channels look 3 to 5 MHz wide in the sweeps, depending on its level
MAX_W = {"audio": 0.4, "pictures": 0.3, "video": 10.0}
MIN_ANALOG_VIDEO = 1.5         # MHz: FM video spreads over many MHz, so a thin steady line at 5.8 GHz is a carrier or interference


# Slow-scan TV is sent on one calling frequency in each band: the dial setting, which isn't the middle of the signal
SSTV_DIAL = {14.225: 14.230, 21.335: 21.340, 28.675: 28.680, 7.168: 7.171, 3.842: 3.845, 145.79: 145.8}


def _snap(f, grid):
    if not grid: return f
    return round(round(f / grid) * grid, 6)


def _fill(label, f):
    try:
        from classify import us_tv_channel
        return label.format(f=f, khz=f * 1000, tvch=us_tv_channel(f) or "?")
    except (KeyError, ValueError, IndexError):
        return label


def fax_at(mhz, tol_khz=3.0):
    """(station, published kHz) for a weather-fax frequency, or None."""
    k = mhz * 1000
    for st, f in FAX:
        if abs(k - f) <= tol_khz or abs(k - (f - 1.9)) <= tol_khz: return st, f
    return None


def lookup(mhz, width=0.0):
    """What a signal at mhz (width MHz) would carry, or None: dict(type, mode, decoder, mhz (to tune), label, what, playable)."""
    fx = fax_at(mhz)
    if fx:
        st, f = fx
        return dict(type="pictures", mode="usb", decoder="wefax", mhz=round((f - 1.9) / 1000, 6), label=f"Weather fax {st} {f:g} kHz",
                    what="Weather charts by radio fax", playable=True)
    for lo, hi, typ, mode, label, grid, what in RANGES:
        if not (lo <= mhz <= hi) or width > (MAX_SOUNDLINK if mode == "soundlink" else MAX_W[typ]): continue
        mode, _, dec = mode.partition("/")
        f = 5731 if mode == "soundlink" else SSTV_DIAL.get(lo) if dec == "sstv" else _snap(mhz, grid)      # the soundbar's two channels at once
        if typ == "audio" and mode == "wfm" and abs(f - mhz) > 0.04: f = _snap(mhz, 0.05)    # EU 50 kHz raster
        return dict(type=typ, mode=mode or None, decoder=dec or None, mhz=f, label=_fill(label, f), what=what,
                    playable=typ != "video")
    return None


def _link_place(mhz):
    import soundlink
    return soundlink.place(mhz)


def tag(dets, band=None):
    """Add `media` to detections that sit where audio, pictures or video are carried."""
    for d in dets:
        if d.get("kind") not in KINDS | {"learned", "wideband"}: continue
        m = lookup(d.get("center", (d["lo"] + d["hi"]) / 2), d["hi"] - d["lo"])
        if "speaker link" in d.get("label", "") and not (m and m["mode"] == "soundlink") and (f := _link_place(d.get("center", (d["lo"] + d["hi"]) / 2))):
            m = dict(lookup(5731), mhz=f)                                          # the same kind of link on other channels
        if d["kind"] in ("learned", "wideband") and m and m["mode"] != "soundlink": continue
        if m and m["type"] == "video" and m["mhz"] > 5000 and d["hi"] - d["lo"] < MIN_ANALOG_VIDEO: continue
        if m and m["mode"] == "wfm" and "carrier" in d.get("label", ""): continue          # a bare carrier in the FM band is no station
        if m: d["media"] = m
    return dets


def catalogue():
    """Every band and channel where audio, pictures or video may be, for the Media page."""
    out = [dict(lo=lo, hi=hi, tune=SSTV_DIAL.get(lo) if m.endswith("/sstv") else None, type=t, mode=m.partition("/")[0] or None, decoder=m.partition("/")[2] or None,
                label=label.split(" {")[0].replace("TV channel", "TV"), what=what, playable=t != "video")
           for lo, hi, t, m, label, grid, what in RANGES]
    out += [dict(lo=round((f - 1.9) / 1000, 6), hi=round((f - 1.9) / 1000, 6), type="pictures", mode="usb", decoder="wefax",
                 label=f"Weather fax {st} {f:g} kHz", what="Weather charts by radio fax (dial 1.9 kHz below)", playable=True) for st, f in FAX]
    return sorted(out, key=lambda o: o["lo"])
