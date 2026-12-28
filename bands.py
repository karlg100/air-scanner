#!/usr/bin/env python3
"""Bands and receivers for ESP Air Scanner: which bands exist, which receiver can hear each one, and how each receiver
sweeps it. Used by scanner.py (one worker per receiver), rxd.py, web.py and tft.py.

Receivers come from the plugins (receivers/): the supervisor (rxd.py) records every receiver it has seen in
meta["rx_caps"], and load_receivers() reads that back. The two original ESP-SDR receivers (sdr24, sdr5) are built in so
everything still works before the supervisor has run.

Band assignment (meta["band_assign"], set from the web page's hardware panel): each band is swept by at most one
receiver. A receiver can only be given bands it can hear ("yes" or "partial" in support()). Plugins can add bands
(add_band); the sub-GHz bands below are for I/Q receivers such as an RTL-SDR.
"""
import json
import numpy as np

STEP = 0.3125                         # MHz per bin on the ESP-SDR bands: 80 MS/s, 256-bin FFT

# Wi-Fi 5 GHz 20 MHz channels (US + UNII-4), centre = 5000 + 5*ch
CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
       149, 153, 157, 161, 165, 169, 173, 177]
CH5_FC = {c: 5000.0 + 5 * c for c in CH5}
DFS5 = set(range(52, 65, 4)) | set(range(100, 145, 4))
UNII = [("UNII-1", 36, 48), ("UNII-2A · DFS", 52, 64), ("UNII-2C · DFS", 100, 144), ("UNII-3", 149, 165), ("UNII-4", 169, 177)]
CH5_CODE = lambda ch: 1000 + ch       # metrics code per 5 GHz channel

BANDS = {}
BAND_ORDER = []
GROUP_ORDER = ["Survey", "Wi-Fi and Bluetooth", "Sensors, remotes and meters", "Phones and cellular", "Aviation",
               "Maritime and weather", "Amateur and personal radio", "Broadcast", "Satellites and navigation",
               "HF (shortwave and below)", "Other"]


def add_band(key, label, f_lo, f_hi, short=None, step=STEP, regions=None, table=None, about="", known=None, color=None,
             auto=True, group=None, region=None, dwell_ms=None, every_s=None, chan=None):
    """Define (or redefine) a band. regions: {metrics code: (name, lo, hi)} tracked as noise-floor cards and trends;
    codes must be unique across bands. known: [(lo, hi, label, note)] signals expected there, for the classifier; a label
    may use {f} (peak frequency, MHz) and {tvch} (US TV channel).
    auto=False: never assigned to a new receiver on its own (you pick it in the hardware panel); group: heading it's
    listed under; region: "US", "EU"... where it applies (None: everywhere); dwell_ms: time per tuning instead of the
    receiver's setting; every_s: sweep it at most this often (a slow survey shouldn't hold up the other bands);
    chan: channel spacing in MHz, so neighbouring signals are told apart (FM 0.2, NOAA 0.025...)."""
    BANDS[key] = dict(label=label, short=short or label, f_lo=float(f_lo), f_hi=float(f_hi), step=float(step),
                      regions=regions or {}, about=about, known=known or [], color=color, auto=bool(auto),
                      group=group or "Other", region=region, dwell_ms=dwell_ms, every_s=every_s, chan=chan)
    if table: BANDS[key]["table"] = table
    BANDS[key]["freq"] = np.arange(BANDS[key]["f_lo"], BANDS[key]["f_hi"] + step / 2, step)
    if key not in BAND_ORDER: BAND_ORDER.append(key)
    return BANDS[key]


add_band("wifi", "Wi-Fi 2.4 GHz", 2398.0, 2486.0, short="2.4 GHz", table="sweeps", color="#2563eb", group="Wi-Fi and Bluetooth")
add_band("wifi5", "Wi-Fi 5 GHz", 5150.0, 5895.0, short="5 GHz", color="#0d9488", group="Wi-Fi and Bluetooth",
         regions={CH5_CODE(c): (f"5 GHz ch {c}", CH5_FC[c] - 8, CH5_FC[c] + 8) for c in CH5})
add_band("dect", "DECT cordless phones", 1876.0, 1934.0, short="DECT", color="#9333ea", group="Phones and cellular",
         regions={101: ("EU DECT", 1881, 1899), 102: ("US DECT 6.0", 1921, 1929)})
add_band("n41", "Cellular band 41 (2.5 GHz LTE/5G)", 2496.0, 2696.0, short="n41", color="#0369a1", group="Phones and cellular",
         regions={141: ("Cell n41", 2500, 2690)})
# Sub-GHz and L-band: for I/Q receivers (RTL-SDR and the like). Finer grids: these signals are kHz wide, not MHz.
add_band("ism433", "433 MHz ISM (sensors, remotes)", 433.05, 434.79, short="433", step=0.005, color="#ea580c", group="Sensors, remotes and meters",
         regions={4433: ("433 ISM", 433.05, 434.79)},
         about="Weather stations, tyre-pressure sensors, doorbells, garage and car remotes: short OOK/FSK bursts.",
         known=[(433.87, 433.97, "433.92 MHz device (OOK/FSK remote or sensor)", "the most common 433 MHz frequency")])
