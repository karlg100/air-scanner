#!/usr/bin/env python3
"""Serve the web page against a saved API snapshot (from tools/api_snapshot.py), for screenshots and UI work without a Pi.

  python3 tools/snapshot_server.py SNAPSHOT.json [--port 8099] [--html index.html]

GET /api/... returns the snapshot's response for that path (keyed by path, path|band or path|id); POSTs are accepted
and ignored. Pair it with a browser whose clock is set to the snapshot's time (tools/screenshots.py does that).
"""
import argparse, json, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_handler(snap, html):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def out(self, body, ct="application/json"):
            b = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path in ("/", "/index.html"):
                return self.out(open(html, "rb").read(), "text/html; charset=utf-8")
            if u.path == "/api/spectrum_at":
                return self.out(snap.get(f"/api/latest|{q.get('band')}", {}))
            for k in (f"{u.path}|{q.get('band')}", f"{u.path}|{q.get('id')}", u.path):
                if k in snap:
                    return self.out(snap[k])
            return self.out({})

        def do_POST(self):
            self.out({"ok": True, "note": "snapshot server: changes are ignored"})
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot"); ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--html", default=os.path.join(ROOT, "index.html"))
    a = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(json.load(open(a.snapshot)), a.html)).serve_forever()


if __name__ == "__main__":
    main()
