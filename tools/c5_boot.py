"""Reset an ESP32-C5 on USB-Serial/JTAG into normal boot and print what it says (debug helper)."""
import serial, time, sys
port = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyACM0"
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.2
s.rts = False; s.dtr = False; s.open()
time.sleep(0.3); s.reset_input_buffer()
s.dtr = False; s.rts = True; time.sleep(0.15); s.rts = False
t = time.time(); b = b""
while time.time() - t < 5:
    try: b += s.read(4096)
    except Exception as e: print("read error:", e); break
print(b.decode(errors="replace")[-3000:])
try:
    s.write(b"\nINFO\n"); time.sleep(0.5); print("INFO ->", s.read(400))
except Exception as e: print("write error:", e)