add_band("ism868", "868 MHz ISM (EU: LoRa, Z-Wave, sensors)", 863.0, 870.0, short="868", step=0.0125, color="#ca8a04",
         group="Sensors, remotes and meters", region="EU",
         regions={4868: ("868 ISM", 863.0, 870.0)},
         about="EU short-range devices: LoRaWAN (868.1/868.3/868.5), Z-Wave EU (868.42), alarm and smart-meter sensors.",
         known=[(868.0, 868.6, "LoRaWAN EU uplink channels", "868.1, 868.3 and 868.5 MHz, 125 kHz chirps"),
                (868.37, 868.47, "Z-Wave (EU)", "868.42 MHz")])
add_band("ism915", "915 MHz ISM (US: meters, LoRa, Z-Wave, HaLow)", 902.0, 928.0, short="915", step=0.025, color="#65a30d",
         group="Sensors, remotes and meters", region="US",
         regions={4915: ("915 ISM", 902.0, 928.0)},
         about="US 902-928 MHz: utility meters (Itron ERT broadcasts 910-920 MHz; mesh smart-meter networks hop across the "
               "band), LoRaWAN and Meshtastic, Z-Wave (908.42/916), Wi-Fi HaLow (802.11ah, 1-16 MHz OFDM channels), "
               "wireless sensors and doorbells.",
         known=[(908.37, 908.47, "Z-Wave (US)", "908.42 MHz"), (916.0, 916.1, "Z-Wave (US, 100k)", "916 MHz"),
                (902.3, 914.9, "LoRaWAN US uplink channels", "125 kHz chirps every 200 kHz")])
add_band("adsb", "1090 MHz ADS-B (aircraft)", 1086.0, 1094.0, short="1090", step=0.01, color="#475569", group="Aviation",
         regions={5090: ("ADS-B 1090", 1088.0, 1092.0)},
         about="Aircraft transponders (Mode S / ADS-B): 1 Mbit/s pulse bursts on 1090 MHz.",
         known=[(1089.0, 1091.0, "Aircraft transponder (ADS-B / Mode S)", "1090 MHz pulse bursts")])


# ---- the wider catalogue: bands an RTL-SDR (24-1766 MHz) or similar I/Q receiver can sweep. All opt-in (auto=False):
# every band adds tunings to a receiver's cycle, so you choose them in the hardware panel. US allocations unless the
# region says otherwise. Codes 6000+ are their metrics regions.
def _ch(f0, df, chans, label, w=0.0125):
    """known-signal entries for a list of channel numbers: f0 + df * (n - chans[0])."""
    return [(f0 + df * i - w / 2, f0 + df * i + w / 2, label.format(n=n), "") for i, n in enumerate(chans)]


SURVEY = dict(group="Survey", auto=False)
add_band("survey", "Whole-range survey (everything the receiver tunes)", 24.0, 1766.0, chan=0.2, short="Survey", step=0.1,
         color="#64748b", regions={6000: ("Survey", 24.0, 1766.0)}, dwell_ms=15, every_s=600, **SURVEY,
         about="A coarse pass over the receiver's whole tuning range every 10 minutes, like rtl_power: shows where "
               "anything is transmitting, so you know which bands to follow. 100 kHz resolution; about 1.5 minutes per pass on an RTL-SDR.",
         known=[(87.5, 108.0, "FM broadcast", ""), (118.0, 137.0, "Airband", ""), (137.0, 138.0, "Weather satellites", ""),
                (144.0, 148.0, "2 m amateur", ""), (156.0, 162.1, "Marine VHF / AIS", ""), (162.4, 162.55, "NOAA Weather Radio", ""),
                (174.0, 216.0, "VHF TV", ""), (400.0, 406.0, "Radiosondes", ""), (420.0, 450.0, "70 cm amateur", ""),
                (450.0, 470.0, "UHF business / public safety", ""), (470.0, 608.0, "UHF TV", ""), (617.0, 652.0, "600 MHz LTE/5G downlink", ""),
                (728.0, 768.0, "700 MHz LTE downlink", ""), (851.0, 869.0, "800 MHz trunked radio", ""), (869.0, 894.0, "850 MHz cellular downlink", ""),
                (902.0, 928.0, "915 MHz ISM", ""), (929.0, 932.0, "Pagers", ""), (1090.0, 1090.0, "ADS-B", ""),
                (1525.0, 1559.0, "Inmarsat", ""), (1616.0, 1626.5, "Iridium", "")])

G = "Sensors, remotes and meters"
add_band("ism315", "315 MHz (US: car remotes, tyre sensors, garage doors)", 310.0, 320.0, short="315", step=0.005, color="#f97316",
         group=G, region="US", auto=False, regions={6315: ("315 MHz", 314.5, 315.5), 6310: ("310 MHz", 309.8, 310.2)},
         about="US car key fobs, tyre-pressure sensors (TPMS), garage door openers (310/315 MHz) and some alarm sensors: "
               "short OOK/FSK bursts. rtl_433 listens here.",
         known=[(314.85, 315.15, "315 MHz device (key fob, TPMS, remote)", "the US car-remote frequency"),
                (309.9, 310.1, "310 MHz garage remote", ""), (318.0, 318.05, "318 MHz alarm sensor", "")])
