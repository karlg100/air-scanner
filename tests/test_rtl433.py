"""rtl_433 integration: I/Q streamed from a receiver into rtl_433, decodes stored, detections marked "decoded ✓".

The decode test needs the rtl_433 binary and a recording from the rtl_433_tests project (an Acurite 00275rm sensor).
CI installs and downloads both; locally set AIRSCAN_RTL433 / RTL433_SAMPLE or the test is skipped."""
import os, sys, json, time, sqlite3, importlib
import numpy as np
import pytest

from receivers import rtl433
from receivers.base import Receiver, Caps

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.environ.get("RTL433_SAMPLE", os.path.join(HERE, "data", "acurite_00275rm_ext.cu8"))


class FileRx(Receiver):
    """A receiver that 'streams' a cu8 recording, the way RtlSdrReceiver.stream does from the dongle."""
    def __init__(self, path):
        super().__init__()
        self.b = np.fromfile(path, np.uint8); self.fc = None
        self.caps = Caps(ranges=[(24, 1766)], rates={250000: 250e3, 2400000: 2.4e6}, bw_max=1.9, spectrum="host")

    def tune(self, mhz):
        self.fc = mhz; return mhz

    def stream(self, fc, rate, seconds, chunk=16384):
        raw = (self.b.astype(np.int16) - 128).reshape(-1, 2)
        for i in range(0, len(raw), chunk):
            r = raw[i:i + chunk]
            yield (r[:, 0] + 1j * r[:, 1]).astype(np.complex64), r
        pad = np.zeros((int(0.5 * 250e3), 2), np.int16)              # half a second of silence so rtl_433 flushes
        yield pad[:, 0].astype(np.complex64), pad


def test_cu8_conversion_round_trips():
    raw = np.array([[-128, 127], [0, -1], [5, 6]], np.int16)
    b = np.frombuffer(rtl433.to_cu8(None, raw), np.uint8)
    assert list(b) == [0, 255, 128, 127, 133, 134]
    x = np.array([10 + 20j, -127.5 - 127.5j], np.complex64)
    assert list(np.frombuffer(rtl433.to_cu8(x), np.uint8)) == [138, 148, 0, 0]


def test_own_build_comes_before_the_packaged_one(tmp_path, monkeypatch):
    monkeypatch.delenv("AIRSCAN_RTL433", raising=False)
    own = tmp_path / "rtl_433"; monkeypatch.setattr(rtl433, "OWN", str(own))
    monkeypatch.setattr(rtl433.shutil, "which", lambda n: "/usr/bin/rtl_433")
    assert rtl433.binary() == "/usr/bin/rtl_433"
    own.write_text("#!/bin/sh\n"); own.chmod(0o755)
    assert rtl433.binary() == str(own)
    monkeypatch.setenv("AIRSCAN_RTL433", "/elsewhere")
    assert rtl433.binary() == "/elsewhere"


def test_wide_windows_cover_the_whole_meter_band():
    w = sorted({f for f, _ in rtl433.LISTEN_FAST["ism915"]})
    assert w[0] - 1.2 <= 902 and w[-1] + 1.2 >= 928 and all(b - a <= 2.4001 for a, b in zip(w, w[1:]))
    turns = [f for f, _ in rtl433.LISTEN_FAST["ism915"]]; assert all(911 < f < 919 for f in turns[::2]) and set(turns) == set(w)


def test_listener_registered_for_the_ism_bands():
    import receivers
    receivers.load()
    for b in ("ism433", "ism868", "ism915"):
        assert "rtl_433" in [n for n, _ in receivers.LISTENERS.get(b, [])]


@pytest.mark.skipif(not (rtl433.available() and os.path.exists(SAMPLE)), reason="needs rtl_433 and the rtl_433_tests sample")
def test_rtl433_decodes_a_real_sensor_recording(tmp_path):
    decs = rtl433.listen(FileRx(SAMPLE), "ism433", 1)
    assert any(d.get("model") == "Acurite-00275rm" and d.get("id") == 3253 for d in decs), decs
    d = next(d for d in decs if d.get("model") == "Acurite-00275rm")
    assert abs(d["freq_mhz"] - 433.9) < 0.05 and d["temperature_C"] == pytest.approx(16.7)
    db = sqlite3.connect(tmp_path / "t.db")
    rtl433.store(db, "rtl0", "ism433", decs)
    row = db.execute("SELECT model, dev_id, band, source, data FROM decodes").fetchone()
    assert row[:4] == ("Acurite-00275rm", "3253", "ism433", "rtl_433") and json.loads(row[4])["humidity"] == 23


def test_web_marks_matching_detections_decoded(tmp_path, monkeypatch):
    monkeypatch.setenv("AIRSCAN_DB", str(tmp_path / "w.db"))
    sys.modules.pop("web", None)
    import scanner
    importlib.reload(scanner)
    db = scanner.open_db(); now = time.time()
    db.execute("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", (now - 30, "rtl0", "ism433", "rtl_433", 433.915, "Acurite-00275rm", "3253", -4.0, 20.0,
                                                                  json.dumps({"temperature_C": 16.7, "humidity": 23, "battery_ok": 1})))
    db.execute("INSERT INTO decodes VALUES (?,?,?,?,?,?,?,?,?,?)", (now - 20, "rtl0", "ism433", "rtl_433", 434.4, "Some-Remote", "7", None, None, "{}"))
    db.commit()
    import web
    dets = [dict(kind="known", label="433.92 MHz device (OOK/FSK remote or sensor)", lo=433.88, hi=433.96, center=433.92, confidence="likely", evidence="x")]
    out = web.cross_check_decoded(dets, "ism433", now - 300, now)
    top = out[0]
    assert top["confidence"] == "decoded" and top["label"] == "Acurite-00275rm #3253" and "16.7 °C" in top["evidence"]
    assert any(d["label"] == "Some-Remote #7" and d["confidence"] == "decoded" for d in out)     # decoded but not in the sweeps
    devs = web.decoded_devices("ism433", now - 300, now)
    assert {e["model"] for e in devs} == {"Acurite-00275rm", "Some-Remote"} and devs[0]["model"] == "Some-Remote"
    sys.modules.pop("web", None); importlib.reload(scanner)
