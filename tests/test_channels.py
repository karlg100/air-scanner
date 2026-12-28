"""Police & Fire: the FCC list builder, finding agencies, picking channels, making ranges, noticing activity. All data invented."""
import datetime, gzip, importlib.util, io, json, os, sqlite3, sys, time, zipfile
import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
import channels as C
_s = importlib.util.spec_from_file_location("build_channels", os.path.join(ROOT, "scripts", "build-channels.py"))
B = importlib.util.module_from_spec(_s); _s.loader.exec_module(B)


def rec(n, **k):
    a = [""] * n
    for i, v in k.items(): a[int(i[1:])] = v
    return "|".join(a)


def licence(i, call, name, attn="", status="A", exp="01/01/2035", svc="PW", town="EXAMPLETON", lat=(50, 0, 0), freqs=(), mail="x@example.org"):
    out = {"HD": [rec(59, _0="HD", _1=i, _4=call, _5=status, _6=svc, _8=exp)],
           "EN": [rec(30, _0="EN", _1=i, _4=call, _5="CL", _7="Jane Contact"),
                  rec(30, _0="EN", _1=i, _4=call, _5="L", _7=name, _12="5550100", _14=mail, _15="1 High St", _16=town, _17="XX", _20=attn)],
           "LO": [rec(50, _0="LO", _1=i, _6="F", _8="1", _12=town, _14="XX", _19=str(lat[0]), _20=str(lat[1]), _21=str(lat[2]), _22="N", _23="100", _24="0", _25="0", _26="W")],
           "FR": [], "EM": []}
    for f, cls, em in freqs:
        out["FR"].append(rec(30, _0="FR", _1=i, _6="1", _7="1", _8=cls, _10=f)); out["EM"].append(rec(16, _0="EM", _1=i, _5="1", _6="1", _7=f, _9=em))
    return out


@pytest.fixture
def ref(tmp_path):
    L = [licence("1", "WAAA1", "EXAMPLETON, TOWN OF", "POLICE DEPT", freqs=[("00155.10000000", "FB2", "11K2F3E"), ("00156.10000000", "MO", "11K2F3E"), ("00154.70000000", "MO", "11K2F3E")]),
         licence("2", "WAAA2", "EXAMPLETON, TOWN OF", "FIRE CHIEF", status="E", exp="01/01/2024", freqs=[("00453.80000000", "FB2", "11K2F3E"), ("00458.80000000", "FX1", "11K2F3E")]),
         licence("3", "WAAA3", "FARAWAY COUNTY SHERIFF", town="FARAWAY", lat=(52, 0, 0), freqs=[("00460.10000000", "FB", "8K10F1E")]),
         licence("4", "WAAA4", "OLD TOWN", "POLICE", status="E", exp="01/01/2010", freqs=[("00155.20000000", "FB", "11K2F3E")]),
         licence("5", "WAAA5", "TAXI CO", svc="IG", freqs=[("00452.10000000", "FB", "11K2F3E")]),
         licence("6", "WAAA6", "EXAMPLETON VOLUNTEER FIRE COMPANY INC", svc="IG", freqs=[("00033.70000000", "FB", "16K0F3E"), ("00033.80000000", "FB", "10K0F1D")]),
         licence("7", "WAAA7", "", "POLICE", freqs=[("00155.30000000", "FB", "11K2F3E")])]
    z = tmp_path / "l.zip"
    with zipfile.ZipFile(z, "w") as f:
        for k in ("HD", "EN", "LO", "FR", "EM"): f.writestr(k + ".dat", "\r\n".join(r for l in L for r in l[k]) + "\r\n")
    with zipfile.ZipFile(z) as f: ch, towns = B.parse(f, today=datetime.date(2026, 6, 1))
    p = str(tmp_path / "channels-us.db"); B.write(p, ch, towns, [("99999", 50.0, -100.0)], "2026-06-01")
    return p


