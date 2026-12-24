"""Burst names depend on the frequency (no Bluetooth on FM), and "this scanner" only means this machine's own interfaces.
Addresses here are made up."""
import json
import numpy as np
import pytest
import burstclass, modem, rawjobs, web

FS = 2.4e6
BT, ZB, WF = "Bluetooth / BLE (~1 MHz GFSK)", "802.15.4-like (~2 MHz)", "Wi-Fi-like wideband burst"


def capture(bw=0.4e6, fs=FS, n=24000):
    """Two 1 ms bursts of band-limited noise, `bw` wide, over a quiet noise floor."""
    rng = np.random.default_rng(1)
    noise = lambda: rng.normal(size=n) + 1j * rng.normal(size=n)
    X = np.fft.fft(noise()); f = np.fft.fftfreq(n, 1 / fs); X[np.abs(f - 0.15 * fs) > bw / 2] = 0
    s = np.fft.ifft(X); s *= 30 / np.sqrt(np.mean(np.abs(s) ** 2))
    gate = np.zeros(n); d = int(1e-3 * fs)
    for a in (n // 5, 3 * n // 5): gate[a:a + d] = 1
    return s * gate + 0.5 * noise()


def names(mhz):
    r = rawjobs.analyse_capture(capture(), FS, mhz, None, "band")
    assert "inventory_error" not in r, r
    return set(r["inventory"]["by_label"]) - {"other"}


@pytest.mark.parametrize("mhz", [98.1, 162.475, 433.92, 915.0, 931.0, 1090.0, 1890.0, 2600.0, 5500.0])
def test_no_bluetooth_outside_2_4_ghz(mhz):
    assert names(mhz) == {"narrow burst"}


def test_bluetooth_still_named_at_2_4_ghz():
    assert names(2440.0) == {BT}


def test_label_at():
    at = burstclass.label_at
    for lab in (BT, ZB):
        assert at(lab, 2402) == at(lab, 2480) == lab and at(lab, 929.6) == at(lab, 5180) == "narrow burst"
    assert at(WF, 2437) == at(WF, 5180) == WF and at(WF, 98.1) == at(WF, 2600) == "wideband burst"
    sat = "saturated (very strong, likely this Pi)"
    assert at(sat, 2437) == at(sat, 5180) == sat and "Pi" not in at(sat, 98.1)
    assert at("other", 98.1) == "other"


def test_stored_captures_are_shown_with_corrected_names():
    row = lambda kind, mhz, band=None: (1.0, kind, None, mhz, json.dumps(dict(band=band, inventory=dict(by_label={BT: 3, ZB: 2, "other": 9}))))
    inv = web.decoded_summary([row("band", 98.1, "fm"), row("band", 931.0, "pager"), row("dect", 1890), row("cell", 2600),
                               row("wifi5", 5180), row("wifi", 2437)])["inventory"]
    for b in ("fm", "pager", "dect", "n41", "5"): assert inv[b] == {"narrow burst": 5}, b
    assert inv["2.4"] == {BT: 3, ZB: 2}


@pytest.mark.parametrize("ch,bluetooth", [(6, True), (149, False)])
def test_modem_bursts_by_channel(ch, bluetooth):
    run = dict(channel=ch, frames=[], captures=[dict(i=0, t0=0, x=capture(1.0e6, 20e6, 65536))])
    r = modem.label_bursts(run)
    assert r["unclaimed"]
    kinds = {u["kind"] for u in r["unclaimed"]} | {u["shape"] for u in r["unclaimed"]}
    assert any("Bluetooth" in k for k in kinds) == bluetooth, kinds


@pytest.fixture
def ifaces(tmp_path, monkeypatch):
    for n, a in (("lo", "00:00:00:00:00:00"), ("eth0", "2C:CF:67:00:00:01"), ("wlan0", "2c:cf:67:00:00:02")):
        (tmp_path / n).mkdir(); (tmp_path / n / "address").write_text(a + "\n")
    (tmp_path / "bonding_masters").write_text("")            # a plain file, as the kernel's bonding driver leaves there
    monkeypatch.setattr(web, "_OWN", {"t": 0, "v": frozenset()})
    web.own_macs(str(tmp_path))
    return tmp_path


def test_this_scanner_only_for_its_own_interfaces(ifaces):
    assert web.own_macs() == {"2c:cf:67:00:00:01", "2c:cf:67:00:00:02"}
    assert web.mac_label("2c:cf:67:00:00:02", {}) == web.mac_label("2C:CF:67:00:00:01", {}) == "this scanner"
    assert web.mac_label("2c:cf:67:00:00:03", {}) == web.mac_label("b8:27:eb:00:00:01", {}) == "Raspberry Pi"
    assert web.mac_label("5c:aa:bb:01:02:03", {}) is None and web.mac_label("00:00:00:00:00:00", {}) is None


def test_no_interfaces_readable(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "_OWN", {"t": 0, "v": frozenset()})
    assert web.own_macs(str(tmp_path / "missing")) == frozenset()
    assert web.mac_label("2c:cf:67:00:00:02", {}) == "Raspberry Pi"
