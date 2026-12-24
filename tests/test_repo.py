"""Repository hygiene: docs links resolve, the web page's script parses, no secrets, firmware folders are complete."""
import glob, os, re, shutil, subprocess
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_markdown_links_resolve():
    bad = []
    for f in glob.glob(os.path.join(ROOT, "*.md")) + glob.glob(os.path.join(ROOT, "docs", "*.md")):
        for m in re.finditer(r"\]\(([^)#\s]+)(#[^)]*)?\)", open(f).read()):
            t = m.group(1)
            if t.startswith(("http://", "https://", "mailto:")):
                continue
            if not os.path.exists(os.path.normpath(os.path.join(os.path.dirname(f), t))):
                bad.append((os.path.relpath(f, ROOT), t))
    assert not bad, bad


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_index_html_script_parses(tmp_path):
    s = open(os.path.join(ROOT, "index.html")).read()
    blocks = re.findall(r"<script>(.*?)</script>", s, re.S)
    assert len(blocks) >= 2                                   # the server-filled AIRSCAN_GENERIC list, then the page
    for i, js in enumerate(blocks):
        p = tmp_path / f"page{i}.js"; p.write_text(js)
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


def test_no_secrets_committed():
    pat = re.compile(r"BEGIN [A-Z ]*PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-")
    for f in subprocess.run(["git", "-C", ROOT, "ls-files"], capture_output=True, text=True).stdout.split():
        p = os.path.join(ROOT, f)
        if f.endswith((".bin", ".png", ".jpg")) or not os.path.isfile(p):
            continue
        assert not pat.search(open(p, errors="ignore").read()), f


def test_firmware_folders_are_complete():
    for d in glob.glob(os.path.join(ROOT, "firmware", "esp32*")):
        if os.path.basename(d) == "esp32-230k":
            continue
        args = open(os.path.join(d, "flash_args")).read().split("\n")
        for line in args[1:]:
            if line.strip():
                assert os.path.exists(os.path.join(d, line.split()[1])), (d, line)
        assert os.path.exists(os.path.join(d, "VERSION")), d


def test_no_site_specific_files_tracked():
    """Your own AP names/BSSIDs live in ap_names.json / ap_radios.json on the Pi; only the examples are committed."""
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if not tracked:
        return  # not a git checkout (e.g. a release zip)
    assert "ap_names.json" not in tracked and "ap_radios.json" not in tracked


def test_host_allowlist(monkeypatch):
    import web
    for ok in ("", "192.168.2.132", "::1", "fe80::1", "localhost", "air-scanner", "air-scanner.local", "pi.home.arpa", "box.lan"):
        assert web.host_allowed(ok), ok
    for bad in ("evil.example", "air-scanner.local.evil.com", "1.2.3.4.nip.io", "attacker.com"):
        assert not web.host_allowed(bad), bad
    monkeypatch.setenv("AIRSCAN_HOSTS", "scanner.example.org")
    assert web.host_allowed("scanner.example.org") and not web.host_allowed("other.example.org")


def test_deploy_restarts_every_user_of_a_module():
    """scripts/deploy.sh lists the modules each service runs by hand: a new module must not be left out."""
    import ast
    mods = {f[:-3] for f in os.listdir(ROOT) if f.endswith(".py")}

    def imports(path):
        with open(path) as f: tree = ast.parse(f.read())
        for n in ast.walk(tree):
            if isinstance(n, ast.Import): yield from (a.name.split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module: yield n.module.split(".")[0]

    def used(*roots):
        seen, todo = set(), list(roots)
        while todo:
            m = todo.pop()
            if m in seen: continue
            if m == "receivers":
                for p in glob.glob(os.path.join(ROOT, "receivers", "*.py")): todo += imports(p)
            elif m in mods: todo += imports(os.path.join(ROOT, m + ".py"))
            else: continue
            seen.add(m)
        return seen - {"receivers"}

    with open(os.path.join(ROOT, "scripts", "deploy.sh")) as f: sh = f.read()
    rules = {s: re.compile(p) for p, s in re.findall(r"grep -qE '([^']+)' && svc=\"\$svc (airscan-\w+)\"", sh)}
    for svc, roots in {"airscan-web": ("web",), "airscan-rx": ("rxd", "scanner"), "airscan-tft": ("tft",), "airscan-ble": ("ble_scan",)}.items():
        missed = sorted(m for m in used(*roots) if not rules[svc].search(m + ".py"))
        assert not missed, f"deploy.sh doesn't restart {svc} for {missed}"
