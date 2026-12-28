"""What to expect on a frequency, whichever band it is being looked at through.

A band's own `known` list comes first, then the agencies' channels picked on the Police & Fire page, then every other
band's list and the services below. So a custom range or a focus range over 460-463 MHz still knows about FRS, and a
signal at 869.5 MHz in the EU's 868 MHz band is named as the US cell carrier it is when the scanner is in the US.
"""
import bands as BD

# (lo, hi, label, note, region) for services that no band of their own covers, or that show up inside someone else's
SERVICES = [
    (617.0, 652.0, "600 MHz LTE/5G downlink (band 71)", "T-Mobile", "US"),
    (869.0, 894.0, "Cellular band 5 downlink", "a cell tower: LTE or 5G, always on", "US"),
    (1850.0, 1915.0, "Phone transmitting (PCS band 2/25 uplink)", "phones send to towers here in the US, where Europe has DECT", "US"),
    (1930.0, 1995.0, "PCS cell tower downlink (band 2/25)", "", "US"),
    (935.0, 940.0, "900 MHz LTE downlink (band 8 / 106)", "utilities' private LTE", "US"),
    (929.0, 932.0, "Pager transmitter {f:.4f} MHz (POCSAG/FLEX)", "", "US"),
    (470.0, 512.0, "UHF T-band two-way radio {f:.4f} MHz", "public safety and business in some US cities", "US"),
    (151.0, 156.0, "VHF two-way radio {f:.4f} MHz", "public safety and business", "US"),
    (156.0, 162.0, "Marine or land VHF radio {f:.4f} MHz", "", None),
    (450.0, 470.0, "UHF two-way radio {f:.4f} MHz", "public safety and business", "US"),
    (310.0, 320.0, "Remote or sensor at {f:.3f} MHz?", "car keys, garage doors and tyre sensors use 310-320 MHz in the US", "US"),
    (344.0, 346.0, "Alarm sensor at {f:.3f} MHz?", "", "US"),
    (433.05, 434.79, "Remote or sensor at {f:.3f} MHz?", "", None),
    (1525.0, 1559.0, "Inmarsat carrier {f:.3f} MHz", "", None),
]
_SKIP = ("survey", "hfsurvey")
SENSORS = "Sensors, remotes and meters"


def expected(band, lo, hi, region=None, names=()):
    """[(lo, hi, label, note)] for signals in lo..hi, best match first: use the first one that covers the frequency."""
    out = [(f - 0.006, f + 0.006, n, "a channel you picked") for f, n in names if lo <= f <= hi]
    B = BD.BANDS.get(band) or {}
    foreign = bool(B.get("region") and region and B["region"] != region)       # an EU band's names don't apply in the US
    own = [tuple(k[:4]) for k in B.get("known") or []]
    if not foreign: out += own
    rest = [(a, b, l, n) for a, b, l, n, r in SERVICES if r is None or region is None or r == region]
    for k, o in BD.BANDS.items():
        if k == band or k in _SKIP or (o.get("region") and region and o["region"] != region): continue
        if o.get("region") and not region: continue                             # don't guess a country
        # what's in a sensor band is far likelier a sensor than, say, a radio amateur, whose bands overlap several of them
        rest += [tuple(x[:4]) for x in o.get("known") or [] if foreign or B.get("group") != SENSORS or x[1] - x[0] <= 0.2]
    if not region: rest = [r for r in rest if not any(s[:3] == r[:3] and s[4] for s in SERVICES)]
    rest = [r for r in rest if r[1] >= lo and r[0] <= hi]
    return out + sorted(rest, key=lambda r: r[1] - r[0])


def lookup(exp, f, tol=0.0):
    return next((k for k in exp if k[0] - tol <= f <= k[1] + tol), None)
