"""Classifiers added from the web API or by an AI assistant (unknowns.py): they rename signals nothing else could name.
The sweep part of a rule is checked here. A rule that also describes the I/Q only counts as confirmed near a frequency where
a capture has matched it; elsewhere its name keeps a question mark, so the signal is captured and checked."""
import re
import unknowns

ORDER = 95                       # after signals.py: it works on what that left unnamed


def applies(c):
    return bool(c.learned)


def fits(s, d):
    w = (d["hi"] - d["lo"]) * 1e3; duty = d.get("duty")
    return s["lo"] <= d["center"] <= s["hi"] and s.get("min_width_khz", 0) <= w <= s.get("max_width_khz", 1e9) and \
        (duty is None or s.get("min_duty", 0) <= duty <= s.get("max_duty", 1))


def find(c):
    import classify
    for d in c.dets:
        if not unknowns.is_unknown(d): continue
        hits = [r for r in c.learned if fits(r["rule"]["sweep"], d)]
        near = lambda r: any(abs(f - d["center"]) <= max(0.6 * (d["hi"] - d["lo"]), 0.012) for f in r["confirmed"])
        if not hits: continue
        r = min(hits, key=lambda r: (not near(r), r["rule"]["sweep"]["hi"] - r["rule"]["sweep"]["lo"]))
        sure = near(r) and bool(r["rule"].get("iq") or r["rule"].get("flex"))
        d.update(kind="learned", color=classify.COLORS["learned"], label=r["name"] if sure else re.sub(r"\?(\)?)$", r"\1", r["name"]) + "?", confidence="likely" if sure else "possible", classifier=r["id"], guess=False)
        d["evidence"] = f"learned classifier {r['id']}" + (", confirmed by an I/Q capture here" if sure else ", by frequency and shape only") + ": " + d["evidence"]
    return []
