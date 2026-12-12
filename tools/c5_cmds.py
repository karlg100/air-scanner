"""Send commands to the C5 one after another: c5_cmds.py PORT 'CMD|ENDMARK' ... (prints a summary of each reply)."""
import serial, time, sys
s = serial.Serial(); s.port = sys.argv[1]; s.baudrate = 115200; s.timeout = 0.2; s.dtr = True; s.rts = True; s.open(); time.sleep(0.3); s.read(65536)
for a in sys.argv[2:]:
    cmd, end = a.split("|")
    s.write(cmd.encode() + b"\n"); b = b""; t = time.time()
    while time.time() - t < 60:
        b += s.read(65536)
        if end.encode() in b: break
    o = b.decode(errors="replace"); L = o.splitlines()
    print("%-40s %5.1fs  B=%d Z=%d  %s" % (cmd[:40], time.time() - t, o.count("\nB "), sum(l.startswith("Z ") for l in L),
          " | ".join(l[:70] for l in L if l.startswith(("T ", "ZC ", "ERR", "SPEC", "C5SDR")))[:600]))
