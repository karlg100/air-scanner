"""The MCP server: protocol handling, and end to end against a running scanner (simulated receiver, real web server)
over both Streamable HTTP (/mcp) and stdio."""
import os, sys, json, time, socket, subprocess, urllib.request, urllib.error
import pytest

import mcp_server as M

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)


def test_protocol_basics():
    r = M.handle(dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={})))["result"]
    assert r["protocolVersion"] == "2025-06-18" and "tools" in r["capabilities"] and r["serverInfo"]["name"] == "air-scanner"
    assert M.handle(dict(jsonrpc="2.0", method="notifications/initialized")) is None
    assert M.handle(dict(jsonrpc="2.0", id=2, method="ping"))["result"] == {}
    assert M.handle(dict(jsonrpc="2.0", id=3, method="nope"))["error"]["code"] == -32601
    assert M.handle(dict(jsonrpc="2.0", id=4, method="tools/call", params=dict(name="nope")))["error"]["code"] == -32602
    assert M.handle_http(b"{not json")[0] == 400
    assert M.handle_http(b'{"jsonrpc":"2.0","method":"notifications/initialized"}') == (202, None)


def test_every_tool_has_a_usable_schema():
    tools = M.handle(dict(jsonrpc="2.0", id=1, method="tools/list"))["result"]["tools"]
    names = {t["name"] for t in tools}
    # everything the web page can do
    assert {"get_status", "get_hardware", "whats_on_the_air", "get_spectrum", "list_wifi_networks", "capture_iq", "set_scan_mode",
            "configure_receiver", "assign_band", "hardware_action", "quiet_pi_radio", "label_network", "add_event", "delete_event"} <= names
    for t in tools:
        s = t["inputSchema"]
        assert s["type"] == "object" and set(s.get("required", [])) <= set(s["properties"]), t["name"]
        assert t["description"] and t["annotations"]["readOnlyHint"] in (True, False)
    writes = {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}
    assert {"hardware_action", "quiet_pi_radio", "capture_iq", "configure_receiver"} <= writes and "get_status" not in writes


def test_unreachable_web_server_is_a_tool_error(monkeypatch):
    monkeypatch.setattr(M, "BASE", "http://127.0.0.1:9")
    r = M.handle(dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name="get_status", arguments={})))["result"]
    assert r["isError"] and "isn't reachable" in r["content"][0]["text"]


