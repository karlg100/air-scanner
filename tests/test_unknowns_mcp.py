"""An assistant's whole route through an unknown signal, over MCP, against a running scanner with a simulated receiver."""
import base64, json, os, socket, subprocess, sys, time, urllib.request

import scanner, unknowns

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_from_unknown_signal_to_classifier(tmp_path, monkeypatch):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    path = str(tmp_path / "a.db"); monkeypatch.setattr(scanner, "DB_PATH", path)
    c = scanner.open_db(); now = time.time()                 # what web.py's background pass does after a minute or two of sweeps
    unknowns.observe(c, "ism433", [dict(kind="unknown_burst", label="Unidentified signal (bursts)", lo=433.9, hi=433.94, center=433.92, confidence="possible",
                                        evidence="", peak_db=20.0, duty=0.5, t0=now - 300, t1=now, chunks=2)]); c.close()
    env = dict(os.environ, AIRSCAN_DB=path, AIRSCAN_SIM="1", AIRSCAN_DRIVERS="sim", AIRSCAN_DISCOVER_S="1", AIRSCAN_MIN_CYCLE_S="1", AIRSCAN_HTTP_PORT=str(port),
               AIRSCAN_PLUGIN_DIR=str(tmp_path / "none"), AIRSCAN_UNKNOWN_EVERY_S="2")
    procs = [subprocess.Popen([sys.executable, os.path.join(ROOT, f)], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for f in ("rxd.py", "web.py")]

    def call(name, **args):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments=args))).encode())
        r = json.load(urllib.request.urlopen(req, timeout=120))["result"]
        return r["isError"], (r["content"][0]["text"] if r["isError"] else json.loads(r["content"][0]["text"])), r["content"]
    try:
        end = time.time() + 60; todo = []
        while time.time() < end and not todo:
            time.sleep(1)
            try: todo = call("list_unknown_signals", state="needs_ai")[1]["signals"]
            except OSError: pass
        assert todo, "the scanner didn't capture the signal by itself"
        assert call("get_status")[1]["unknown_signals"]["needs_ai"] == 1
        k = call("get_unknown_signal", id=todo[0]["id"])[1]; sid = k["captures"][0]["sid"]
        assert k["captures"][0]["features"] and "test_classifier" in k["how_to"]
        err, _, content = call("get_iq_picture", id=sid, cap=0); assert not err and base64.b64decode(content[1]["data"])[:4] == b"\x89PNG"
        rule = dict(name="Test tone", sweep=dict(lo=433.8, hi=434.0))
        t = call("test_classifier", rule=rule, case=k["id"])[1]; assert t["fits"] and "possible" in t["note"]
        err, why, _ = call("save_classifier", rule=dict(rule, iq=dict(modulation="fsk", symbol_rate_kbaud=50)), case=k["id"]); assert err and "doesn't fit" in why
        err, r, _ = call("save_classifier", rule=rule, case=k["id"]); assert not err and r["solved_cases"] == [k["id"]]
        end = time.time() + 40; named = False                   # it takes a few sweeps to classify at all
        while time.time() < end and not named:
            time.sleep(2); air = call("whats_on_the_air", band="ism433", seconds=300)[1]["detections"]
            named = any(d["label"] == "Test tone?" and d["confidence"] == "possible" and d.get("unknown_signal") == k["id"] for d in air)
        assert named, air
        err, again, _ = call("capture_unknown_signal", id=k["id"], seconds=5, n=4); assert not err and len(again["captures"]) == 2 and again["state"] == "solved"
        assert not call("delete_classifier", id=r["id"])[0] and call("list_classifiers")[1]["classifiers"] == []
        assert call("resolve_unknown_signal", id=k["id"], state="dismissed", note="a test")[1]["state"] == "dismissed"
        assert not call("configure_receiver", device="sim0", key="unknown_iq", value=False)[0]
    finally:
        for p in procs: p.terminate()
        for p in procs:
            try: p.wait(15)
            except subprocess.TimeoutExpired: p.kill()
