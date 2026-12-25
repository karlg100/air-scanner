"""Bluetooth and Zigbee from raw samples (air24.py), with made-up transmitters."""
import numpy as np

import air24, rawiq
from air24_tx import Air, adv, ble_bits, classic_bits, connect, gfsk, scan_req, zigbee_wave

FS = 8e6
A, B, PHONE = "D0:00:00:00:00:0A", "02:00:5E:00:00:0B", "51:00:00:00:00:0C"


def test_published_sync_words_and_the_whitening_and_crc_of_the_other_decoder():
    assert int(f"{air24.syncword(air24.GIAC):064b}"[::-1], 2) == 0x475C58CC73345E72             # Bluetooth core specification, sample data
    bits = list(np.random.default_rng(1).integers(0, 2, 200))
    for ch in (0, 17, 37, 38, 39): assert rawiq.whiten([int(b) for b in bits], ch) == list(np.array(bits) ^ air24.whitening(ch)[:200])
    pdu = adv(A); b = [int(v) for v in np.unpackbits(np.frombuffer(pdu, np.uint8), bitorder="little")]
    assert rawiq.crc24(b) == list(air24.bits_of(air24.crc_step(air24.ADV_CRC, pdu), 24)) and air24.crc_back(air24.crc_step(0x123456, pdu), pdu) == 0x123456


def test_adverts_scan_requests_and_a_connection_with_its_packets():
    air = Air(2403, 700); aa, ci = 0x5A3C69B1, 0xABCDEF
    for k in range(6): air.put(5 + 105 * k + k % 3, 2402, gfsk(ble_bits(adv(A), 37), FS, off_khz=30))
    air.put(5 + 0.4, 2402, gfsk(ble_bits(scan_req(PHONE, A), 37), FS))
    air.put(300, 2402, gfsk(ble_bits(connect(PHONE, A, aa, ci), 37), FS))
    for k in range(4): air.put(330 + 30 * k, 2406, gfsk(ble_bits(bytes([1 | 4 * (k & 1), 0]), 1, aa, air24.rev24(ci)), FS), 20)
    F = air24.scan([(0, air.get())], FS, 2403)
    assert [p["pdu"] for p in F["ble"]].count("ADV_IND") == 6
    S = air24.summarise(F, 0.7); d = S["ble", A]
    assert d["asked_by"] == [PHONE] and 95 <= d["every_ms"] <= 106 and abs(d["off_khz"] - 30) < 8
    assert S["ble", PHONE]["asks"] == [A]
    k = S["link", f"{aa:08x}"]
    assert (k["a"], k["b"], k["packets"], k["interval_ms"]) == (PHONE, A, 4, 30.0)


def test_a_connection_that_was_already_running_needs_two_packets_that_agree():
    aa, st = 0x71764129, 0x135790
    assert air24.plausible_aa(aa)
    def F(n):
        air = Air(2438, 80)
        for k in range(n): air.put(5 + 15 * k, 2438 + 2 * (k % 2), gfsk(ble_bits(bytes([2, 9 * k]) + bytes(range(9 * k)), air24.channel_index(2438 + 2 * (k % 2)), aa, st), FS))
        return air24.scan([(0, air.get())], FS, 2438)["links"]
    assert F(1) == [] and [(p["aa"], p["crc_init"]) for p in F(3)] == [(aa, st)] * 3


def test_classic_bluetooth_gives_the_lower_address_and_noise_gives_nothing():
    air = Air(2438, 60)
    for k in range(4): air.put(5 + 10 * k, 2436 + k, gfsk(classic_bits(0x5E0B0C, seed=k), FS, h=0.32))
    S = air24.summarise(air24.scan([(0, air.get())], FS, 2438), 0.06)
    assert S["classic", "5E0B0C"]["n"] == 4 and list(S) == [("classic", "5E0B0C")]
    empty = air24.scan([(0, Air(2438, 100).get(5))], FS, 2438)
    assert not any(empty[k] for k in ("ble", "links", "classic", "z154"))


def test_zigbee_header_in_the_clear():
    nwk = bytes.fromhex("4802") + bytes.fromhex("0000") + bytes.fromhex("3412") + bytes([30, 7]) + b"\x28" + bytes(4) + bytes([1, 2, 3, 4, 5, 6, 7, 8]) + b"\0" + b"secret"
    air = Air(2478, 20); air.put(5, 2475, zigbee_wave(bytes.fromhex("6188") + bytes([42]) + bytes.fromhex("41a50000e357") + nwk, FS), 20)
    air.put(9, 2475, zigbee_wave(bytes.fromhex("6388") + bytes([43]) + bytes.fromhex("41a50000e357") + b"\x04", FS), 20)
    S = air24.summarise(air24.scan([(0, air.get())], FS, 2478), 0.02); e = S["z154", "0xa541/0x57e3"]
    assert (e["ch"], e["sent"], e["stack"], e["ieee"], e["polls"]) == (25, 2, "Zigbee", "08:07:06:05:04:03:02:01", ["0x0000"])
    assert S["z154", "0xa541/0x1234"]["via"] == "0x57e3" and "secret" not in str(S)


def test_windows_cover_all_advertising_and_zigbee_channels():
    W = {air24.next_window(i) for i in range(24)}; near = lambda f, r: any(abs(f - w) <= r for w in W)
    assert all(near(f, 2) for f in (2402, 2426, 2480)) and all(near(2405 + 5 * k, 3) for k in range(16))