add_band("sec345", "345 MHz (US alarm sensors: Honeywell, 2GIG)", 344.0, 346.0, short="345", step=0.005, color="#fb923c",
         group=G, region="US", auto=False, regions={6345: ("345 MHz", 344.5, 345.5)},
         about="Wireless security sensors (Honeywell 5800, 2GIG, Resideo): door/window, motion, smoke. rtl_433 decodes them.",
         known=[(344.85, 345.15, "Security sensor (Honeywell 5800 / 2GIG)", "345 MHz")])

G = "Aviation"
add_band("airband", "Airband voice and ACARS (118-137 MHz)", 118.0, 137.0, chan=0.025, short="Air", step=0.0125, color="#334155",
         group=G, auto=False, regions={6118: ("Airband", 118.0, 137.0)},
         about="Aircraft and control towers: AM voice on 8.33/25 kHz channels, ACARS datalink bursts. 121.5 MHz is the emergency frequency.",
         known=[(121.49, 121.51, "121.5 MHz emergency (guard)", "aviation distress frequency"),
                (129.12, 129.13, "ACARS datalink", "129.125 MHz"), (130.02, 130.03, "ACARS datalink", "130.025 MHz"),
                (130.445, 130.455, "ACARS datalink", "130.450 MHz"), (131.12, 131.13, "ACARS datalink", "131.125 MHz"),
                (131.545, 131.555, "ACARS datalink", "131.550 MHz"),
                (118.0, 137.0, "Aircraft / tower voice {f:.3f} MHz (AM)", "")])

G = "Maritime and weather"
add_band("marine", "Marine VHF and AIS (156-162 MHz)", 156.0, 162.1, chan=0.025, short="Marine", step=0.0125, color="#0e7490",
         group=G, auto=False, regions={6156: ("Marine VHF", 156.0, 157.5), 6161: ("AIS", 161.95, 162.05)},
         about="Ships and coast stations: FM voice (channel 16 = 156.8 MHz distress), DSC (channel 70) and AIS position "
               "reports (161.975/162.025 MHz, GMSK bursts). In the US, railroads also use 160.1-161.6 MHz.",
         known=[(156.79, 156.81, "Marine channel 16 (distress and calling)", ""), (156.52, 156.53, "Marine DSC (channel 70)", ""),
                (161.965, 161.985, "AIS (ship position reports)", "channel 87B"), (162.015, 162.035, "AIS (ship position reports)", "channel 88B"),
                (160.11, 161.565, "Railroad radio (US AAR channels)", ""), (156.0, 162.1, "Marine VHF voice {f:.3f} MHz", "")])
add_band("noaawx", "NOAA Weather Radio (162.40-162.55 MHz)", 162.39, 162.56, chan=0.025, short="WX", step=0.0025, color="#0284c7",
         group=G, region="US", auto=False, regions={6162: ("NOAA WX", 162.39, 162.56)},
         about="Continuous National Weather Service broadcasts and alerts (SAME) on seven channels.",
         known=[(f - 0.004, f + 0.004, f"NOAA Weather Radio WX{i + 1}", f"{f:.3f} MHz")
                for i, f in enumerate((162.550, 162.400, 162.475, 162.425, 162.450, 162.500, 162.525))])
add_band("lightning", "Lightning (storm static at 53 MHz)", 52.2, 53.8, short="Lightning", step=0.0125, color="#facc15",
         group=G, auto=False, every_s=120, regions={6052: ("53 MHz static", 52.2, 53.8)},
         about="Lightning crackles on every radio frequency at once, strongest at the low ones. The dongle stays here for a few "
               "seconds every 2 minutes, and more often once it hears a flash, to notice a storm within roughly line of sight. It "
               "can't tell how far away or in which direction, and misses flashes while it sweeps other bands. Low VHF is a "
               "compromise: strong crashes, and quieter in a house than shortwave.")
add_band("wxsat", "Weather satellites (137-138 MHz)", 137.0, 138.0, short="137", step=0.005, color="#7c3aed",
         group=G, auto=False, regions={6137: ("137 MHz sats", 137.0, 138.0)},
         about="Polar-orbiting weather satellites: Russia's Meteor-M LRPT images (137.1/137.9 MHz), and Orbcomm data "
               "(137-138 MHz). NOAA's APT satellites were retired in 2025. Passes last ~15 minutes, a few times a day.",
         known=[(137.08, 137.12, "Meteor-M LRPT pass (137.1 MHz)", "QPSK image downlink"),
                (137.88, 137.92, "Meteor-M LRPT pass (137.9 MHz)", "QPSK image downlink"),
                (137.0, 138.0, "Satellite downlink {f:.3f} MHz (Orbcomm / Meteor)", "")])
add_band("sonde", "Radiosondes (400-406 MHz weather balloons)", 400.0, 406.0, chan=0.01, short="Sonde", step=0.005, color="#a855f7",
         group=G, auto=False, regions={6400: ("Radiosondes", 400.0, 406.0)},
         about="Weather balloons launched twice a day (00 and 12 UTC) by weather services; they transmit position and "
               "readings for ~2 hours as they rise and drift. The scanner decodes Vaisala RS41 sondes.",
         known=[(400.0, 406.0, "Radiosonde (weather balloon) {f:.3f} MHz", "")])

