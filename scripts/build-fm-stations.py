#!/usr/bin/env python3
"""Make receivers/fm_us.txt: which US stations are on each FM channel, from the FCC's public FM Query.

A station's RDS code gives its call sign. Knowing which call signs are on a frequency settles codes that leave it open, and
lets a weak station be recognised from less. One line per channel: "89.7 KBSB WGBH ...". No places: only calls.

  python3 scripts/build-fm-stations.py [--file ANSWER.txt] [--out receivers/fm_us.txt]
"""
import argparse, os, re, sys, urllib.request

URL = "https://transition.fcc.gov/fcc-bin/fmq?state=&call=&city=&arn=&serv=FM&vac=&freq=87.9&fre2=107.9&facid=&class=&dkt=&list=4&size=9"
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse(text):
    """The FCC's text list (fields between |) -> {channel: {calls}}. Only licensed full-power stations in the US."""
    out = {}
    for ln in text.splitlines():
        f = [x.strip() for x in ln.split("|")]
        if len(f) < 13: continue
        call, mhz = re.match(r"^([KW][A-Z]{2,3})(?:-FM)?$", f[1]), re.match(r"^(\d+\.\d)\s*MHz$", f[2])
        if call and mhz and f[3] == "FM" and "LIC" in f[9:10] and "US" in f[12:13]: out.setdefault(mhz.group(1), set()).add(call.group(1))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0]); ap.add_argument("--file"); ap.add_argument("--out", default=os.path.join(HERE, "receivers", "fm_us.txt")); a = ap.parse_args()
    text = open(a.file, encoding="latin-1").read() if a.file else urllib.request.urlopen(URL, timeout=300).read().decode("latin-1")
    S = parse(text); n = sum(map(len, S.values()))
    if n < 5000: sys.exit(f"only {n} stations in the FCC's answer: nothing written")
    with open(a.out, "w") as f:
        f.write("# US FM stations by channel (scripts/build-fm-stations.py; source: FCC FM Query, public domain)\n")
        for mhz in sorted(S, key=float): f.write(" ".join([mhz, *sorted(S[mhz])]) + "\n")
    print(f"{n} stations on {len(S)} channels -> {a.out}")


if __name__ == "__main__": main()
