"""The RTL-SDR plugin against a fake librtlsdr (tests/fake_librtlsdr.c), so the ctypes binding, discovery, tuning, gain
and the host-side spectrum are all exercised without a dongle."""
import os, shutil, subprocess
import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.fixture(scope="module")
def fakelib(tmp_path_factory):
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc: pytest.skip("no C compiler")
    out = tmp_path_factory.mktemp("rtl") / "libfakertlsdr.so"
    subprocess.run([cc, "-shared", "-fPIC", "-O1", "-o", str(out), os.path.join(HERE, "fake_librtlsdr.c"), "-lm"], check=True)
    return str(out)


@pytest.fixture
def rtl(fakelib, monkeypatch, tmp_path):
    monkeypatch.setenv("AIRSCAN_LIBRTLSDR", fakelib)
    import receivers.usbutil as U
    monkeypatch.setattr(U, "SYS", str(tmp_path))                 # no sysfs: the driver trusts librtlsdr's list
    import receivers.rtlsdr as R
    R._Lib._lib = R._Lib._error = None
    yield R
    R._Lib._lib = R._Lib._error = None


def test_discovers_and_opens(rtl):
    d = rtl.RtlSdrDriver()
    cands = d.discover()
    assert len(cands) == 1 and cands[0].state == "ready" and cands[0].key == "sn00000001"
    rx = d.open(cands[0], {"gain": 33})
    try:
        assert rx.tuner == 5 and rx.caps.ranges == [(24, 1766)] and rx.caps.spectrum == "host"
        assert rx.gain == 32.8                                    # the nearest gain the tuner has (32.8 or 33.8)
        assert rx.caps.covers(433, 435) and not rx.caps.covers(2400, 2500)
    finally:
        rx.close()


def test_spectrum_and_capture_find_the_carrier(rtl):
    d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {})
    try:
        ax, m, mx, n = rx.spectrum(433.5, 60, bw=1.92, res=0.005)
        assert abs(ax[np.argmax(mx)] - 433.92) < 0.01 and n > 10
        assert ax.min() >= 433.5 - 0.96 - 1e-6 and ax.max() <= 433.5 + 0.96 + 1e-6
        x, fs, raw = rx.capture_iq(433.8, 2400000, 8192)
        assert len(x) == 8192 and fs == 2.4e6 and raw.dtype == np.int16
        f = np.fft.fftshift(np.fft.fftfreq(len(x), 1 / fs)); P = np.abs(np.fft.fftshift(np.fft.fft(x)))
        assert abs(433.8 + f[P.argmax()] / 1e6 - 433.92) < 0.002
    finally:
        rx.close()


def test_two_dongles_with_the_same_serial_get_distinct_keys(rtl, monkeypatch):
    monkeypatch.setenv("FAKE_RTL_COUNT", "2")
    keys = [c.key for c in rtl.RtlSdrDriver().discover()]
    assert len(set(keys)) == 2


def test_missing_library_is_reported_not_fatal(monkeypatch, tmp_path):
    import receivers.rtlsdr as R
    monkeypatch.setenv("AIRSCAN_LIBRTLSDR", str(tmp_path / "nope.so"))
    R._Lib._lib = R._Lib._error = None
    try:
        assert R.RtlSdrDriver().discover() == []                 # nothing on USB either: nothing to show
    finally:
        R._Lib._lib = R._Lib._error = None


def test_blog_v4_covers_hf(rtl, monkeypatch):
    monkeypatch.setenv("FAKE_RTL_V4", "1")
    d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {})
    try:
        assert rx.v4 and rx.hf and rx.caps.ranges == [(0.5, 1766)] and "V4" in rx.caps.chip
        assert rx.tune(10.0) == 10.0 and "V4 HF on" in rx.info
        assert ["HF", "built in (V4), 0.5–28.8 MHz"] in rx.status()
    finally:
        rx.close()


def test_upconverter_shifts_tuning_and_range(rtl):
    d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {"upconverter_mhz": 125})
    try:
        assert rx.caps.ranges == [(0.1, 65.0)]
        # the fake dongle's carrier is at 433.92 MHz on its input: with +125 MHz that is 308.92 MHz on the air
        ax, m, mx, n = rx.spectrum(308.5, 60, bw=1.92, res=0.005)
        assert abs(ax[np.argmax(mx)] - 308.92) < 0.01
        notes = rx.configure({"upconverter_mhz": 0})
        assert rx.caps.ranges == [(24, 1766)] and notes and "covers 24–1766" in notes[0]
    finally:
        rx.close()


def test_stream_has_no_gaps_and_ends_on_time(rtl):
    d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {})
    try:
        for chunk, seconds in ((131072, 1.0), (8192, 0.2), (589824, 0.6)):
            out = [raw for _, raw in rx.stream(100.0, 2400000, seconds, chunk=chunk)]
            assert {len(r) for r in out[:-1]} == {chunk} and seconds * 2.4e6 <= sum(len(r) for r in out) < seconds * 2.4e6 + 32768 + 256
            v = np.concatenate(out); n = v[:, 0].astype(int) | v[:, 1].astype(int) << 8
            assert not np.any((np.diff(n) - 1) % 65536)
        g = rx.stream(100.0, 2400000, 3600); x, raw = next(g); g.close()      # stopped in the middle, and the dongle works on
        assert x.dtype == np.complex64 and x[5] == (raw[5, 0] - 128.0) + 1j * (raw[5, 1] - 128.0) and len(rx.capture_iq(433.8, 2400000, 8192)[0]) == 8192
    finally:
        rx.close()


def test_unplugged_during_a_stream(rtl, monkeypatch):
    from receivers.base import DeviceGone
    monkeypatch.setenv("FAKE_RTL_UNPLUG", "9"); d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {})
    try:
        with pytest.raises(DeviceGone): list(rx.stream(100.0, 2400000, 3600))
    finally:
        rx.close()


def test_a_refused_setting_is_tried_again(rtl, monkeypatch):
    d = rtl.RtlSdrDriver(); rx = d.open(d.discover()[0], {"gain": 20.7})
    try:
        monkeypatch.setenv("FAKE_RTL_FLAKY", "2"); rx.set_gain(32.8); assert rx.gain == 32.8
        monkeypatch.setenv("FAKE_RTL_FLAKY", "9")
        with pytest.raises(RuntimeError): rx.set_gain(20.7)
        assert rx.gain == 32.8
    finally:
        rx.close()
