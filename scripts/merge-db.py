#!/usr/bin/env python3
"""Merge another air-scanner's database into this one (moving to a new Pi without losing either history).

    ~/venv/bin/python scripts/merge-db.py /path/to/old-airscan.db [--into ~/air-scanner/data/airscan.db]

The old file is only read. Recorded data, network labels, events, API tokens and heard-before stations come across; rows
this database already has win. Settings (bands, gains, receivers) stay as they are here. Safe to run again: nothing is
added twice. Stop the airscan services first, or expect the scanner to wait now and then."""
import argparse, os, sqlite3, sys, time

# tables whose primary key identifies a row: copy what's missing
PLAIN = ["sweeps", "metrics", "band_sweeps", "rawcap", "modem_survey", "modem_label", "modem_zsurvey", "pi_link",
         "ble_stats", "net_labels", "quiet"]
# no usable key (or an id of their own): copy rows not already here, compared on these columns, leaving out `id`
MATCH = {"events": ("ts", "text"), "decodes": ("ts", "band", "model", "dev_id"), "api_tokens": ("hash",)}
# one row per thing seen: keep both histories
COMBINE = {"ble_dev": ("addr", dict(first_seen="min", last_seen="max", rssi_max="max", count="+")),
           "media_seen": ("key", {"first": "min", "last": "max", "peak": "max", "n": "+"})}
META = ["recordings", "station", "custom_bands"]       # kept from the old one only where this one has none
STEP = 20000


def cols(db, schema, t):
    return [r[1] for r in db.execute(f"PRAGMA {schema}.table_info({t})")]


def merge(old, new, log=print):
    db = sqlite3.connect(f"file:{os.path.abspath(new)}", uri=True, timeout=120)
    db.execute("ATTACH DATABASE ? AS old", (f"file:{os.path.abspath(old)}?mode=ro",))
    have = {r[0] for r in db.execute("SELECT name FROM old.sqlite_master WHERE type='table'")}
    out = {}
    def ensure(t):
        if not cols(db, "main", t):
            db.execute(db.execute("SELECT sql FROM old.sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0])
        return [c for c in cols(db, "old", t) if c in cols(db, "main", t)]
    q = lambda cs, p="": ",".join(f'{p}"{c}"' for c in cs)
    for t in PLAIN:
        if t not in have: continue
        C = ensure(t); n = 0; last = 0; top = db.execute(f"SELECT max(rowid) FROM old.{t}").fetchone()[0] or 0
        while last < top:                                   # small transactions: the scanner can write in between
            n += db.execute(f"INSERT OR IGNORE INTO main.{t} ({q(C)}) SELECT {q(C)} FROM old.{t} WHERE rowid > ? AND rowid <= ?",
                            (last, last + STEP)).rowcount
            db.commit(); last += STEP
        out[t] = n; log(f"{t}: {n} added")
    for t, key in MATCH.items():
        if t not in have: continue
        C = [c for c in ensure(t) if c != "id"]
        same = " AND ".join(f'm."{k}" IS o."{k}"' for k in key)
        out[t] = db.execute(f"INSERT INTO main.{t} ({q(C)}) SELECT {q(C, 'o.')} FROM old.{t} o "
                            f"WHERE NOT EXISTS (SELECT 1 FROM main.{t} m WHERE {same})").rowcount
        db.commit(); log(f"{t}: {out[t]} added")
    db.execute("CREATE TABLE IF NOT EXISTS main.merged (src TEXT PRIMARY KEY, ts REAL)")
    src = str(db.execute("SELECT min(first_seen) FROM old.ble_dev").fetchone()[0]) if "ble_dev" in have else os.path.basename(old)
    again = db.execute("SELECT 1 FROM main.merged WHERE src = ?", (src,)).fetchone()
    for t, (key, how) in COMBINE.items():
        if t not in have or again: continue                 # counts add up: only once per source
        C = ensure(t)
        up = ", ".join(f'"{c}" = ' + (f'main.{t}."{c}" + excluded."{c}"' if f == "+" else f'{f}(main.{t}."{c}", excluded."{c}")') for c, f in how.items() if c in C)
        out[t] = db.execute(f'INSERT INTO main.{t} ({q(C)}) SELECT {q(C)} FROM old.{t} WHERE true ON CONFLICT("{key}") DO UPDATE SET '
                            + up.replace(f"main.{t}.", f"{t}.")).rowcount
        log(f"{t}: {out[t]} merged")
    for k in META:
        db.execute("INSERT OR IGNORE INTO main.meta SELECT key, value FROM old.meta WHERE key = ?", (k,))
    db.execute("INSERT OR REPLACE INTO main.merged VALUES (?,?)", (src, time.time()))
    db.commit(); db.close()
    return out


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("old"); a.add_argument("--into", default=os.path.expanduser("~/air-scanner/data/airscan.db"))
    a = a.parse_args()
    if not os.path.exists(a.old) or not os.path.exists(a.into): sys.exit("no such database")
    if os.path.samefile(a.old, a.into): sys.exit("those are the same file")
    merge(a.old, a.into)
