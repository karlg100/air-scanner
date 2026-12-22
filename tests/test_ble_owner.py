"""A root-run BLE scanner that creates the database first must hand the WAL files over too."""
import ble_scan


def test_own_db_covers_wal_and_shm(tmp_path, monkeypatch):
    db = tmp_path / "airscan.db"; got = []
    monkeypatch.setattr(ble_scan.os, "chown", lambda f, u, g: got.append((str(f), u, g)))
    ble_scan.own_db(str(db)); st = tmp_path.stat()
    assert got == [(str(db) + x, st.st_uid, st.st_gid) for x in ("", "-wal", "-shm")]
