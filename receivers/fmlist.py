"""Which US stations are on each FM channel, from the FCC's public FM Query. A station's RDS code stands for its call sign: knowing
which ones are on a frequency settles codes that leave it open, and lets a weak station be recognised from less.

One file for the whole country (data/fm-us.txt), fetched once a month from the repository's `data` branch, where a workflow puts it
(scripts/build-fm-stations.py; the FCC's server turns programs away at times). Without it, or without internet access, the scanner
does with less. A line is a channel: "89.7 KBSB WGBH ..."."""
import logging, os, re, threading, time, urllib.request

log = logging.getLogger("airscan.fmlist")
URL = os.environ.get("AIRSCAN_FMLIST_URL", "https://raw.githubusercontent.com/karlg100/air-scanner/data/fm-us.txt")
FCC = "https://transition.fcc.gov/fcc-bin/fmq?state=&call=&city=&arn=&serv=FM&vac=&freq=87.9&fre2=107.9&facid=&class=&dkt=&list=4&size=9"
MAX_AGE_S, RETRY_S = 30 * 86400, 6 * 3600
_S = dict(calls={}, mtime=None, tried=-1e9)


def path(): return os.path.join(os.path.dirname(os.environ.get("AIRSCAN_DB", os.path.expanduser("~/air-scanner/data/airscan.db"))), "fm-us.txt")


def parse(text):
    """The FCC's list (fields between |) or our own file -> {"89.7": {calls}}. From the FCC's: licensed full-power stations."""
    out = {}
    for ln in text.splitlines():
        if re.match(r"^\d+\.\d [KW]", ln): f = ln.split(); out[f[0]] = set(f[1:]); continue
        f = [x.strip() for x in ln.split("|")]
        if len(f) < 13: continue
        call, mhz = re.match(r"^([KW][A-Z]{2,3})(?:-FM)?$", f[1]), re.match(r"^(\d+\.\d)\s*MHz$", f[2])
        if call and mhz and f[3] == "FM" and f[9] == "LIC" and f[12] == "US": out.setdefault(mhz.group(1), set()).add(call.group(1))
    return out


def write(S, out):
    n = sum(map(len, S.values()))
    if n < 5000: raise ValueError(f"only {n} stations")
    with open(out + ".part", "w") as f:
        f.write("# US FM stations by channel, from the FCC's FM Query (public domain)\n")
        for mhz in sorted(S, key=float): f.write(" ".join([mhz, *sorted(S[mhz])]) + "\n")
    os.replace(out + ".part", out); return n


def fetch(out, url=URL):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "air-scanner"}), timeout=120) as r: text = r.read(50_000_000).decode("latin-1")
        log.info("FM stations: %d", write(parse(text), out)); return True
    except Exception as e: log.info("FM station list from %s: %s", url.split("/")[2], e); return False


def calls(mhz):
    """Call signs on this channel; empty while there's no list. Starts a download in the background when it's due."""
    p = path(); t = os.path.getmtime(p) if os.path.exists(p) else None
    if t != _S["mtime"]:
        try:
            with open(p) as f: _S.update(calls=parse(f.read()), mtime=t)
        except OSError: pass
    if (t is None or time.time() - t > MAX_AGE_S) and time.monotonic() - _S["tried"] > RETRY_S and os.path.isdir(os.path.dirname(p)):
        _S["tried"] = time.monotonic(); threading.Thread(target=fetch, args=(p,), daemon=True).start()
    return _S["calls"].get(f"{mhz:.1f}", set())
