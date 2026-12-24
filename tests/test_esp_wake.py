"""A known C5 that stays silent after a reboot is reset once, a new board never."""
import espflash
from receivers.esp_sdr import EspSdrDriver


def test_known_silent_native_board_is_reset_once(monkeypatch):
    d = EspSdrDriver(); d.known = {"AA"}; hits = []
    monkeypatch.setattr(espflash, "probe_sdr", lambda *a, **k: dict(running=False))
    monkeypatch.setattr(EspSdrDriver, "_watchdog_reset", staticmethod(lambda dev: (hits.append(dev), (True, "ok"))[1]))
    d._probe("AA", "/dev/ttyACM0", native=True); d._probe("AA", "/dev/ttyACM1", native=True)
    d._probe("BB", "/dev/ttyACM2", native=True)
    assert hits == ["/dev/ttyACM0"]