def test_builder(ref):
    raw = open(ref, "rb").read()
    for private in (b"Jane", b"5550100", b"example.org", b"High St", b"TAXI", b"Taxi"): assert private not in raw
    c = sqlite3.connect(ref)
    r = {(n, f): (cat, k, mo, l) for n, f, cat, k, mo, l in c.execute("SELECT a.name, mhz, cat, kind, modes, lapsed FROM chan JOIN agency a ON a.id = agency")}
    assert r[("Town of Exampleton", 155.1)] == ("police", "b", "a", 0)
    assert ("Town of Exampleton", 156.1) not in r                      # the repeater's input
    assert r[("Town of Exampleton", 154.7)][1] == "m"
    assert r[("Town of Exampleton", 453.8)] == ("fire", "b", "a", 2024) and ("Town of Exampleton", 458.8) not in r
    assert r[("Faraway County Sheriff", 460.1)][2] == "p"
    assert ("Exampleton Volunteer Fire Company Inc", 33.7) in r and not any(f in (33.8, 155.2, 155.3) for _, f in r)


def test_names_and_modes():
    assert B.nice("GROVE, CITY OF") == "City of Grove" and B.nice("Dade, County of") == "County of Dade"
    assert B.nice("GROVE, TOWN OF POLICE DEPARTMENT") == "Town of Grove Police Department"
    assert [B.mode(x) for x in ("11K2F3E", "8K10F1E", "7K60FXE", "4K00F1E", "8K30F1E", "11K2F1D", "junk")] == ["a", "p", "m", "n", "n", "", ""]
    assert B.category("TOWN OF X", "", "FireChief@x.gov") != "police" and B.category("X POLICE & FIRE") == "dispatch"


def test_near_and_locate(ref):
    assert C.locate(ref, "99999")[:2] == (50.0, -100.0) and C.locate(ref, "exampleton, xx")[2] == "Exampleton, XX" and C.locate(ref, "51.5, -0.1")[:2] == (51.5, -0.1)
    for bad in ("00000", "Nowhere", ""):
        with pytest.raises(ValueError): C.locate(ref, bad)
    a = C.nearby(ref, 50.0, -100.0, 15); assert [x["agency"] for x in a] == ["Exampleton Volunteer Fire Company Inc", "Town of Exampleton"]
    t = a[1]; assert t["cats"] == ["police", "fire"] and [x["mhz"] for x in C.default_pick(t)] == [155.1, 453.8]
    assert 137 < C.miles(50, -100, 52, -100) < 139


def test_download(ref, tmp_path, monkeypatch):
    dst = str(tmp_path / "got.db"); gz = tmp_path / "x.gz"; gz.write_bytes(gzip.compress(open(ref, "rb").read()))
    assert C.ref_download(dst, gz.as_uri()) and C.ref_info(dst)["ready"]
    for junk in (gzip.compress(b"not a database"), b"not gzip", gzip.compress(open(ref, "rb").read())[:300]):
        gz.write_bytes(junk)
        with pytest.raises((ValueError, sqlite3.Error)): C.ref_download(dst, gz.as_uri())
        assert C.ref_info(dst)["ready"] and not os.path.exists(dst + ".part")            # the good one stays


def test_ranges():
    r = C.ranges([155.58, 154.055, 154.68, 453.8375, 453.3375, 33.66])
    assert r == [(33.6, 33.7, 1), (154.0, 155.7, 3), (453.2, 453.9, 2)]
    assert len(C.ranges([30 + 3 * i for i in range(40)])) == C.MAX_RANGES


def test_csv():
    r, bad = C.parse_csv("Frequency Output,Frequency Input,Description,Alpha Tag,PL Output Tone,Mode,Tag\n155.1,0,Town Police,TPD,94.8 PL,FMN,Law Dispatch\n460.1,,County,CTY,293 NAC,P25,Fire Dispatch\nx,,,,,,\n")
    assert bad == 1 and [(x["mhz"], x["agency"], x["cat"], x["modes"], x["tone"]) for x in r] == [(155.1, "Town Police", "police", "a", "94.8 PL"), (460.1, "County", "fire", "p", "293 NAC")]
    assert C.parse_csv("155100000;Fire brigade\n")[0][0]["mhz"] == 155.1
    for t in ("", "a,b\n1,2\n"):
        with pytest.raises(ValueError): C.parse_csv(t)


