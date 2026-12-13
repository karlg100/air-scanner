"""Which networks are yours: BSSID grouping into APs, automatic ownership from the Pi's link, labels, and the one-time
import of ap_names.json. Addresses here are made up."""
import sqlite3
import netlabels as NL

# AP "A": base 02:11:22:33:44:50, BSSIDs made the way many vendors do (locally-administered bit, a few bits changed)
A = ["00:11:22:33:44:50", "02:11:22:73:44:51", "06:11:22:33:44:51", "0a:11:22:b3:44:50"]
# AP "B": same vendor, a different unit
B = ["00:11:22:9c:e1:07", "02:11:22:5c:e1:08"]
# neighbour router: another vendor, with main / IoT / guest BSSIDs
N = ["5c:aa:bb:01:02:03", "5e:aa:bb:01:02:03", "62:aa:bb:01:02:03"]


def nets():
    out = [dict(bssid=A[0], ssid="Home", rssi=-50, channel=36, band="5"), dict(bssid=A[1], ssid="Home-IoT", rssi=-60, channel=6, band="2.4"),
           dict(bssid=A[2], ssid=None, rssi=-50, channel=36, band="5"), dict(bssid=A[3], ssid="Home", rssi=-60, channel=6, band="2.4"),
           dict(bssid=B[0], ssid="Home", rssi=-70, channel=149, band="5"), dict(bssid=B[1], ssid="Home-IoT", rssi=-80, channel=1, band="2.4"),
           dict(bssid=N[0], ssid="Neighbour5G", rssi=-85, channel=161, band="5"), dict(bssid=N[1], ssid="Home-IoT", rssi=-88, channel=11, band="2.4"),
           dict(bssid=N[2], ssid="Neighbour-Guest", rssi=-88, channel=11, band="2.4")]
    return out


def test_grouping_is_vendor_neutral():
    g = NL.group_bssids(A + B + N)
    assert len({g[b] for b in A}) == 1 and len({g[b] for b in B}) == 1 and len({g[b] for b in N}) == 1
    assert g[A[0]] != g[B[0]] != g[N[0]]
    assert not NL.same_ap("00:11:22:33:44:50", "00:12:22:33:44:50")         # bytes 2-3 differ


def test_pi_link_marks_your_network_and_aps():
    ns = nets()
    out = NL.resolve(ns, {"bssid": {}, "ssid": {}}, pi_bssid=A[3])
    by = {n["bssid"]: n for n in ns}
    assert all(by[b]["owner"] == "mine" for b in A + B)                         # B carries "Home" too
    assert by[A[1]]["owner"] == "mine" and by[A[2]]["owner"] == "mine"          # IoT and hidden SSIDs on your AP
    assert all(by[b]["owner"] == "neighbour" for b in N)                        # their "Home-IoT" isn't yours
    assert out["pi"]["ssid"] == "Home" and by[A[0]]["ap"] and by[N[0]]["ap"] is None
    ss = {s["ssid"]: s for s in out["ssids"]}
    assert ss["Home"]["owner"] == "mine" and ss["Home"]["pi"] and ss["Home-IoT"]["owner"] == "mixed" and ss["Neighbour5G"]["owner"] == "neighbour"
    names = [a.get("auto_name") for a in out["aps"] if a["owner"] == "mine"]
    assert len(names) == 2 and all(n.startswith("Your AP") for n in names)


def test_no_pi_link_means_nothing_is_yours_until_labelled():
    ns = nets()
    NL.resolve(ns, {"bssid": {}, "ssid": {}})
    assert all(n["owner"] == "neighbour" for n in ns)
    ns = nets()
    NL.resolve(ns, {"bssid": {}, "ssid": {"Home": dict(owner="mine", name=None)}})
    assert {n["bssid"] for n in ns if n["owner"] == "mine"} == set(A + B)


def test_your_labels_win_and_name_things():
    db = sqlite3.connect(":memory:"); NL.ensure_table(db)
    for b in B: NL.set_label(db, "bssid", b, owner="neighbour")                  # "that one's the flat downstairs"
    for b in N: NL.set_label(db, "bssid", b, name="Smiths' router")
    NL.set_label(db, "bssid", A[0], name="Basement")
    NL.set_label(db, "ssid", "Neighbour5G", name="Smiths")
    ns = nets(); NL.resolve(ns, NL.load_labels(db), pi_bssid=A[3])
    by = {n["bssid"]: n for n in ns}
    assert all(by[b]["owner"] == "neighbour" for b in B)
    assert all(by[b]["ap_name"] == "Basement" for b in A)                       # one BSSID's name names the AP
    assert by[N[0]]["ap_name"] == "Smiths' router" and by[N[0]]["owner"] == "neighbour" and by[N[0]]["ssid_name"] == "Smiths"
    NL.set_label(db, "bssid", A[0], owner="auto", name="")                       # back to automatic, name cleared
    assert db.execute("SELECT count(*) FROM net_labels WHERE key = ?", (A[0],)).fetchone()[0] == 0


def test_ap_names_json_is_imported_once(tmp_path, monkeypatch):
    (tmp_path / "ap_names.json").write_text('{"_comment": "x", "11:22:33:44": "Basement"}')
    monkeypatch.setattr(NL, "HERE", str(tmp_path))
    db = sqlite3.connect(":memory:"); db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    assert NL.seed_from_legacy(db, nets())
    L = NL.load_labels(db)
    assert {b for b, v in L["bssid"].items() if v["name"] == "Basement"} == set(A) and not any(L["bssid"][b]["owner"] for b in A)
    ns = nets(); NL.resolve(ns, L, legacy=NL.legacy_names())
    assert all(n["owner"] == "mine" and n["ap_name"] == "Basement" for n in ns if n["bssid"] in A)     # listed: yours, no Pi link needed
    assert not NL.seed_from_legacy(db, nets())                                   # only once
