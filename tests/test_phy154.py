import numpy as np
import phy154


def frame_chips(psdu):
    data = psdu + phy154.crc16_kermit(psdu).to_bytes(2, "little")
    ppdu = bytes([0, 0, 0, 0, 0xA7, len(data)]) + data
    syms = []
    for b in ppdu:
        syms += [b & 0xF, b >> 4]
    return np.concatenate([phy154.CHIPS[s] for s in syms])


def test_decodes_a_synthetic_frame():
    psdu = bytes.fromhex("6188") + bytes([42]) + bytes.fromhex("41a5ef1257e3") + b"\x48\x02hello"
    fs = 8e6
    x = phy154.oqpsk_mod(frame_chips(psdu), fs)
    x = np.concatenate([np.zeros(400, complex), x * 50, np.zeros(400, complex)])
    x = x + (np.random.default_rng(0).normal(size=len(x)) + 1j * np.random.default_rng(1).normal(size=len(x))) * 0.5
    out = phy154.decode(x, fs, 2440.0, channels=[18])           # ch 18 = 2440 MHz, at 0 Hz
    ok = [f for f in out if f.get("fcs_ok")]
    assert ok, out
    f = ok[0]
    assert f["type"] == "data" and f["seq"] == 42 and f["pan"] == "0xa541" and f["stack"] == "Zigbee"


def test_parse_mac_addresses():
    m = phy154.parse_mac(bytes.fromhex("41d8c5fc56ffffa47dae89d1a40c7a") + b"\0\0")
    assert m["type"] == "data" and m["dst"] == "0xffff" and m["pan"] == "0x56fc"