G = "Amateur and personal radio"
add_band("cb", "CB radio (27 MHz)", 26.96, 27.41, chan=0.01, short="CB", step=0.005, color="#b45309",
         group=G, auto=False, regions={6027: ("CB 27 MHz", 26.96, 27.41)},
         about="Citizens band: 40 AM/SSB channels, 10 kHz apart. Channel 9 (27.065) is for emergencies, 19 (27.185) for highway traffic.",
         known=[(27.06, 27.07, "CB channel 9 (emergency)", ""), (27.18, 27.19, "CB channel 19 (highway)", ""),
                (26.96, 27.41, "CB radio {f:.3f} MHz", "")])
add_band("ham2m", "2 m amateur band (144-148 MHz)", 144.0, 148.0, chan=0.015, short="2 m", step=0.005, color="#16a34a",
         group=G, region="US", auto=False, regions={6144: ("2 m", 144.0, 148.0)},
         about="Amateur radio: FM voice repeaters (outputs 145.1-145.5 and 146.6-147.4 MHz), simplex (146.52), APRS "
               "position packets (144.39 MHz in North America), SSB and CW at the bottom.",
         known=[(144.385, 144.395, "APRS (144.39 MHz packet radio)", "1200 baud AFSK bursts"),
                (146.515, 146.525, "2 m national simplex (146.52)", ""),
                (144.0, 148.0, "Amateur radio {f:.3f} MHz", "")])
add_band("ham70", "70 cm amateur band (420-450 MHz)", 420.0, 450.0, chan=0.025, short="70 cm", step=0.0125, color="#15803d",
         group=G, region="US", auto=False, regions={6420: ("70 cm", 420.0, 450.0)},
         about="Amateur radio: FM and digital (DMR, D-STAR, Fusion) repeaters, satellites (435-438), ATV. US 433 MHz "
               "consumer devices sit inside it.",
         known=[(433.87, 433.97, "433.92 MHz device (remote or sensor)", ""), (446.0, 446.0125, "70 cm national simplex (446.0)", ""),
                (435.0, 438.0, "Amateur satellite downlink {f:.3f} MHz", ""), (420.0, 450.0, "Amateur radio {f:.3f} MHz", "")])
add_band("frs", "FRS/GMRS walkie-talkies (462-467 MHz)", 462.5, 467.75, chan=0.025, short="FRS", step=0.00625, color="#ca8a04",
         group=G, region="US", auto=False, regions={6462: ("FRS/GMRS 462", 462.5, 462.75), 6467: ("FRS/GMRS 467", 467.5, 467.75)},
         about="Family Radio Service and GMRS handhelds and repeaters: narrow FM, channels 1-22.",
         known=_ch(462.5625, 0.025, range(1, 8), "FRS/GMRS channel {n}") + _ch(467.5625, 0.025, range(8, 15), "FRS channel {n}")
               + _ch(462.55, 0.025, range(15, 23), "FRS/GMRS channel {n}") + [(462.5, 467.75, "UHF radio {f:.4f} MHz", "")])
add_band("murs", "MURS and VHF business (151-155 MHz)", 151.8, 154.7, chan=0.0125, short="MURS", step=0.00625, color="#a16207",
         group=G, region="US", auto=False, regions={6151: ("MURS/VHF biz", 151.8, 154.7)},
         about="MURS (licence-free handhelds and driveway alarms: 151.82, 151.88, 151.94, 154.57, 154.60 MHz) and VHF "
               "business radio.",
         known=[(f - 0.006, f + 0.006, f"MURS channel {i + 1}", "") for i, f in enumerate((151.82, 151.88, 151.94, 154.57, 154.60))]
               + [(151.8, 154.7, "VHF radio {f:.4f} MHz", "")])
add_band("pmr446", "PMR446 walkie-talkies (EU, 446 MHz)", 446.0, 446.2, chan=0.0125, short="PMR", step=0.00625, color="#d97706",
         group=G, region="EU", auto=False, regions={6446: ("PMR446", 446.0, 446.2)},
         about="Licence-free EU handhelds: 16 analogue channels 12.5 kHz apart, plus digital (dPMR/DMR tier 1).",
         known=_ch(446.00625, 0.0125, range(1, 17), "PMR446 channel {n}"))

G = "Broadcast"
add_band("fm", "FM broadcast (88-108 MHz)", 87.5, 108.0, chan=0.2, short="FM", step=0.025, color="#db2777",
         group=G, auto=False, regions={6088: ("FM", 87.5, 108.0)},
         about="FM radio stations, 200 kHz wide. Strong local stations also show up as images elsewhere if the gain is too high.",
         known=[(87.5, 108.0, "FM station {f:.1f} MHz", "")])
add_band("tvvhf", "VHF TV (US channels 7-13, 174-216 MHz)", 174.0, 216.0, chan=6.0, short="VHF TV", step=0.05, color="#be185d",
         group=G, region="US", auto=False, regions={6174: ("VHF TV", 174.0, 216.0)},
         about="Digital TV (ATSC 1.0/3.0): 6 MHz channels with a pilot carrier 0.31 MHz above the bottom edge.",
         known=[(174.0, 216.0, "Digital TV channel {tvch}", "6 MHz ATSC channel")])
