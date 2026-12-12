"""Try the C5's ZSURVEY (802.15.4 promiscuous listen) and check the SDR still works afterwards."""
import serial, time, sys
port = sys.argv[1]; ms = int(sys.argv[2]) if len(sys.argv) > 2 else 300
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.2; s.dtr = True; s.rts = True; s.open()
time.sleep(0.3); s.read(65536)
def run(cmd, end, tmo=30):
    s.write(cmd.encode() + b"\n"); buf = b""; t = time.time()
    while time.time() - t < tmo:
        buf += s.read(65536)
        if end.encode() in buf: break
    return buf.decode(errors="replace")
t = time.time()
out = run("ZSURVEY %d %s" % (ms, ",".join(str(c) for c in range(11, 27))), "ZSURVEYEND", 60)
print("took %.1fs" % (time.time() - t))
for l in out.splitlines():
    if not l.startswith("Z ") or "-v" in sys.argv: print(l[:160])
zs = [l for l in out.splitlines() if l.startswith("Z ")]
print("frames", len(zs))
for l in zs[:15]: print(l[:160])
print(run("SURVEY 120 1,6,11", "SURVEYEND", 20).count("\nB "), "wifi BSS lines after")
print(run("INFO", "\n", 3).strip())
