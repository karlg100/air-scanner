#!/usr/bin/env python3
"""Regenerate the README screenshots from a saved API snapshot (no Pi needed).

  python3 tools/api_snapshot.py snap.json          # on the Pi: save every API response the page needs
  python3 tools/screenshots.py snap.json [--out docs/images] [--no-blur]

Needs Python Playwright with Chromium (pip install playwright && playwright install chromium) and, for the touchscreen
image, pygame. The browser clock is set to the snapshot's time so "last 1 h" means the same hour. Neighbours' network
names and MAC addresses are replaced with placeholders (Network-A, 02:00:00:…), and the Bluetooth list and tooltips
are blurred, unless --raw.
"""
import argparse, hashlib, json, os, re, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from snapshot_server import make_handler  # noqa: E402

BLUR = """
.nettbl td.ssid, .nettbl td:nth-child(2), #ble td, #ble li, .iqs td span.mono, .tip { filter: blur(4px); }
"""


def anonymise(snap):
    """Replace every SSID the radio heard with Network-A, -B, ... and every MAC address with a stable fake one."""
    ssids = set()
    for n in snap.get("/api/modem", {}).get("networks", []):
        if n.get("ssid"): ssids.add(n["ssid"])
    txt = json.dumps(snap)
    for i, name in enumerate(sorted(ssids, key=len, reverse=True)):
        tag = "Network-" + (chr(65 + i) if i < 26 else str(i))
        txt = txt.replace(json.dumps(name)[1:-1], tag)
    def fake(m):
        h = hashlib.sha1(m.group(0).lower().encode()).hexdigest()
        return "02:00:00:" + ":".join(h[i:i + 2] for i in (0, 2, 4))
    txt = re.sub(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b", fake, txt)
    return json.loads(txt)


def snapshot_time(snap):
    t = [b.get("last_ts") for b in snap.get("/api/meta", {}).get("bands", {}).values() if b.get("last_ts")]
    return max(t) if t else time.time()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot"); ap.add_argument("--out", default=os.path.join(ROOT, "docs", "images"))
    ap.add_argument("--raw", action="store_true", help="no anonymising or blurring"); ap.add_argument("--port", type=int, default=8099)
    a = ap.parse_args()
    a.no_blur = a.raw
    snap = json.load(open(a.snapshot)); os.makedirs(a.out, exist_ok=True)
    if not a.raw: snap = anonymise(snap)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(snap, os.path.join(ROOT, "index.html")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{a.port}/"
    t_snap = snapshot_time(snap) + 5
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()

        def page(bands, **ctx):
            c = b.new_context(**ctx)
            pg = c.new_page()
            pg.clock.install(time=t_snap)
            pg.add_init_script(f"localStorage.setItem('airscan.bands', JSON.stringify({json.dumps(bands)}))")
            return pg

        def shot_el(pg, sel, name, max_h):
            r = pg.evaluate(f"(() => {{ const r = document.querySelector('{sel}').getBoundingClientRect(); "
                            "return {x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height}; })()")
            pg.screenshot(path=os.path.join(a.out, name), full_page=True,
                          clip=dict(x=r["x"], y=r["y"], width=r["w"], height=min(r["h"], max_h)))

        def settle(pg):
            pg.wait_for_timeout(4500)
            if not a.no_blur: pg.add_style_tag(content=BLUR)
            pg.wait_for_timeout(300)

        # 1. overview: bar, hardware, 2.4 GHz spectrum + waterfall
        pg = page(["wifi", "wifi5"], viewport={"width": 1440, "height": 1000}, device_scale_factor=1.5)
        pg.goto(url); settle(pg)
        pg.screenshot(path=os.path.join(a.out, "overview.png"))
        # 2. 5 GHz section
        shot_el(pg, "#panel-wifi5", "wifi5.png", 900)
        # 3. what's on the air (2.4 GHz)
        shot_el(pg, "#panel-air", "on-the-air.png", 950)
        pg.context.close()
        # 4. full screen 5 GHz with an I/Q capture result open
        pg = page(["wifi", "wifi5"], viewport={"width": 1440, "height": 900}, device_scale_factor=1.5)
        pg.goto(url + "#full-wifi5"); settle(pg)
        pg.screenshot(path=os.path.join(a.out, "fullscreen-5ghz.png"))
        pg.context.close()
        pg = page(["wifi"], viewport={"width": 1100, "height": 900}, device_scale_factor=1.5)
        pg.goto(url); settle(pg)
        heads = pg.locator('.iqbox[data-band="wifi"] .iqs[data-id] .iqh')
        if heads.count():
            heads.first.click(); pg.wait_for_timeout(1500)
            shot_el(pg, '.iqbox[data-band="wifi"] .iqs[data-id]', "iq-capture.png", 1100)
        pg.context.close()
        # 5. phone
        pg = page(["wifi"], **p.devices["iPhone 13"])
        pg.goto(url); settle(pg)
        pg.screenshot(path=os.path.join(a.out, "phone.png"))
        pg.context.close()
        b.close()
    # 6. touchscreen (tft.py renders a PNG instead of /dev/fb1)
    try:
        env = dict(os.environ, AIRSCAN_API=url, AIRSCAN_TFT_OUT="png:" + os.path.join(a.out, "touchscreen"), AIRSCAN_TFT_WAIT="4",
                   SDL_VIDEODRIVER="dummy", AIRSCAN_DATA=os.path.join(a.out, ".tftdata"))
        subprocess.run([sys.executable, os.path.join(ROOT, "tft.py")], env=env, timeout=60, check=False)
    except Exception as e:
        print("touchscreen image skipped:", e)
    srv.shutdown()
    print("images in", a.out, ":", sorted(f for f in os.listdir(a.out) if f.endswith(".png")))


if __name__ == "__main__":
    main()
