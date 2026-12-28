"""scripts/deploy.sh restarts the services that use a changed file. rsync and ssh are stand-ins: nothing leaves this machine."""
import os, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def deploy(tmp_path, listing, *args):
    log = tmp_path / "ssh.log"
    (tmp_path / "rsync").write_text("#!/bin/sh\ncat <<'EOF'\n" + listing + "\nEOF\n")
    (tmp_path / "ssh").write_text(f"#!/bin/sh\necho \"$@\" >> {log}\n")
    for n in ("rsync", "ssh"): (tmp_path / n).chmod(0o755)
    r = subprocess.run(["bash", os.path.join(ROOT, "scripts", "deploy.sh"), "pi@example", *args], capture_output=True, text=True,
                       env=dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}"))
    return r.stdout, log.read_text() if log.exists() else ""


def test_restarts_what_uses_the_changed_files(tmp_path):
    out, ssh = deploy(tmp_path, "<f+++++++++ ui/charts.js\n<fcst...... web.py")          # how rsync lists files sent to another machine
    assert "ui/charts.js" in out and "airscan-web" in ssh and "airscan-rx" not in ssh
    out, ssh = deploy(tmp_path, "<fcst...... scanner.py")
    assert "airscan-rx" in ssh and "airscan-web" in ssh


def test_nothing_sent_or_no_restart(tmp_path):
    out, ssh = deploy(tmp_path, ".d..t...... tools/")
    assert "nothing changed" in out and not ssh
    out, ssh = deploy(tmp_path, "<fcst...... web.py", "--no-restart")
    assert "web.py" in out and "VERSION" in ssh and "systemctl" not in ssh