add_band("tvuhf", "UHF TV (US channels 14-36, 470-608 MHz)", 470.0, 608.0, chan=6.0, short="UHF TV", step=0.1, color="#9d174d",
         group=G, region="US", auto=False, regions={6470: ("UHF TV", 470.0, 608.0)},
         about="Digital TV (ATSC 1.0/3.0) channels 14-36, 6 MHz each. Wireless microphones use the gaps.",
         known=[(470.0, 608.0, "Digital TV channel {tvch}", "6 MHz ATSC channel")])
add_band("dab", "DAB digital radio (EU, Band III)", 174.0, 240.0, chan=1.712, short="DAB", step=0.05, color="#831843",
         group=G, region="EU", auto=False, regions={6175: ("DAB", 174.0, 240.0)},
         about="Digital Audio Broadcasting: 1.5 MHz OFDM blocks (5A-13F).",
         known=[(174.0, 240.0, "DAB multiplex {f:.3f} MHz", "1.5 MHz OFDM")])

G = "Phones and cellular"
add_band("pager", "Pagers (929-932 MHz)", 929.0, 932.0, chan=0.025, short="Pager", step=0.0125, color="#4338ca",
         group=G, region="US", auto=False, regions={6929: ("Pagers", 929.0, 932.0)},
         about="Paging transmitters (POCSAG and FLEX): still used by hospitals, fire departments and utilities. Strong, "
               "regular FSK bursts. The scanner names the system and speed, never the messages.", known=[(929.0, 932.0, "Pager transmitter {f:.4f} MHz (POCSAG/FLEX)", "")])
add_band("lte700", "700 MHz LTE downlinks (728-768 MHz)", 728.0, 768.0, short="LTE 700", step=0.1, color="#1e40af",
         group=G, region="US", auto=False, regions={6729: ("B12/17 DL", 729.0, 746.0), 6746: ("B13 DL", 746.0, 756.0), 6758: ("B14 FirstNet DL", 758.0, 768.0)},
         about="Cell towers' downlinks: band 12/17 (T-Mobile, AT&T, 729-746), band 13 (Verizon, 746-756), band 14 "
               "(FirstNet public safety, 758-768). Always on, flat-topped OFDM.",
         known=[(729.0, 746.0, "LTE band 12/17 downlink", ""), (746.0, 756.0, "LTE band 13 downlink (Verizon)", ""),
                (758.0, 768.0, "LTE band 14 downlink (FirstNet)", "")])
add_band("cell850", "850 MHz cellular downlinks (869-894 MHz)", 869.0, 894.0, short="LTE 850", step=0.1, color="#1d4ed8",
         group=G, region="US", auto=False, regions={6869: ("B5 DL", 869.0, 894.0)},
         about="Band 5/n5 downlinks (AT&T, Verizon): LTE and 5G OFDM carriers, always on.",
         known=[(869.0, 894.0, "Cellular band 5 downlink", "")])
add_band("ps800", "800 MHz public safety / trunked radio (851-869 MHz)", 851.0, 869.0, chan=0.025, short="800 PS", step=0.0125, color="#7f1d1d",
         group=G, region="US", auto=False, regions={6851: ("800 trunked", 851.0, 869.0)},
         about="Trunked radio systems (P25, DMR, NXDN): police, fire, utilities. A trunked system has one or more "
               "control channels that transmit continuously; voice channels come and go.",
         known=[(851.0, 869.0, "Trunked radio {f:.4f} MHz", "")])
add_band("uhfps", "UHF business and public safety (450-470 MHz)", 450.0, 470.0, chan=0.0125, short="UHF biz", step=0.00625, color="#991b1b",
         group=G, region="US", auto=False, regions={6450: ("UHF 450-470", 450.0, 470.0)},
         about="Business, utility, school-bus and public-safety two-way radio: narrow FM and digital (DMR, P25).",
         known=[(462.5, 467.75, "FRS/GMRS {f:.4f} MHz", ""), (450.0, 470.0, "UHF two-way radio {f:.4f} MHz", "")])

G = "Satellites and navigation"
add_band("gpsl1", "GPS L1 / Galileo E1 (1575.42 MHz)", 1573.4, 1577.4, short="GPS", step=0.01, color="#0f766e",
         group=G, auto=False, regions={6575: ("GPS L1", 1574.4, 1576.4)},
         about="Navigation satellites. Their signal is below the noise floor by design: you only see it with an active "
               "GPS antenna (powered through the bias tee), and then as a ~2 MHz hump. A strong narrow carrier here "
               "is a jammer.",
         known=[(1574.4, 1576.4, "GPS / Galileo signal (with an active antenna)", "")])
add_band("inmarsat", "Inmarsat downlinks (1525-1559 MHz)", 1525.0, 1559.0, short="Inmarsat", step=0.01, color="#115e59",
         group=G, auto=False, regions={6525: ("Inmarsat", 1525.0, 1559.0)},
         about="Geostationary Inmarsat satellites: STD-C/EGC safety messages (~1537-1545 MHz), aero ACARS, voice. "
               "Needs a sky view toward the south; steady narrow carriers.",
         known=[(1525.0, 1559.0, "Inmarsat carrier {f:.3f} MHz", "")])
