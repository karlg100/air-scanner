#!/usr/bin/env python3
"""Make the README's screenshots of the web page from made-up data (tools/demo_db.py), so nobody's networks are in them.

  pip install playwright && playwright install chromium
  python3 tools/screenshots.py [--out docs/images]
"""
import argparse, os, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
SHOTS = [   # file, address, width, height, colour scheme, script to run first
    ("overview.png", "#band-wifi", 1440, 860, "dark", ""),
    ("bands.png", "#band-wifi", 1440, 860, "dark", "openBands()"),
    ("antenna.png", "#band-fm", 1440, 860, "dark", "openAnt('rtl')"),
    ("wifi5.png", "#band-wifi5", 1440, 860, "light", ""),
    ("iq-capture.png", "#band-wifi", 1440, 860, "dark", "document.querySelector('#iqbox .iqh').click(); setTimeout(() => document.querySelector('#iqbox .iqs[data-id]').scrollIntoView(), 800)"),
    ("decoded.png", "#decoded", 1440, 1000, "dark", ""),
    ("scan-time.png", "#band-fm", 1440, 860, "dark", "document.querySelector('#timebtn').click()"),
    ("walkies.png", "#walkies", 1440, 860, "dark", ""),
    ("pictures.png", "#pictures", 1440, 860, "light", ""),
    ("phone.png", "#band-wifi", 390, 844, "dark", ""),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "images")); ap.add_argument("--port", type=int, default=8098); ap.add_argument("--browser", help="a Chrome or Chromium to use instead of Playwright's own")
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    url = f"http://127.0.0.1:{a.port}/"
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "airscan.db"); procs = []
        try:
            demo = subprocess.Popen([sys.executable, os.path.join(HERE, "demo_db.py"), db, "--hours", "2", "--live"], stdout=subprocess.PIPE, text=True)
            procs.append(demo); demo.stdout.readline()                   # it says so when the database is ready
            procs.append(subprocess.Popen([sys.executable, os.path.join(ROOT, "web.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                          env=dict(os.environ, AIRSCAN_DB=db, AIRSCAN_HTTP_PORT=str(a.port), AIRSCAN_DRIVERS="sim")))
            for _ in range(40):
                try: urllib.request.urlopen(url, timeout=2).read(); break
                except OSError: time.sleep(0.5)
            with sync_playwright() as p:
                b = p.chromium.launch(executable_path=a.browser)
                for name, path, w, h, scheme, script in SHOTS:
                    pg = b.new_page(viewport={"width": w, "height": h}, color_scheme=scheme, device_scale_factor=2)
                    pg.goto(url + path); pg.wait_for_timeout(5000)
                    if script: pg.evaluate(script); pg.wait_for_timeout(2000)
                    pg.screenshot(path=os.path.join(a.out, name)); pg.close(); print(name)
                b.close()
        finally:
            for pr in reversed(procs): pr.terminate(); pr.wait()


if __name__ == "__main__":
    main()
