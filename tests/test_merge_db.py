"""scripts/merge-db.py: both histories kept, nothing doubled, this Pi's settings and rows win."""
import importlib.util, os, sqlite3
import scanner, ble_scan

spec = importlib.util.spec_from_file_location("merge_db", os.path.join(os.path.dirname(__file__), "..", "scripts", "merge-db.py"))
M = importlib.util.module_from_spec(spec); spec.loader.exec_module(M)


def make(path, monkeypatch, sweeps, ble, label):
    monkeypatch.setattr(scanner, "DB_PATH", str(path)); db = scanner.open_db()
    db.execute("CREATE TABLE ble_dev (addr TEXT PRIMARY KEY, addr_type INTEGER, first_seen REAL, last_seen REAL, name TEXT, company INTEGER, vendor TEXT, kind TEXT, adv_type TEXT, rssi_last INTEGER, rssi_max INTEGER, count INTEGER)")
    db.execute("CREATE TABLE api_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, hash TEXT UNIQUE)")
    db.executemany("INSERT INTO band_sweeps VALUES ('ism433',?,?,?)", [(t, b"a", b"b") for t in sweeps])
    db.execute("INSERT INTO ble_dev (addr, first_seen, last_seen, rssi_max, count) VALUES ('AA',?,?,?,?)", ble)
    db.execute("INSERT INTO api_tokens (name, hash) VALUES (?,?)", (label, label))
    db.execute("INSERT INTO events (ts, text) VALUES (?,?)", (sweeps[0], label))
    db.execute("INSERT INTO meta VALUES ('gain',?)", (label,)); db.commit(); db.close()


def test_merge_twice(tmp_path, monkeypatch):
    old, new = tmp_path / "old.db", tmp_path / "new.db"
    make(old, monkeypatch, [1, 2, 3], (1, 5, -60, 4), "old"); make(new, monkeypatch, [3, 4], (3, 9, -50, 2), "new")
    for _ in range(2): M.merge(str(old), str(new), log=lambda *_: None)
    c = sqlite3.connect(new)
    assert [r[0] for r in c.execute("SELECT ts FROM band_sweeps ORDER BY ts")] == [1, 2, 3, 4]
    assert c.execute("SELECT first_seen, last_seen, rssi_max, count FROM ble_dev").fetchall() == [(1, 9, -50, 6)]
    assert sorted(r[0] for r in c.execute("SELECT hash FROM api_tokens")) == ["new", "old"]
    assert c.execute("SELECT count(*) FROM events").fetchone()[0] == 2
    assert c.execute("SELECT value FROM meta WHERE key='gain'").fetchone()[0] == "new"
