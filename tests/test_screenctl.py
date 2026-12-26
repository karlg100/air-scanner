"""The touchscreen card's display detection and screen switch (screenctl), against a fake sysfs tree."""
import importlib
import os


def fake_tree(root, fbs, backlight=True):
    for i, name in enumerate(fbs):
        d = root / f"sys/class/graphics/fb{i}"; d.mkdir(parents=True)
        (d / "name").write_text(name + "\n"); (d / "virtual_size").write_text("480,320\n")
    if backlight:
        b = root / "sys/class/backlight/soc:backlight"; b.mkdir(parents=True)
        (b / "bl_power").write_text("0\n")


def load(monkeypatch, root):
    monkeypatch.setenv("AIRSCAN_SYSFS_ROOT", str(root)); monkeypatch.setenv("AIRSCAN_TFT_BL_GPIO", "")
    import screenctl
    return importlib.reload(screenctl)


def test_finds_the_pitft_whatever_its_number(tmp_path, monkeypatch):
    fake_tree(tmp_path, ["fb_hx8357d"])                         # alone: fb0 (how the Pi came up after a reboot)
    S = load(monkeypatch, tmp_path)
    assert S.find_fb() == dict(dev="/dev/fb0", name="fb_hx8357d", size="480×320")
    t2 = tmp_path / "b"; fake_tree(t2, ["vc4drmfb", "fb_hx8357d"])   # behind the HDMI framebuffer: fb1
    S = load(monkeypatch, t2)
    assert S.find_fb()["dev"] == "/dev/fb1"
    t3 = tmp_path / "c"; fake_tree(t3, ["vc4drmfb"], backlight=False)
    S = load(monkeypatch, t3)
    assert S.find_fb() is None and S.screen_on() is None


def test_screen_switch(tmp_path, monkeypatch):
    fake_tree(tmp_path, ["fb_hx8357d"])
    S = load(monkeypatch, tmp_path)
    bl = tmp_path / "sys/class/backlight/soc:backlight/bl_power"
    assert S.screen_on() is True
    assert S.set_screen(False) == {"soc:backlight": True} and bl.read_text() == "1" and S.screen_on() is False
    assert S.set_screen(True) == {"soc:backlight": True} and bl.read_text() == "0" and S.screen_on() is True
    monkeypatch.setenv("AIRSCAN_SYSFS_ROOT", "")


def test_dark_follows_the_backlight(tmp_path, monkeypatch):
    fake_tree(tmp_path, ["fb_hx8357d"])
    S = load(monkeypatch, tmp_path)
    assert S.dark() is False
    S.set_screen(False); assert S.dark() is True
    S = load(monkeypatch, tmp_path / "nothing"); assert S.dark() is None
    monkeypatch.setenv("AIRSCAN_SYSFS_ROOT", "")


def test_hold_ends_by_itself_and_ignores_leftovers(tmp_path, monkeypatch):
    import screenctl as S
    now = [1000.0]; monkeypatch.setattr(S.time, "monotonic", lambda: now[0]); d = str(tmp_path)
    assert not S.held(d)
    S.hold(d, "rtl0", 15); assert S.held(d)
    now[0] += 16; assert not S.held(d)                          # the scanner died: the screen comes back
    S.hold(d, "rtl0", 15); S.release(d, "rtl0"); assert not S.held(d); S.release(d, "rtl0")
    S.hold(d, "rtl0", 15); now[0] = 5.0; assert not S.held(d)           # rebooted since: monotonic time started again
    (tmp_path / "screen_hold.rtl0").write_text("rubbish"); assert not S.held(d)


def test_each_receiver_has_its_own_hold(tmp_path):
    import screenctl as S
    d = str(tmp_path); S.hold(d, "rtl0", 15); S.hold(d, "rtl1", 15)
    S.release(d, "rtl0"); assert S.held(d)                      # the other one is still listening
    S.release(d, "rtl1"); assert not S.held(d)


def test_listening_holds_the_screen_only_where_it_disturbs(tmp_path, monkeypatch):
    import types
    import scanner
    monkeypatch.setattr(scanner, "DB_PATH", str(tmp_path / "a.db")); monkeypatch.setattr(scanner, "HUSH_LEAD_S", 0)
    seen = {}
    for band, want in (("ism433", True), ("ism315", True), ("sec345", True), ("ism915", False)):
        db = scanner.open_db()
        w = types.SimpleNamespace(settings=dict(listen_s=1, listen_every_s=0), listen_state=dict(i=0, last=-1e9), db=db, dev="rtl0",
                                  rx=types.SimpleNamespace(gain=None, caps=types.SimpleNamespace(bw_max=2), set_bandwidth=lambda b: None))
        def fn(rx, b, secs): seen[b] = scanner.screenctl.held(str(tmp_path)); return []
        monkeypatch.setitem(scanner.receivers.LISTENERS, band, [("x", fn)])
        scanner.Worker.listen(w, [band])
        assert seen[band] is want and not scanner.screenctl.held(str(tmp_path))


def test_touchscreen_app_keeps_quiet(tmp_path, monkeypatch):
    import types
    import pytest
    pytest.importorskip("pygame")
    import tft
    monkeypatch.setattr(tft, "DATA_DIR", str(tmp_path)); now = [1000.0]
    monkeypatch.setattr(tft, "time", types.SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0]))
    held, dark = [False], [False]
    monkeypatch.setattr(tft.screenctl, "held", lambda d: held[0]); monkeypatch.setattr(tft.screenctl, "dark", lambda: dark[0])
    a = types.SimpleNamespace(press=None, t_touch=-1e9, t_quiet=-1e9, quiet=False)
    def quiet(): now[0] += 1; return tft.App.keep_quiet(a)
    assert not quiet()
    held[0] = True; assert quiet()
    a.t_touch = now[0]; assert not quiet()                      # a touch wins
    now[0] += 20; assert quiet()
    held[0] = False; dark[0] = True; assert quiet()
    dark[0] = False; assert not quiet()


def test_every_width_of_view_gets_its_frequency_ticks():
    """The whole 5 GHz band is 745 MHz wide, which once had no tick step: the screen program crashed on every start."""
    import types, pytest
    pytest.importorskip("pygame")
    import tft
    for span in (0.5, 20, 110, 690, 745, 1700, 6000):
        labels = []
        a = types.SimpleNamespace(fx=lambda f, win, rect: f, text=lambda lab, *rest: labels.append(lab), f_s=None)
        tft.App.draw_freq_axis(a, {}, (5150, 5150 + span), types.SimpleNamespace(bottom=0))
        assert 2 <= len(labels) <= 8, span
