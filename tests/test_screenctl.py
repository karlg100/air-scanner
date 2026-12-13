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
