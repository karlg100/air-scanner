#!/usr/bin/env python3
"""Make ui/geo.json, the outline map behind the aircraft: coasts, lakes, country and state borders (Natural Earth 1:50m) and
airports (OurAirports). Both are public domain. Run by hand; the result is committed, so the page needs no map service.

    python3 scripts/build-geo.py ui/geo.json

Lines are strings: points in steps of 0.02 degrees, each as the difference from the one before (zigzag, base 32, as in Google's
encoded polylines). Airports: [code, lat, lon, 1 if large].
"""
import csv, io, json, math, sys, urllib.request

NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_%s.geojson"
AIRPORTS = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/airports.csv"
STEP = 0.02
LAYERS = {"coast": "coastline", "lakes": "lakes", "countries": "admin_0_boundary_lines_land", "states": "admin_1_states_provinces_lines"}


def get(url):
    return urllib.request.urlopen(url, timeout=60).read().decode()


def simplify(p, tol):
    """Douglas-Peucker."""
    keep = {0, len(p) - 1}; todo = [(0, len(p) - 1)]
    while todo:
        a, b = todo.pop(); (x0, y0), (x1, y1) = p[a], p[b]; dx, dy = x1 - x0, y1 - y0; L = dx * dx + dy * dy; best, at = 0, None
        for i in range(a + 1, b):
            u = max(0, min(1, ((p[i][0] - x0) * dx + (p[i][1] - y0) * dy) / L)) if L else 0
            d = math.hypot(p[i][0] - x0 - u * dx, p[i][1] - y0 - u * dy)
            if d > best: best, at = d, i
        if best > tol: keep.add(at); todo += [(a, at), (at, b)]
    return [p[i] for i in sorted(keep)]


def encode(p):
    out = []; px = py = 0
    for x, y in p:
        x, y = round(x / STEP), round(y / STEP)
        for v in (y - py, x - px):
            v = v << 1 if v >= 0 else ~(v << 1)
            while v >= 32: out.append(chr((32 | v & 31) + 63)); v >>= 5
            out.append(chr(v + 63))
        px, py = x, y
    return "".join(out)


def lines(g):
    t, c = g["type"], g["coordinates"]
    return [c] if t == "LineString" else c if t in ("MultiLineString", "Polygon") else [r for poly in c for r in poly]


def main():
    out = {"step": STEP}
    for key, name in LAYERS.items():
        out[key] = [encode(simplify([q[:2] for q in p], 0.015)) for f in json.loads(get(NE % name))["features"] if f["geometry"] for p in lines(f["geometry"]) if len(p) > 1]
    rows = csv.DictReader(io.StringIO(get(AIRPORTS)))
    out["airports"] = [[r["iata_code"], round(float(r["latitude_deg"]), 2), round(float(r["longitude_deg"]), 2), int(r["type"] == "large_airport")]
                       for r in rows if r["iata_code"] and r["type"] in ("large_airport", "medium_airport") and r["scheduled_service"] in ("yes", "1")]
    with open(sys.argv[1], "w") as f: json.dump(out, f, separators=(",", ":"))
    print({k: len(v) for k, v in out.items() if k != "step"})


if __name__ == "__main__":
    main()
