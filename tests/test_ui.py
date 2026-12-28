"""The web page's files and the parts of the API made for it."""
import base64, json, os, re, shutil, subprocess
import numpy as np
import pytest
import antennas, bands as BD, web

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_ui_files_are_served_and_nothing_else():
    page = open(os.path.join(ROOT, "index.html")).read()
    for path in re.findall(r'(?:src|href)="(/ui/[^"]+)"', page):
        body, ctype = web.ui_file(path)
        assert body and ctype.startswith("text/")
    for path in ("/ui/../web.py", "/ui/..%2fweb.py", "/ui/web.py", "/ui/", "/ui/nope.js", "/ui/x/core.js"):
        assert web.ui_file(path) is None, path


def test_page_uses_only_ids_it_has():
    page = open(os.path.join(ROOT, "index.html")).read()
    js = "".join(open(os.path.join(ROOT, "ui", f)).read() for f in sorted(os.listdir(os.path.join(ROOT, "ui"))) if f.endswith(".js"))
    ids = set(re.findall(r'\bid="([\w-]+)"', page + js))
    used = set(re.findall(r"""\$\(["']#([\w-]+)["']\)""", js))
    assert not used - ids, used - ids


def row(v): return base64.b64encode(np.array(v, np.uint8).tobytes()).decode()
def unrow(s): return list(np.frombuffer(base64.b64decode(s), np.uint8))


def test_waterfall_crop_keeps_peaks_and_reports_its_grid():
    B = BD.BANDS["fm"]; n = len(B["freq"]); v = np.full(n, 40); hot = int(round((98.5 - B["f_lo"]) / B["step"])); v[hot] = 200; v[:3] = 255
    res = dict(t0=0, t1=1, rows=[[0, 1, row(v)]])
    assert web.wf_crop(dict(res), "fm", {}) == res                         # untouched unless asked
    out = web.wf_crop(dict(res, rows=[[0, 1, row(v)]]), "fm", {"cols": "100"})
    got = unrow(out["rows"][0][2])
    assert len(got) <= 100 and got.count(200) == 1
    assert abs(out["f_lo"] + got.index(200) * out["step"] - 98.5) <= out["step"] / 2 + 1e-6
    out = web.wf_crop(dict(res, rows=[[0, 1, row(v)]]), "fm", {"f0": "98", "f1": "99"})
    got = unrow(out["rows"][0][2])
    assert out["step"] == B["step"] and 40 <= len(got) <= 43 and abs(out["f_lo"] + got.index(200) * out["step"] - 98.5) < 1e-6
    assert unrow(web.wf_crop(dict(res, rows=[[0, 1, row([255] * n)]]), "fm", {"cols": "50"})["rows"][0][2])[0] == 255


def test_metrics_only_the_channels_asked_for():
    import sqlite3
    c = sqlite3.connect(":memory:"); c.execute("CREATE TABLE metrics (ts REAL, ch INTEGER, floor REAL, level REAL, peak REAL)")
    c.executemany("INSERT INTO metrics VALUES (?,?,?,?,?)", [(10, ch, 1, 2, 3) for ch in (1, 6, 1036)])
    assert set(web.metrics(c, 0, 20, 10)["series"]) == {"1", "6", "1036"}
    assert set(web.metrics(c, 0, 20, 10, [6, 1036])["series"]) == {"6", "1036"}


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_antenna_estimate_is_the_same_on_the_page_and_the_server():
    cases = []
    for p in antennas.profiles():
        for b in BD.BANDS.values():
            for cm in ([None, p["min_cm"], (p["min_cm"] + p["max_cm"]) / 2] if p["kind"] == "adjustable" else [None]):
                f = antennas.fit(p["value"], b["f_lo"], b["f_hi"], cm)
                cases.append([p["value"], b["f_lo"], b["f_hi"], cm, f and f["fit"]])
    js = f"""const A = require({json.dumps(os.path.join(ROOT, "ui", "antmodel.js"))}), P = {json.dumps(antennas.profiles())};
      console.log(JSON.stringify({json.dumps(cases)}.filter(([p, lo, hi, cm, want]) => A.fit(P.find(x => x.value === p), lo, hi, cm) !== want)));"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == []


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_late_sound_never_plays_on_top_of_itself():
    """Pieces of 45 ms on time, then nothing for a while, then all that was held up at once."""
    src = open(os.path.join(ROOT, "ui", "listen.js")).read(); src = src[src.index("function cue("):src.index("async function playStream")]
    js = src + """
      const out = [];
      for (const hold of [0, .5, 1.2, 5]) {
        const P = {t: 0, cush: .8, skip: false}, len = .045; let end = 0, dry = 0, over = 0, left = 0, late = 0;
        for (let i = 0; i < 1000; i++) {
          const due = 1 + i * len, now = due > 15 && due < 15 + hold ? 15 + hold : due, at = cue(P, now, len);
          if (at === null) { left++; continue; }
          if (at < end - 1e-9) over++; else if (end && at > end + 1e-9) dry++;
          end = at + len; late = at - due;
        }
        out.push([dry, over, left * len, late]);
      }
      console.log(JSON.stringify(out));"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True); assert r.returncode == 0, r.stderr
    on_time, short, longer, long = json.loads(r.stdout)
    assert on_time[:3] == [0, 0, 0] and short[:3] == [0, 0, 0] and longer[:3] == [1, 0, 0]
    assert long[0] == 1 and long[1] == 0 and 2 < long[2] < 5 and long[3] < 2.5


def test_antenna_response_has_no_jumps():
    f = np.geomspace(24, 1766, 3000)
    v = np.array([antennas.tuned_db(40, x) for x in f])
    assert v.max() > -0.1 and np.abs(np.diff(v)).max() < 0.5