def test_whats_on_the_air_handles_both_decoded_shapes(monkeypatch):
    # Wi-Fi/Zigbee detections carry decoded=True/False; rtl_433 ones carry a list of devices
    dets = [dict(label="Wi-Fi ch 6", lo=2426, hi=2448, confidence="high", decoded=True),
            dict(label="Zigbee?", lo=2424, hi=2426, confidence="possible", decoded=False),
            dict(label="Acurite", lo=433.9, hi=433.94, confidence="decoded", decoded=[dict(model="Acurite-Tower", id=1, brief="21.3 C", n=3)])]
    monkeypatch.setattr(M, "api", lambda *a, **k: dict(detections=dets, floor=-90, sweeps=10))
    out = M.TOOLS["whats_on_the_air"]["fn"](dict(band="wifi"))["detections"]
    assert out[0]["packet_confirmed"] is True and out[1]["packet_confirmed"] is False
    assert out[2]["decoded"][0]["model"] == "Acurite-Tower"


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def test_end_to_end_against_a_running_scanner(tmp_path):
    port = _free_port()
    env = dict(os.environ, AIRSCAN_DB=str(tmp_path / "a.db"), AIRSCAN_SIM="1", AIRSCAN_DRIVERS="sim", AIRSCAN_DISCOVER_S="1",
               AIRSCAN_MIN_CYCLE_S="1", AIRSCAN_HTTP_PORT=str(port), AIRSCAN_PLUGIN_DIR=str(tmp_path / "none"))
    procs = [subprocess.Popen([sys.executable, os.path.join(ROOT, f)], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for f in ("rxd.py", "web.py")]
    url = f"http://127.0.0.1:{port}/mcp"

    def rpc(method, params=None, headers=None):
        req = urllib.request.Request(url, data=json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params or {})).encode(),
                                     method="POST", headers={"Content-Type": "application/json", **(headers or {})})
        return json.load(urllib.request.urlopen(req, timeout=120))

    def call(name, **args):
        r = rpc("tools/call", dict(name=name, arguments=args))["result"]
        return r["isError"], json.loads(r["content"][0]["text"]) if not r["isError"] else r["content"][0]["text"]
    try:
        end = time.time() + 40
        while time.time() < end:
            try:
                err, st = call("get_status")
                if not err and (st["receivers"].get("sim0") or {}).get("state") == "ok" and st.get("last_sweep"): break
            except (urllib.error.URLError, ConnectionError, KeyError):
                pass
            time.sleep(1)
        else:
            pytest.fail("the scanner didn't come up")
        assert st["band_assignment"]["ism433"] == "sim0"
        time.sleep(4)
        err, air = call("whats_on_the_air", band="ism433", seconds=300)
        assert not err and any("433.92" in d["label"] for d in air["detections"])
        err, sp = call("get_spectrum", band="ism433", points=30)
        assert not err and abs(sp["peaks"][0]["freq_mhz"] - 433.92) < 0.02 and len(sp["trace"]) == 30
        err, ev = call("add_event", text="kettle on"); assert not err and ev["source"] == "ai"
        assert call("delete_event", id=ev["id"]) == (False, {"ok": True})
        err, msg = call("configure_receiver", device="sim0", key="gain", value=999); assert err and "0–50" in msg
        err, msg = call("hardware_action", device="sim0", action="flash"); assert err and "confirmation" in msg
        err, fm = call("set_scan_mode", mode="focus", lo=433.85, hi=434.0); assert not err and fm["device"] == "sim0"
        call("set_scan_mode", mode="full")
        err, iq = call("capture_iq", lo=433.90, hi=433.95, n=4, seconds=4)
        assert not err and iq["captures"] >= 1 and len(json.dumps(iq)) < 20000 and "img_spectrogram" not in iq
        err, dm = call("demodulate", id=iq["id"]); assert not err and dm["mode"] and dm["envelope_trace"], dm
        err, sm = call("get_iq_samples", id=iq["id"], max_samples=64); assert not err and len(sm["iq"]) == sm["samples"] <= 64
        err, vs = call("get_video_still", mhz=5865)                  # the simulated receiver sends no video there
        assert not err and vs["still"]["found"] is False and "no TV lines" in vs["still"]["why"] and "_image" not in vs, vs
        err, msg = call("demodulate", id="nope"); assert err and "bad capture id" in msg
        with pytest.raises(urllib.error.HTTPError) as e:
            rpc("ping", headers={"Origin": "http://evil.example"})
        assert e.value.code == 403
        out = subprocess.run([sys.executable, os.path.join(ROOT, "mcp_server.py")], env=dict(env, AIRSCAN_URL=f"http://127.0.0.1:{port}"),
                             capture_output=True, text=True, timeout=60,
                             input='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                                   '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_scan_mode","arguments":{}}}\n').stdout.splitlines()
        assert [json.loads(l)["id"] for l in out] == [1, 2] and json.loads(json.loads(out[1])["result"]["content"][0]["text"])["mode"] == "full"

        # the hardware list says what each receiver can tune
        hw = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hw?force=1", timeout=30))
        sim = next(d for d in hw["devices"] if d["id"] == "sim0")
        assert sim["ranges"] == [[24, 6000]] and sim["range_label"] == "24–6000 MHz"
        det = dict(map(tuple, sim["details"]))
        assert det["Can scan"] == "24–6000 MHz" and det["Bands it can sweep"].split(" bands: ")[1].startswith("Survey (1)") and "Sensors, remotes and meters (5)" in det["Bands it can sweep"] and "Receives" not in det
        assert all(o["range"].endswith(" MHz") for o in next(c for c in sim["config"] if c["type"] == "pills")["options"])
        err, h = call("get_hardware"); assert next(d for d in h["devices"] if d["id"] == "sim0")["can_scan_mhz"] == [[24, 6000]]

        # audio: play the simulated FM station at 98.5 MHz; the browser stream carries its 1 kHz tone
        def jpost(u, b):
            return json.load(urllib.request.urlopen(urllib.request.Request(u, data=json.dumps(b).encode(), method="POST",
                                                                          headers={"Content-Type": "application/json"}), timeout=30))
        st = jpost(f"http://127.0.0.1:{port}/api/audio/start", dict(mhz=98.5, mode="auto"))
        assert st["mode"] == "wfm" and st["rx"] == "sim0" and st["fs"] == 31250
        resp = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audio/stream?id={st['id']}", timeout=60)
        assert resp.headers["X-Audio-Rate"] == "31250"
        pcm = b""
        while len(pcm) < 31250 * 2 * 2: pcm += resp.read(8192)                 # two seconds
        resp.close()
        import numpy as np
        a = np.frombuffer(pcm[:len(pcm) // 2 * 2], "<i2").astype(float)[31250:]
        S = np.abs(np.fft.rfft(a * np.hanning(len(a)))); f = np.fft.rfftfreq(len(a), 1 / 31250); S[f < 100] = 0
        assert abs(f[np.argmax(S)] - 1000) < 30, f[np.argmax(S)]
        a_st = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audio", timeout=30))
        assert a_st["active"] and a_st["state"]["state"] == "playing" and a_st["state"]["rx"] == "sim0"
        jpost(f"http://127.0.0.1:{port}/api/audio/stop", dict(id=st["id"]))
        with pytest.raises(urllib.error.HTTPError):
            jpost(f"http://127.0.0.1:{port}/api/audio/start", dict(mhz=9000))      # nothing here tunes 9 GHz

        # scheduled recordings: a one-off raw I/Q recording that's already due (ends ~12 s from now) is started by the
        # supervisor, holds the receiver against the Listen button, and lands in data/baseband
        r = jpost(f"http://127.0.0.1:{port}/api/recordings", dict(label="Test pass", mhz=137.9, mode="iq", minutes=1, at=time.time() - 48))
        assert r["id"] and r["mode"] == "iq"
        rec = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/recordings", timeout=30))
        assert rec["recordings"][0]["label"] == "Test pass" and any(p["decoder"] == "wefax" for p in rec["presets"])
        for _ in range(40):
            a_st = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/audio", timeout=30))
            if a_st["active"] and (a_st["state"] or {}).get("state") == "recording": break
            time.sleep(0.5)
        assert a_st["request"]["kind"] == "rec" and a_st["state"]["mode"] == "iq", a_st
        with pytest.raises(urllib.error.HTTPError) as e:
            jpost(f"http://127.0.0.1:{port}/api/audio/start", dict(mhz=98.5))
        assert "recording is running" in e.value.read().decode()
        for _ in range(60):
            bb = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/baseband", timeout=30))["recordings"]
            if bb and bb[0]["state"] == "recorded": break
            time.sleep(0.5)
        assert bb[0]["state"] == "recorded" and bb[0]["bytes"] > 250000 and bb[0]["kept"] and bb[0]["fs"] == 250000, bb
        raw = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/baseband/file?file={bb[0]['file']}", timeout=30).read()
        assert len(raw) == bb[0]["bytes"]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/baseband/file?file=../a.db", timeout=30)
        jpost(f"http://127.0.0.1:{port}/api/recordings/delete", dict(id=r["id"]))
        st_ = jpost(f"http://127.0.0.1:{port}/api/station", dict(lat=10.0, lon=20.0, sats=True, min_el=30))
        assert st_ == dict(lat=10.0, lon=20.0, sats=True, min_el=30.0)
        assert json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/pictures", timeout=30)) == dict(pictures=[])
        jpost(f"http://127.0.0.1:{port}/api/station", dict(sats=False))

        # the Media page: every place sound/pictures/video can be, which receiver tunes it, and what's been heard
        med = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/media", timeout=30))
        fm = next(p for p in med["places"] if p["label"] == "FM station")
        assert fm["receivers"] == ["sim0"] and "fm" in fm["bands"] and fm["playable"] and isinstance(med["heard"], list)
        assert any(p["type"] == "video" and not p["playable"] for p in med["places"])

        # custom ranges: added through MCP, picked up by the scanner process, summarised, then deleted
        err, r = call("add_scan_range", label="Baby monitor", lo=462.0, hi=463.5, receiver="sim0"); assert not err and r["band"]["key"] == "u1", r
        err, msg = call("add_scan_range", label="Too high", lo=9000, hi=9100); assert err and "no receiver" in msg
        err, msg = call("add_scan_range", label="Backwards", lo=463, hi=462); assert err and "lo < hi" in msg
        err, b = call("list_bands"); assert b["u1"]["custom"] and b["u1"]["swept_by"] == "sim0" and "sim0" in b["u1"]["receivers_that_can"]
        for _ in range(60):
            err, ov = call("get_band_overview", seconds=600)
            card = next((c for c in ov["cards"] if c["id"] == "u1"), None)
            if card and card["sweeps"] >= 3: break
            time.sleep(0.5)
        assert card and card["sweeps"] >= 3 and card["receiver"] == "sim0" and card["custom"] and "spark" not in card, card
        cat = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/bands", timeout=30))
        u1 = next(x for x in cat["bands"] if x["id"] == "u1")
        assert u1["group"] == "Custom" and u1["cost"]["sim0"]["s"] >= 0 and any(r["id"] == "sim0" and "u1" in r["bands"] for r in cat["receivers"])
        err, r = call("delete_scan_range", band="u1"); assert not err
        err, b = call("list_bands"); assert "u1" not in b

        # API tokens: open until the first one exists, then required; read-only ones see and run only read-only tools
        api = f"http://127.0.0.1:{port}/api/tokens"
        post = lambda u, b, hd=None: json.load(urllib.request.urlopen(urllib.request.Request(u, data=json.dumps(b).encode(), method="POST",
                                                                       headers={"Content-Type": "application/json", **(hd or {})}), timeout=30))
        assert json.load(urllib.request.urlopen(api, timeout=30)) == dict(tokens=[], required=False, scopes=["read", "full"])
        with pytest.raises(urllib.error.HTTPError) as e:                 # another site can't mint one through your browser
            post(api, dict(name="x"), {"Origin": "http://evil.example"})
        assert e.value.code == 403
        full = post(api, dict(name="laptop", scope="full")); ro = post(api, dict(name="dashboard", scope="read"))
        assert full["token"].startswith("airscan_") and full["token"] not in json.dumps(json.load(urllib.request.urlopen(api, timeout=30)))
        for hd in ({}, {"Authorization": "Bearer airscan_wrong"}):
            with pytest.raises(urllib.error.HTTPError) as e:
                rpc("tools/list", headers=hd)
            assert e.value.code == 401 and "Bearer" in e.value.headers["WWW-Authenticate"]
        names = lambda t: {x["name"] for x in rpc("tools/list", headers={"Authorization": "Bearer " + t})["result"]["tools"]}
        assert len(names(full["token"])) == len(M.TOOLS) and "hardware_action" not in names(ro["token"]) and "get_status" in names(ro["token"])
        r = rpc("tools/call", dict(name="add_event", arguments=dict(text="x")), headers={"Authorization": "Bearer " + ro["token"]})["result"]
        assert r["isError"] and "read-only" in r["content"][0]["text"]
        listed = json.load(urllib.request.urlopen(api, timeout=30))
        assert listed["required"] and all(t["last_used"] for t in listed["tokens"])
        post(api + "/revoke", dict(id=ro["id"]))
        with pytest.raises(urllib.error.HTTPError) as e:
            rpc("ping", headers={"Authorization": "Bearer " + ro["token"]})
        assert e.value.code == 401
        post(api + "/revoke", dict(id=full["id"]))
        assert "result" in rpc("ping")                                   # last one gone: open again

        # CSRF / DNS rebinding / oversized bodies on the whole web API, not just /mcp
        def status(url, data=None, hd=None, method=None):
            try: return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=hd or {}, method=method), timeout=30).status
            except urllib.error.HTTPError as e: return e.code
        base = f"http://127.0.0.1:{port}"
        assert status(base + "/api/scan?mode=full", b"", {"Origin": "http://evil.example"}, "POST") == 403
        assert status(base + "/api/quiet?minutes=1", b"", {"Origin": "http://evil.example", "Content-Type": "text/plain"}, "POST") == 403
        assert status(base + "/api/meta", hd={"Host": "rebind.evil.example"}) == 421
        assert status(base + "/api/meta", hd={"Host": f"air-scanner.local:{port}"}) == 200
        import socket
        with socket.create_connection(("127.0.0.1", port), timeout=30) as sk:   # announce a 2 MB body, send none of it
            sk.sendall(b"POST /api/events HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 2097152\r\n\r\n")
            assert sk.recv(200).split(b" ")[1] == b"413"
    finally:
        for p in procs: p.terminate()
        for p in procs:
            try: p.wait(10)
            except subprocess.TimeoutExpired: p.kill()
