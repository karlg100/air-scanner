"""One list out of the Bluetooth chip, the raw signal and the 802.15.4 radio (nearby.py)."""
import json, sqlite3

import numpy as np
import pytest

import air24, decoded, nearby
from air24_tx import Air, adv, ble_bits, classic_bits, connect, gfsk

MUG, SPEAKER, PHONE = "D0:00:00:00:00:0A", "02:00:5E:5E:0B:0C", "51:00:00:00:00:0C"


@pytest.fixture
def db():
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE ble_dev (addr TEXT PRIMARY KEY, addr_type INTEGER, first_seen REAL, last_seen REAL, name TEXT, company INTEGER, vendor TEXT, kind TEXT, adv_type TEXT, rssi_last INTEGER, rssi_max INTEGER, count INTEGER)")
    c.executemany("INSERT INTO ble_dev VALUES (?,?,10,?,?,NULL,?,?,'ADV_IND',-60,-50,?)", [(MUG, 1, 95, "Demo mug", None, None, 40), (SPEAKER, 0, 90, "Demo speaker", "Bose", None, 7)])
    return c


def heard(ts, db):
    fs = 8e6; air = Air(2403, 400)
    for k in range(5): air.put(5 + 60 * k, 2402, gfsk(ble_bits(adv(MUG), 37), fs))
    air.put(270, 2402, gfsk(ble_bits(connect(PHONE, MUG, 0x5A3C69B1, 0x123456), 37), fs))
    for k in range(3): air.put(20 + 50 * k, 2404 + k, gfsk(classic_bits(0x5E0B0C, seed=k), fs, h=0.32)); air.put(30 + 50 * k, 2405, gfsk(classic_bits(0x111111, seed=k), fs, h=0.32))
    nearby.store_recording(db, air24.summarise(air24.scan([(0, air.get())], fs, 2403), 0.4), ts, "sdr5", 2403, 0.4, 0, 1.0)


def test_both_sources_become_one_entry_per_device(db):
    heard(100, db); L = {e["id"]: e for e in nearby.items(db, 0, 200)}
    m = L[MUG]
    assert (m["title"], m["data"]["heard"], m["rssi"], m["n"], m["first"], m["last"]) == ("Demo mug", ["chip", "raw"], -60, 45, 10, 100)
    assert m["fields"]["Connected with"] == PHONE and "ms" in m["fields"]["Adverts every"] and m["fields"]["Heard by"] == "Bluetooth chip and raw signal"
    assert "3 packets" in L[SPEAKER]["fields"]["Classic Bluetooth"]                    # by the end of its public address
    assert L["classic 111111"]["title"].endswith("11:11:11") and "classic 5E0B0C" not in L
    assert L["link 5a3c69b1"]["title"] == f"{PHONE} ↔ Demo mug"
    assert all(e["kind"] == "nearby" and e["kind"] in decoded.KINDS for e in L.values())


def test_a_second_recording_adds_up_and_old_things_go(db):
    heard(100, db); heard(160, db)
    assert next(e for e in nearby.items(db, 0, 200) if e["id"] == MUG)["n"] == 50
    assert nearby.known_links(db, 200) == {0x5A3C69B1: air24.rev24(0x123456)}
    nearby.store_recording(db, {}, 160 + nearby.KEEP_S + 1, "sdr5", 2403, 1, 0, 1)
    assert not db.execute("SELECT count(*) FROM air_dev").fetchone()[0]


def test_nothing_there_yet_is_an_empty_list():
    assert nearby.items(sqlite3.connect(":memory:"), 0, 1) == [] and nearby.known_links(sqlite3.connect(":memory:"), 1) == {}


def test_what_the_802_15_4_radio_heard_joins_the_same_list(db):
    psdu = lambda src, dst, body: (bytes.fromhex("6188") + b"\1" + bytes.fromhex("41a5") + dst.to_bytes(2, "little") + src.to_bytes(2, "little") + body).hex()
    f = lambda t, p: dict(t=t, rssi=-60, lqi=200, len=len(p) // 2, psdu=p)
    nearby.store(db, nearby.from_zsurvey([dict(channel=25, frames=[f(0, psdu(0x1234, 0, b"\x48\x02" + bytes.fromhex("00003412") + b"\x1e\x07zz")), f(1, "0200010000")]), dict(channel=11, error=1)]), 100, "radio")
    L = {e["id"]: e for e in nearby.items(db, 0, 200) if e["data"]["group"] == "zigbee"}
    assert L["z154 0xa541/0x1234"]["title"] == "Zigbee device 0x1234" and L["z154 0xa541/0x1234"]["rssi"] == -60 and L["z154 0xa541/0x1234"]["data"]["heard"] == ["radio"]
    assert "0x0000" in L["z154 0xa541/0x0000"]["title"]


def test_the_esp32_c5_records_and_the_result_reaches_the_list(tmp_path):
    """The receiver's side: what near() asks of the board, and that the decoder process can read what it hands over."""
    import logging
    from receivers import esp_sdr
    path = str(tmp_path / "a.db"); db = sqlite3.connect(path); nearby.table(db); fs = 8e6; air = Air(2403, 300, fs); calls = []
    for k in range(3): air.put(20 + 90 * k, 2402, gfsk(ble_bits(adv(MUG), 37), fs), 30)
    raw = lambda x: np.clip(np.round(np.c_[x.real, x.imag] * 2), -127, 127).astype(np.int8)

    class Rx:
        P = dict(rates={3: 8e6, 4: 4e6}, bw_min=8, bw_max=40)
        def set_bandwidth(self, b): calls.append(("bw", b))
        def tune(self, f): calls.append(("tune", f))
        def record(self, code, s, squelch, stop=None, bits=8):
            calls.append(("rec", code, s, bits)); x = air.get() if squelch else Air(2403, 20, fs).get(3)
            return [(0, raw(x))], dict(fs=fs, ts=100.0, samples=len(x), lost=0)

    ctx = type("Ctx", (), dict(db=db, db_path=path, device="sdr5", log=logging.getLogger("t"), wanted=lambda s: False, submit=lambda s, f, *a: f(*a)))()
    m = esp_sdr.EspModem(Rx()); m.near(ctx)
    assert calls == [("bw", 8), ("tune", 2403), ("rec", 3, 0.02, 4), ("rec", 3, 2, 4), ("bw", 40)]
    assert any(e["id"] == MUG for e in nearby.items(db, 0, 200)) and nearby.last_recordings(db, 1)[0]["mhz"] == 2403


def test_a_slow_pi_records_less_often():
    db = sqlite3.connect(":memory:"); nearby.table(db); assert nearby.gap(db, 60) == 60
    nearby.store_recording(db, {}, 1, "sdr5", 2403, 2, 0, 20); assert nearby.gap(db, 60) == 140


def test_a_recording_read_late_does_not_undo_newer_news():
    db = sqlite3.connect(":memory:"); e = lambda snr: {("z154", "0x1234/0x0001"): dict(n=1, snr=snr, to=[], sent=1)}
    nearby.store(db, e(30), 300, "radio"); nearby.store(db, e(9), 290, "raw")
    first, last, n, d = db.execute("SELECT first, last, n, data FROM air_dev").fetchone(); d = json.loads(d)
    assert (first, last, n, d["snr"], d["heard_radio"], d["heard_raw"]) == (290, 300, 2, 30, 300, 290)