add_band("iridium", "Iridium (1616-1626.5 MHz)", 1616.0, 1626.5, short="Iridium", step=0.01, color="#134e4a",
         group=G, auto=False, regions={6616: ("Iridium", 1616.0, 1626.5)},
         about="Low-orbit Iridium satellites and phones: short TDMA bursts every 90 ms, ring alerts near 1626.3 MHz.",
         known=[(1626.0, 1626.5, "Iridium ring alert / simplex channel", ""), (1616.0, 1626.5, "Iridium burst {f:.3f} MHz", "")])


# ---- HF (below 30 MHz): needs an HF-capable receiver (an RTL-SDR Blog V4, or a dongle with an upconverter) and an HF
# antenna (long wire or active loop). Shown only for receivers that tune it.
G = "HF (shortwave and below)"
FT8 = {"160": 1.840, "80": 3.573, "60": 5.357, "40": 7.074, "30": 10.136, "20": 14.074, "17": 18.100, "15": 21.074, "12": 24.915, "10": 28.074}
WSPR = {"160": 1.8366, "80": 3.5686, "40": 7.0386, "30": 10.1387, "20": 14.0956, "17": 18.1046, "15": 21.0946, "12": 24.9246, "10": 28.1246}
add_band("hfsurvey", "HF survey (0.5-30 MHz)", 0.5, 30.0, chan=0.01, short="HF survey", step=0.01, color="#57534e", group=G, auto=False,
         dwell_ms=40, every_s=300, regions={6900: ("HF", 0.5, 30.0)},
         about="All of HF every 5 minutes: broadcast stations, time signals, amateur bands, and the noise your house makes "
               "(chargers, LED lights, solar inverters, VDSL). Interference shows as raised floor or evenly spaced combs.",
         known=[(0.52, 1.71, "AM station {khz:.0f} kHz", "")] + [(f - 0.002, f + 0.002, f"WWV/WWVH time signal {f:g} MHz", "")
                for f in (2.5, 5.0, 10.0, 15.0, 20.0, 25.0)] + [(0.517, 0.519, "NAVTEX (518 kHz)", "")])
add_band("mw", "AM broadcast (530-1700 kHz)", 0.52, 1.71, chan=0.009, short="AM", step=0.002, color="#78716c", group=G, auto=False,
         regions={6901: ("AM broadcast", 0.52, 1.71)},
         about="Medium-wave AM stations, 10 kHz apart in the Americas (9 kHz elsewhere). Stronger at night, when distant stations come in.",
         known=[(0.52, 1.71, "AM station {khz:.0f} kHz", "")])
add_band("navtex", "NAVTEX (518 kHz)", 0.51, 0.53, chan=0.002, short="NAVTEX", step=0.0005, color="#44403c", group=G, auto=False,
         regions={6902: ("NAVTEX", 0.51, 0.53)}, about="Coast-station marine safety broadcasts (FSK, 100 baud) on 518 kHz.",
         known=[(0.5175, 0.5185, "NAVTEX coast station (518 kHz)", "")])
for _f in (5.0, 10.0, 15.0):
    add_band(f"wwv{_f:g}", f"WWV/WWVH time signal {_f:g} MHz", _f - 0.01, _f + 0.01, chan=0.002, short=f"WWV {_f:g}", step=0.0005,
             color="#0c4a6e", group=G, auto=False, regions={6910 + int(_f): (f"WWV {_f:g}", _f - 0.01, _f + 0.01)},
             about="NIST's time and frequency stations (Colorado, Hawaii): an AM carrier with ticks and voice time, always on. "
                   "A good check that the HF antenna works; which of 5/10/15 MHz is strongest depends on the time of day.",
             known=[(_f - 0.002, _f + 0.002, f"WWV/WWVH {_f:g} MHz", "")])
for _k, (_lo, _hi) in dict(sw49=(5.9, 6.2), sw41=(7.2, 7.45), sw31=(9.4, 9.9), sw25=(11.6, 12.1), sw22=(13.57, 13.87),
                           sw19=(15.1, 15.8), sw16=(17.48, 17.9), sw13=(21.45, 21.85)).items():
    add_band(_k, f"Shortwave broadcast {_k[2:]} m", _lo, _hi, chan=0.005, short=f"SW {_k[2:]} m", step=0.0025, color="#a8a29e", group=G,
             auto=False, regions={6920 + int(_k[2:]): (f"SW {_k[2:]} m", _lo, _hi)},
             about="International shortwave broadcasters (AM, 5 kHz channels). Which bands are open depends on time of day and season.",
             known=[(_lo, _hi, "Shortwave broadcast {khz:.0f} kHz", "")])
