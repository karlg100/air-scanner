import serial, time, sys
port = sys.argv[1]; secs = float(sys.argv[2]) if len(sys.argv) > 2 else 8
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.2; s.write_timeout = 1; s.dtr = True; s.rts = True; s.open()
t = time.time()
while time.time() - t < secs:
    b = s.read(4096)
    if b: sys.stdout.write(b.decode(errors="replace")); sys.stdout.flush()
try:
    s.write(b"\nSYNC 42\nINFO\n"); time.sleep(1); print("\nREPLY:", s.read(600))
except Exception as e: print("\nwrite failed:", e)
