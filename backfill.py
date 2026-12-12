#!/usr/bin/env python3
"""Compute per-channel metrics for stored sweeps that predate a channel being tracked."""
import sqlite3, numpy as np, scanner
db = sqlite3.connect(scanner.DB_PATH, timeout=30)
have = {(round(t, 3), c) for t, c in db.execute("SELECT ts, ch FROM metrics")}
rows = []
for ts, mean, mx in db.execute("SELECT ts, mean, max FROM sweeps"):
    m = np.frombuffer(mean, np.float16).astype(np.float32); x = np.frombuffer(mx, np.float16).astype(np.float32)
    for r in scanner.channel_metrics(m, x):
        if (round(ts, 3), r[0]) not in have:
            rows.append((ts, *r))
db.executemany("INSERT OR IGNORE INTO metrics VALUES (?,?,?,?,?)", rows); db.commit()
print("added", len(rows), "metric rows")
