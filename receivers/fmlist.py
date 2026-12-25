"""Which US stations are on each FM channel, from the FCC's public FM Query. A station's RDS code stands for its call sign: knowing
which ones are on a frequency settles codes that leave it open, and lets a weak station be recognised from less.

One file (data/fm-us.txt), fetched once a month: the repository's `data` branch has the whole country. Without that, the FCC is asked
for one channel at a time, only those with a station too weak to be read otherwise. A scanner without internet access does without. A line is a channel: "89.7 KBSB WGBH ..."."""
import logging, os, re, threading, time, urllib.request

log = logging.getLogger("airscan.fmlist")
URL = os.environ.get("AIRSCAN_FMLIST_URL", "https://raw.githubusercontent.com/karlg100/air-scanner/data/fm-us.txt")
FCC = "https://transition.fcc.gov/fcc-bin/fmq?state=&call=&city=&arn=&serv=FM&vac=&freq={lo:.1f}&fre2={hi:.1f}&facid=&class=&dkt=&list=4&size=9"
MAX_AGE_S, RETRY_S = 30 * 86400, 6 * 3600
_S = dict(calls={}, mtime=None, tried=-1e9, asked={}); _LOCK = threading.Lock()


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


def write(S, out, least=5000):
    n = sum(map(len, S.values()))
    if n < least: raise ValueError(f"only {n} stations")
    with open(out + ".part", "w") as f:
        f.write("# US FM stations by channel, from the FCC's FM Query (public domain)\n")
        for mhz in sorted(S, key=float): f.write(" ".join([mhz, *sorted(S[mhz])]) + "\n")
    os.replace(out + ".part", out); return n


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "air-scanner"}), timeout=120) as r: return parse(r.read(50_000_000).decode("latin-1"))
    except Exception as e: log.info("FM station list from %s: %s", url.split("/")[2], e); return {}


def fetch(out, url=URL):
    """The whole country, over what's there."""
    try: log.info("FM stations: %d", write(get(url), out)); return True
    except ValueError: return False


def fetch_channel(out, mhz):
    """One channel from the FCC, added to the file."""
    c = f"{mhz:.1f}"; got = get(FCC.format(lo=mhz, hi=mhz)).get(c)
    if not got: return False
    S = {}
    if os.path.exists(out):
        with open(out) as f: S = parse(f.read())
    write({**S, c: got}, out, 1); log.info("FM stations on %s MHz: %d", c, len(got)); return True


def _update(out, mhz, whole):
    with _LOCK:                                                        # one request at a time
        if not (whole and fetch(out)): fetch_channel(out, mhz)


def calls(mhz):
    """Call signs on this channel; empty while they aren't known. Starts a download in the background when it's due."""
    p = path(); t = os.path.getmtime(p) if os.path.exists(p) else None; now = time.monotonic(); c = f"{mhz:.1f}"
    if t != _S["mtime"]:
        try:
            with open(p) as f: _S.update(calls=parse(f.read()), mtime=t)
        except OSError: pass
    old = t is None or time.time() - t > MAX_AGE_S
    if (old or c not in _S["calls"]) and now - _S["asked"].get(c, -1e9) > RETRY_S and os.path.isdir(os.path.dirname(p)):
        whole = old and now - _S["tried"] > RETRY_S; _S["asked"][c] = now
        if whole: _S["tried"] = now
        threading.Thread(target=_update, args=(p, mhz, whole), daemon=True).start()
    return _S["calls"].get(c, set())
