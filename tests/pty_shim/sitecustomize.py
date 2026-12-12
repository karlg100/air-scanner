# Test-only: a pseudo-terminal can't set DTR/RTS, so make pyserial ignore those ioctls (the emulated ESP-SDR board
# in tests/esp_emulator.py runs on a pty). Put this directory on PYTHONPATH to use it.
try:
    import serial.serialposix as _sp

    def _quiet(fn):
        def wrap(self, *a, **k):
            try: return fn(self, *a, **k)
            except OSError: return None
        return wrap

    for _name in ("_update_dtr_state", "_update_rts_state", "_update_break_state"):
        if hasattr(_sp.Serial, _name): setattr(_sp.Serial, _name, _quiet(getattr(_sp.Serial, _name)))
except Exception:
    pass
