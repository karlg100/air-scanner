"""Weak streams are amplified for rtl_433 (it ignores pulses only a few 8-bit steps high); loud ones are left alone."""
import numpy as np
from receivers import rtl433


def noise(rms, n=65536):
    r = np.random.default_rng(1)
    return (r.normal(0, rms, n) + 1j * r.normal(0, rms, n)).astype(np.complex64)


def test_weak_stream_scaled_to_target():
    x = noise(1.5); g = rtl433.scale_for(x)
    assert 7 < g < 9
    out = np.frombuffer(rtl433.to_cu8(x * g), np.uint8).astype(float) - 127.5
    assert 10 < out.std() < 14


def test_loud_or_empty_stream_untouched():
    assert rtl433.scale_for(noise(20)) == 1.0
    assert rtl433.scale_for(np.zeros(0, np.complex64)) == 1.0


def test_wide_windows_only_on_a_fast_pi(monkeypatch):
    for m, want in (("Raspberry Pi 5 Model B Rev 1.0", True), ("Raspberry Pi 3 Model B Rev 1.2", False), ("", False)):
        monkeypatch.setattr(rtl433.usbutil, "pi_model", lambda m=m: m); assert rtl433.fast() is want
