#!/usr/bin/env python3
"""Make fm-us.txt, the list of US FM stations by channel, from the FCC's public FM Query (see receivers/fmlist.py).

  python3 scripts/build-fm-stations.py --out fm-us.txt [--file ANSWER.txt]
"""
import argparse, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from receivers import fmlist

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0]); ap.add_argument("--out", required=True); ap.add_argument("--file", help="a saved answer of the FCC"); a = ap.parse_args()
if a.file:
    with open(a.file, encoding="latin-1") as f: print(fmlist.write(fmlist.parse(f.read()), a.out), "stations")
elif not fmlist.fetch(a.out, fmlist.FCC.format(lo=87.9, hi=107.9)): sys.exit("the FCC's list couldn't be fetched")