def test_activity():
    freq = 154 + np.arange(400) * 0.005; rng = np.random.default_rng(1); S = []
    for i in range(12):
        x = rng.normal(-100, 1, 400).astype(np.float16)
        if i == 5: x[np.abs(freq - 155.1) < 0.004] = -70; x[np.abs(freq - 155.115) < 0.004] = -85     # a call and its splatter
        x[np.abs(freq - 155.5) < 0.004] = -60                                                       # always there
        S.append((1000.0 + i, x))
    r = C.activity(freq, 0.005, S, [155.1, 155.115, 155.5, 154.3])
    assert r[155.1][0] == 1 and r[155.1][3] == 1005.0 and not r[155.1][4]
    assert r[155.115][0] == 0 and r[154.3][0] == 0 and r[155.5][4]


def test_web_flow(ref, tmp_path, monkeypatch):
    import scanner, web, bands as BD
    db = str(tmp_path / "a.db"); monkeypatch.setattr(web, "DB_PATH", db); monkeypatch.setattr(web, "CHAN_REF", ref)
    c = sqlite3.connect(db); c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("CREATE TABLE band_sweeps (band TEXT, ts REAL, mean BLOB, max BLOB, PRIMARY KEY (band, ts))")
    caps = dict(rtl9=dict(name="Test", bw_max=2.4, rx=[[24, 1766]], rates={}, spectrum="host", driver="rtlsdr"))
    c.execute("INSERT INTO meta VALUES ('rx_caps', ?)", (json.dumps(caps),)); c.commit()
    try:
        assert web.channels_post("location", dict(q="99999", miles=15))["location"]["miles"] == 15
        r = web.channels_post("pick", dict(agency="Town of Exampleton", state="XX")); assert r["changed"] == 2 and r["ranges"] == 2
        p = web.channels_page(); assert {x["mhz"] for x in p["selected"]} == {155.1, 453.8} and all(x["band"] and x["playable"] for x in p["selected"])
        k = next(x["band"] for x in p["selected"] if x["mhz"] == 155.1); keep = next(x["band"] for x in p["selected"] if x["mhz"] == 453.8)
        x = np.full(len(BD.BANDS[k]["freq"]), -100, np.float16); x[np.abs(BD.BANDS[k]["freq"] - 155.1) < 0.004] = -60
        c.execute("INSERT INTO band_sweeps VALUES (?,?,?,?)", (k, time.time() - 5, x.tobytes(), x.tobytes())); c.commit()
        web._CHAN["t"] = 0; web.channels_watch(); top = web.channels_page()["selected"][0]
        assert top["mhz"] == 155.1 and top["live"] and top["n"] == 1
        web.channels_watch(); assert web.channels_page()["selected"][0]["n"] == 1                    # not counted twice
        web.channels_post("remove", dict(ids=[top["id"]])); p = web.channels_page()
        assert [x["band"] for x in p["selected"]] == [keep] and k not in BD.BANDS                   # the other range is untouched
        web.custom_add(dict(lo=33, hi=34, step=0.005, receiver="rtl9", label="mine"))
        assert web.channels_post("add", dict(mhz=33.66, agency="County", cat="fire"))["ranges"] == 1   # already covered by the user's own range
        with pytest.raises(ValueError): web.channels_post("add", dict(mhz="abc", agency="x"))
        web.channels_post("remove", dict(all=True)); assert [r["label"] for r in web._custom_rows(c)] == ["mine"]
    finally:
        c.close(); BD.load_custom({"custom_bands": "[]"}); BD.RECEIVERS.pop("rtl9", None)