for _m, (_lo, _hi) in {"160": (1.8, 2.0), "80": (3.5, 4.0), "60": (5.33, 5.41), "40": (7.0, 7.3), "30": (10.1, 10.15),
                       "20": (14.0, 14.35), "17": (18.068, 18.168), "15": (21.0, 21.45), "12": (24.89, 24.99), "10": (28.0, 29.7)}.items():
    kn = ([(FT8[_m] - 0.0005, FT8[_m] + 0.0035, f"FT8 digital ({FT8[_m]:g} MHz)", "")] if _m in FT8 else []) + \
         ([(WSPR[_m] - 0.0002, WSPR[_m] + 0.0004, "WSPR beacons", "")] if _m in WSPR else []) + [(_lo, _hi, f"Amateur {_m} m signal {{khz:.1f}} kHz", "")]
    add_band(f"ham{_m}m", f"{_m} m amateur band", _lo, _hi, chan=0.003, short=f"{_m} m", step=0.001 if _hi - _lo <= 2 else 0.0025, color="#16a34a",
             group=G, region="US", auto=False, regions={6950 + int(_m): (f"{_m} m", _lo, _hi)},
             about="Amateur HF: SSB voice (LSB below 10 MHz, USB above), CW at the bottom, digital modes (FT8, WSPR) on fixed frequencies.",
             known=kn)
add_band("ism1356", "13.56 MHz ISM (RFID/NFC, wireless chargers)", 13.553, 13.567, chan=0.002, short="13.56", step=0.0005, color="#713f12",
         group=G, auto=False, regions={6913: ("13.56 MHz", 13.553, 13.567)},
         about="RFID and NFC readers, wireless chargers. Near-field: you'll only see ones close to the antenna.",
         known=[(13.553, 13.567, "13.56 MHz device (RFID/NFC reader, charger)", "")])

# ---- receivers ----
# The built-in two keep the ids and meta keys they had before plugins. Everything else comes from meta["rx_caps"].
RECEIVERS = {
    "sdr24": dict(name="ESP32 SDR", chip="ESP32", bw_max=67, xtal=40.0, rx=[(1850, 2850)],
                  rates={0: 80e6, 1: 40e6, 6: 16e6}, meta="sdr", cfg="sdr_cfg", driver="esp_sdr", profile="esp32", spectrum="onboard"),
    "sdr5":  dict(name="ESP32-C5 SDR", chip="ESP32-C5", bw_max=48, xtal=48.0, rx=[(2200, 2650), (5150, 5900)],
                  rates={0: 80e6, 1: 40e6, 2: 20e6, 3: 10e6, 4: 8e6, 5: 4e6}, meta="sdr5", cfg="sdr5_cfg", driver="esp_sdr",
                  profile="esp32c5", spectrum="onboard", features=["wifi_survey", "capsniff", "z154_survey"]),
}
BUILTIN_RX = set(RECEIVERS)
DEFAULT_ASSIGN = {"wifi": "sdr24", "dect": "sdr24", "n41": "sdr24", "wifi5": "sdr5"}


def meta_keys(dev):
    """(status key, settings key) in the meta table for a receiver id."""
    R = RECEIVERS.get(dev) or {}
    return R.get("meta") or f"rx:{dev}", R.get("cfg") or f"rx_cfg:{dev}"


def receiver_entry(dev, caps, name, driver, profile=""):
    """A RECEIVERS entry from a plugin's Caps (or its JSON)."""
    c = caps if isinstance(caps, dict) else caps.to_json()
    st, cf = meta_keys(dev) if dev in BUILTIN_RX else (f"rx:{dev}", f"rx_cfg:{dev}")
    return dict(name=name, chip=c.get("chip") or name, bw_max=c["bw_max"], xtal=c.get("xtal") or 0.0,
                rx=[tuple(r) for r in c["ranges"]], rates={(int(k) if str(k).lstrip("-").isdigit() else k): v for k, v in c["rates"].items()},
                meta=st, cfg=cf, driver=driver, profile=profile, spectrum=c.get("spectrum", "host"),
                features=list(c.get("features") or []))


# ---- custom ranges: bands the user defines (web page "Bands" dialog, MCP add_scan_range), kept in meta custom_bands ----
CUSTOM = set()
_CUSTOM_RAW = {"v": None}
NICE_STEPS = (0.001, 0.0025, 0.005, 0.00625, 0.01, 0.0125, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0)


def custom_step(lo, hi):
    """A resolution for a custom range: the finest common channel step giving at most ~2000 bins."""
    w = float(hi) - float(lo)
    return next((s for s in NICE_STEPS if w / s <= 2000), NICE_STEPS[-1])


def load_custom(meta):
    """Define the user's custom ranges from meta (no-op when meta has no custom_bands key, or nothing changed)."""
    raw = meta.get("custom_bands") if meta else None
    if raw is None or raw == _CUSTOM_RAW["v"]: return
    _CUSTOM_RAW["v"] = raw
    try: rows = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError: rows = []
    keep = set()
    for r in rows or []:
        try:
            k = str(r["key"]); lo, hi = float(r["lo"]), float(r["hi"])
            add_band(k, str(r["label"])[:60], lo, hi, short=str(r.get("short") or r["label"])[:14], step=float(r.get("step") or custom_step(lo, hi)),
                     regions={8000 + int(r["id"]): (str(r["label"])[:24], lo, hi)}, group=str(r.get("group") or "Custom")[:40], auto=False,
                     about=str(r.get("about") or f"Your custom range, {lo:g}-{hi:g} MHz.")[:200], color=r.get("color") or "#0f766e", chan=r.get("chan"))
            keep.add(k)
        except (KeyError, TypeError, ValueError):
            continue
    for k in CUSTOM - keep:                                # deleted ranges
        BANDS.pop(k, None)
        if k in BAND_ORDER: BAND_ORDER.remove(k)
    CUSTOM.clear(); CUSTOM.update(keep)


