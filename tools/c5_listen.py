"""Talk to an ESP32-C5 on USB-Serial/JTAG without resetting it (DTR and RTS left as the kernel sets them on open)."""
import serial, time, sys, glob
port = sys.argv[1] if len(sys.argv) > 1 else (sorted(glob.glob("/dev/ttyACM*")) or ["/dev/ttyACM0"])[-1]
for i in range(40):
    try:
        s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.2; s.write_timeout = 1; s.dtr = True; s.rts = True; s.open(); break
    except Exception: time.sleep(0.25)
print("port", port)
t = time.time(); b = b""
while time.time() - t < 3:
    try: b += s.read(4096)
    except Exception as e: print("read error:", e); break
print("idle:", b.decode(errors="replace")[-2000:])
s.write(b"\nSYNC 42\n"); time.sleep(0.5); print("sync ->", s.read(400))
s.write(b"INFO\n"); time.sleep(0.5); print("info ->", s.read(400))
