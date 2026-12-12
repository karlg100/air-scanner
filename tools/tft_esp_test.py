import time, tft
out = tft.Output(); touch = tft.Touch(); touch.dev = None
app = tft.App(out, touch)
time.sleep(3)
app.data.run = lambda: None
def dev(stage):
    base = dict(id="esp:5CE6C5", port="/dev/ttyACM0", prompt=True, config=[])
    if stage == 0: return dict(base, name="New ESP32?", summary="new device · tap to identify", details=[["Port", "/dev/ttyACM0"], ["USB", "303a:1001 · Espressif native USB"]], actions=[{"id": "identify"}, {"id": "ignore"}], job=None)
    if stage == 1: return dict(base, name="ESP32-C5", summary="ESP32-C5 · ready to flash ESP-SDR", details=[["Port", "/dev/ttyACM0"], ["USB", "303a:1001 · Espressif native USB"], ["Chip", "ESP32-C5 · 5 GHz + 2.4 GHz receiver"], ["ESP-SDR", "not installed"]], actions=[{"id": "identify"}, {"id": "flash"}, {"id": "ignore"}], job={"state": "done", "msg": "ESP32-C5 · ready to flash"})
    if stage == 2: return dict(base, name="ESP32-C5", summary="flashing 62%", details=[["Port", "/dev/ttyACM0"], ["USB", "303a:1001 · Espressif native USB"], ["Chip", "ESP32-C5 · 5 GHz + 2.4 GHz receiver"]], actions=[], job={"state": "flash", "pct": 62, "msg": "Writing ESP-SDR to the ESP32-C5…"})
    return dict(base, prompt=False, name="ESP32-C5", summary="ESP32-C5 · ESP-SDR running", details=[["Port", "/dev/ttyACM0"], ["Chip", "ESP32-C5"], ["ESP-SDR", "ESP32SDR 6 burst 16380"]], actions=[{"id": "identify"}], job={"state": "done", "msg": "ESP-SDR is running: ESP32SDR 6 burst 16380"})
for st in range(4):
    app.data.hw = {"devices": [dev(st)]}
    if st == 1: app.esp_confirm = False
    app.render()
    print(st, app.panel, [b[1] for b in app.panel_buttons()])
    if st == 1:
        app.do(("esp_askflash",)); app.render(); print("confirm", [b[1] for b in app.panel_buttons()])
        app.esp_confirm = False