def load_receivers(meta):
    """Refresh RECEIVERS from meta["rx_caps"] ({id: entry}) written by the supervisor, and the user's custom ranges
    from meta["custom_bands"]. Returns RECEIVERS."""
    load_custom(meta)
    try: extra = json.loads((meta or {}).get("rx_caps") or "{}")
    except Exception: extra = {}
    for k in [k for k in RECEIVERS if k not in BUILTIN_RX and k not in extra]: RECEIVERS.pop(k)
    for dev, e in extra.items():
        e = dict(e); e["rx"] = [tuple(r) for r in e.get("rx", [])]
        e["rates"] = {(int(k) if str(k).lstrip("-").isdigit() else k): v for k, v in (e.get("rates") or {}).items()}
        RECEIVERS[dev] = dict(RECEIVERS.get(dev, {}), **e)
    return RECEIVERS


def support(dev, band):
    """'yes' if the receiver hears the whole band, 'partial' if only part of it, 'no' otherwise."""
    R, B = RECEIVERS[dev], BANDS[band]
    cov = sum(max(0.0, min(hi, B["f_hi"]) - max(lo, B["f_lo"])) for lo, hi in R["rx"])
    frac = cov / (B["f_hi"] - B["f_lo"])
    return "yes" if frac >= 0.98 else "partial" if frac >= 0.3 else "no"


def support_note(dev, band):
    s = support(dev, band); R, B = RECEIVERS[dev], BANDS[band]
    if s == "yes": return ""
    if s == "no": return f"the {R['chip']} can't receive {B['f_lo']:g}–{B['f_hi']:g} MHz"
    parts = [f"{max(lo, B['f_lo']):.0f}–{min(hi, B['f_hi']):.0f}" for lo, hi in R["rx"] if min(hi, B["f_hi"]) > max(lo, B["f_lo"])]
    return f"the {R['chip']} only receives {', '.join(parts)} MHz of this band"


def read_assign(meta):
    """meta: dict of the meta table (or None). Returns {band: device or None}."""
    try: a = json.loads((meta or {}).get("band_assign") or "null")
    except Exception: a = None
    a = dict(DEFAULT_ASSIGN, **(a or {}))
    out = {b: (d if d in RECEIVERS and support(d, b) != "no" else None) for b, d in a.items() if b in BANDS}
    for b in BANDS: out.setdefault(b, None)
    return out


def _caps_of(dev):
    from receivers.base import Caps
    R = RECEIVERS[dev]
    return Caps(ranges=R["rx"], rates=R["rates"], bw_max=R["bw_max"], xtal=R.get("xtal") or 0.0, chip=R.get("chip", ""))


def plan(dev, band):
    """How `dev` sweeps `band`: LOs (MHz), analog bandwidth, and how the tunings are joined. The plugin's own plan for
    receivers with hand-tuned sweeps (ESP-SDR); a generic one otherwise."""
    R = RECEIVERS[dev]
    if R.get("driver") == "esp_sdr":
        from receivers.esp_sdr import esp_plan
        return esp_plan(R.get("profile"), band, BANDS[band], _caps_of(dev))
    from receivers.base import generic_plan
    return generic_plan(_caps_of(dev), BANDS[band])


def covering(lo, hi):
    """Receivers that can tune all of lo..hi."""
    return [d for d, R in RECEIVERS.items() if any(a <= lo and hi <= b for a, b in R["rx"])]


def focus_owner(lo, hi, meta=None):
    """Which receiver runs a focus range: below 3 GHz the original ESP32 if it can (on-chip FFT, wide), above it the C5;
    otherwise any switched-on receiver that covers it, on-chip FFT first."""
    try: en = json.loads((meta or {}).get("rx_enabled") or "{}")
    except Exception: en = {}
    pref = ["sdr24", "sdr5"] if hi < 3000 else ["sdr5", "sdr24"]
    ok = [d for d in covering(lo, hi) if en.get(d, True) is not False]
    ok.sort(key=lambda d: (pref.index(d) if d in pref else 9, RECEIVERS[d].get("spectrum") != "onboard", d))
    return ok[0] if ok else None


def bands_meta():
    """The 'bands' entry written to meta for the web page / touchscreen."""
    out = {}
    for k in BAND_ORDER:
        b = BANDS[k]
        out[k] = dict(label=b["label"], short=b["short"], f_lo=b["f_lo"], step=b["step"], n=len(b["freq"]),
                      f_hi=b["f_hi"], about=b.get("about", ""), color=b.get("color"), group=b.get("group"),
                      region=b.get("region"), auto=b.get("auto", True), every_s=b.get("every_s"), custom=k in CUSTOM)
        if b.get("regions"):
            out[k]["regions"] = {str(c): [r[0], r[1], r[2]] for c, r in b["regions"].items()}
        if b.get("known"): out[k]["known"] = b["known"]
    out["wifi5"]["channels"] = {str(c): CH5_FC[c] for c in CH5}
    out["wifi5"]["dfs"] = sorted(DFS5)
    out["wifi5"]["unii"] = UNII
    return out
