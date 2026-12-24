"""Antenna profiles: how well the antenna on a receiver suits each band, so the page can say why a band looks empty.

An antenna works best near the frequency it's built for (a quarter wavelength for a whip, two quarter-wave arms for a
dipole) and gets less efficient away from it: 10-20 dB down is common, more than an octave off can be worse. Strong local
transmitters (FM, NOAA, cell towers, your own sensors) still come through; weak or distant ones (aircraft, ships,
satellites, weather balloons) need the right antenna. Fit is judged from the overlap of a band with the profile's good
and usable ranges.
"""

import math

# key: (label, good ranges, usable ranges, note). MHz.
PRESETS = {
    "unknown": ("Not set", None, None, ""),
    "stock_whip": ("Small whip that came with the dongle", [(380, 1100)], [(140, 380), (1100, 1766)],
                   "a short whip is roughly a quarter wave somewhere around 400-900 MHz"),
    "dipole": ("Telescopic dipole (adjustable arms)", ("adjustable", 5, 120, "each arm"), None,
               "set each arm to a quarter wavelength of the band you're watching"),
    "vdipole": ("V-dipole for weather satellites (telescopic arms)", ("adjustable", 18, 96, "each arm"), None,
                "for satellites lay it flat, the V open to the north or south; stand it on edge for ground stations"),
    "telescopic": ("Telescopic whip (one rod, 12-113 cm)", ("adjustable", 11.5, 113, "the rod"), None,
                   "a single rod uses the coax as its other half: less efficient than a dipole"),
    "discone": ("Discone (wideband)", [(25, 1300)], [(1300, 1766)], ""),
    "vhf": ("VHF whip (airband, marine, 2 m, NOAA)", [(108, 175)], [(70, 108), (175, 450)], ""),
    "dualband": ("Dual-band 2 m / 70 cm", [(140, 150), (420, 450)], [(100, 175), (380, 480)], ""),
    "uhf433": ("433 MHz whip", [(400, 470)], [(300, 400), (470, 900)], ""),
    "uhf915": ("915 MHz whip", [(860, 960)], [(700, 860), (960, 1300)], ""),
    "cellular": ("Cellular antenna (4G / 5G)", [(698, 960), (1710, 2700)], [(600, 698), (960, 1710)],
                 "ranges are typical of this kind, not measured"),
    "adsb": ("1090 MHz collinear (ADS-B)", [(1050, 1130)], [(900, 1050), (1130, 1250)], ""),
    "gps": ("Active GPS patch (needs the bias tee)", [(1560, 1610)], [], "power it with the bias tee"),
    "hfloop": ("Active HF loop (MLA-30+ style)", [(0.5, 30)], [(0.1, 0.5), (30, 50)], "an active loop needs power (its own injector or the bias tee)"),
    "longwire": ("HF long wire", [(1.8, 30)], [(0.5, 1.8), (30, 60)], ""),
    "wifi": ("Wi-Fi antenna / board antenna (2.4 / 5 GHz)", [(2300, 2700), (5100, 5950)], [(1800, 2300)], ""),
}
DEFAULT_BY_DRIVER = {"esp_sdr": "wifi"}


DETUNE_3DB = 0.12          # a thin dipole or whip loses about 3 dB this far (as a fraction) off its resonance, 10 dB at three times that


def profiles():
    """The presets as data for the web page, which draws where each antenna hears well (ui/antmodel.js)."""
    out = []
    for k, (label, good, usable, note) in PRESETS.items():
        p = dict(value=k, label=label, note=note)
        if good is None: p["kind"] = "unknown"
        elif isinstance(good, tuple): p.update(kind="adjustable", min_cm=good[1], max_cm=good[2], part=good[3])
        else: p.update(kind="fixed", good=[list(r) for r in good], usable=[list(r) for r in usable or []])
        out.append(p)
    return out


def tuned_db(cm, mhz):
    """About how far below its best a rod or dipole set to `cm` is at `mhz` (0 = best). Mismatch loss around each odd
    multiple of a quarter wave, where such an antenna resonates. An estimate for comparing bands, not a measurement."""
    f0 = quarter_wave_cm(1) / float(cm)
    k0 = 2 * int(float(mhz) / f0 / 2) + 1         # the nearest odd multiple; its neighbours can win where two meet
    return max(-10 * math.log10(1 + ((float(mhz) / (k * f0) - 1) / DETUNE_3DB) ** 2) - (k - 1) / 2 for k in (max(1, k0 - 2), k0, k0 + 2))


def options():
    return [dict(value=k, label=v[0]) for k, v in PRESETS.items()]


def quarter_wave_cm(mhz):
    """A quarter wavelength in cm (what each dipole arm, or a whip, should be): 7495 / f(MHz)."""
    return 7495.0 / float(mhz)


def _overlap(lo, hi, ranges):
    return sum(max(0.0, min(hi, b) - max(lo, a)) for a, b in ranges or [])


def fit(preset, lo, hi, cm=None):
    """-> dict(fit=good|usable|poor, note) for a band lo..hi MHz, or None when the antenna isn't set. cm: the length a
    telescopic antenna is set to now; without it, the best length for the band is assumed."""
    P = PRESETS.get(preset or "unknown") or PRESETS["unknown"]
    label, good, usable, note = P
    if good is None: return None
    mid = (lo + hi) / 2
    if isinstance(good, tuple) and good[0] == "adjustable":
        _, cmin, cmax, part = good
        if cm:
            best = fit(preset, lo, hi); db = tuned_db(cm, mid)
            f = "good" if db >= -3 else "usable" if db >= -10 else "poor"
            if f == "good": return dict(fit=f, note=f"{part} at {cm:g} cm suits this band", set_cm=float(cm))
            return dict(best, fit=f, set_cm=float(cm), note=f"{part} is at {cm:g} cm; for this band: {best['note']}")
        cm = quarter_wave_cm(mid)
        if cm > cmax * 1.5: return dict(fit="poor", note=f"too low for it: a quarter wave is {cm / 100:.1f} m, {part} reaches {cmax:g} cm")
        if cm > cmax: return dict(fit="usable", note=f"{part} fully out ({cmax:g} cm; a quarter wave is {cm:.0f} cm)", arm_cm=float(cmax))
        if cm < cmin:
            if 3 * cm <= cmax and 3 * cm >= cmin:                # three quarters of a wave also resonates
                return dict(fit="usable", note=f"too short to set to a quarter wave ({cm:.0f} cm): set {part} to {3 * cm:.0f} cm (three quarters)", arm_cm=round(3 * cm, 1))
            return dict(fit="poor" if cm < cmin / 3 else "usable", note=f"{part} as short as it goes (a quarter wave is {cm:.1f} cm)")
        return dict(fit="good", note=f"set {part} to about {cm:.0f} cm", arm_cm=round(cm, 1))
    w = max(hi - lo, 1e-6)
    g = _overlap(lo, hi, good) / w; u = _overlap(lo, hi, usable) / w
    if g >= 0.5: f = "good"
    elif g + u >= 0.5: f = "usable"
    else: f = "poor"
    msg = {"good": "suits this band", "usable": "works, but weaker signals may be missed",
           "poor": "not made for this band: only strong local signals will show"}[f]
    return dict(fit=f, note=msg + (f"; {note}" if note and f != "good" else ""))
